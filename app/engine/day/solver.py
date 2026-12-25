"""日次バケット方式の CP-SAT ソルバー。

制約:
  * 各タスクは計画期間内の稼働日（0 .. num_days - 1）を選ぶ
  * 同一オーダー×同一工程区分で共通担当者・リソースを共有し、タスク別に必要人数まで追加する
  * 作業者の出勤可能日（全休除外・半休は出勤扱い）と工程の許可曜日を守る
  * 同一オーダーの隣接工程は MinLagDays / MaxLagDays の稼働日間隔を守る
  * 作業者・設備ごとに通常日は先頭工程、日別設定日は後続工程も含めて同一オーダー・工程区分を1日1回計上する
  * 使用設備による作業者上限の引き下げと、1オーダーの同時作業台数上限を守る
  * ロック済みタスクは位置・作業者・リソースを固定する
目的関数:
  * 未割付の最小化 ＞ 出荷日超過（出荷日−1稼働日超）の最小化 ＞
    担当者数不足 ＞ 標準日からの後ろ倒し（重）＞ 標準日からの前倒し（軽）＞ 安定性
"""
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from ortools.sat.python import cp_model

from app.core.timeutil import weekday_number
from app.engine.common.result import SAssignment
from app.engine.common.solver_utils import SolveResult, priority_factor, solve_model
from app.engine.day.evaluate import DailyLoads, collect_daily_loads
from app.engine.day.problem import DayProblem, DayTask, GroupKey, minimum_daily_limit

# 日次バケット方式の既定評価重み（前倒し優先・出荷前工程の期限は出荷日−1稼働日）。
DAY_DEFAULT_WEIGHTS = {
    # 未割り付け
    "unscheduled": 10_000_000,
    # オーダー納期遅れ（出荷日超過）
    "lateness": 1_000_000,
    # 検査成績書の対象工程の期限超過
    "task_deadline": 1_000_000,
    # 同じ製品・同じリソースの工程区分を固める重み（GroupingRangeDays > 0 のときのみ適用）
    "grouping": 5_000,
    # 標準作業日からの後ろ倒しの重み
    "late_shift": 300,
    # 標準作業日からの前倒しの重み
    "early_shift": 100,
    # 作業者の優先割り当ての重み
    "worker_priority": 50,
    # 未割付・納期遅れより軽く、標準日からの小さなずれより重く評価する。
    "worker_shortage": 1_000,
    # 前回計画からの変更を抑える重み
    "stability": 0,
}


@dataclass
class _DayTaskVars:
    task: DayTask
    scheduled: Any  # BoolVar
    start_day: Any  # IntVar
    end_day: Any  # IntVar
    # worker_id -> BoolVar（非ロックタスクは同一オーダー×工程区分の共有変数を参照）
    worker_vars: dict[int, Any] = field(default_factory=dict)
    # 共通担当者とは別に、このタスクだけを担当する人を選ぶ。
    extra_workers: dict[int, Any] = field(default_factory=dict)
    # (worker_id, start_day_idx) -> BoolVar（通常日の計上対象工程のみ作成）
    slot_vars: dict[tuple[int, int], Any] = field(default_factory=dict)
    # start_day_idx -> BoolVar（後続工程などの開始日変数）
    day_vars: dict[int, Any] = field(default_factory=dict)
    # resource_id -> BoolVar（リソース必須工程のみ作成、非ロックは区分共有変数を参照）
    resource_vars: dict[int, Any] = field(default_factory=dict)
    # このタスク単独で1日以上実行可能な作業者ID集合（優先割当ペナルティの判定に使用）
    usable_worker_ids: set[int] = field(default_factory=set)


@dataclass
class _DayBuildContext:
    problem: DayProblem
    model: cp_model.CpModel
    task_vars: dict[int, _DayTaskVars] = field(default_factory=dict)
    objective: list[tuple[Any, int]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # 下限と別名設定を適用した、目的関数の基礎重み。
    objective_weights: dict[str, int] = field(default_factory=dict)
    # 非ロックタスクごとの「稼働日 d を占有しているか」を表すブール変数のキャッシュ。
    day_active_cache: dict[int, dict[int, Any]] = field(default_factory=dict)

    def add_penalty(self, expr: Any, coefficient: int) -> None:
        if coefficient:
            self.objective.append((expr, int(coefficient)))

    def weight(self, key: str) -> int:
        # 計算設定のカラムが未指定（None）の場合は既定の評価重みを使う。
        raw = self.problem.weights.get(key)
        if raw is None:
            return DAY_DEFAULT_WEIGHTS.get(key, 0)
        return int(raw)


# タスクを指定作業者・開始稼働日で実行できるか判定する（出勤日・許可曜日・連休前制限・計画期間内）。
def _slot_allowed(problem: DayProblem, task: DayTask, worker_id: int, start_day: int) -> bool:
    worker = problem.workers.get(worker_id)
    if worker is None:
        return False
    end_day = start_day + task.duration_days - 1
    if start_day < task.release_day_idx or start_day < 0 or end_day >= problem.num_days:
        return False
    # 出荷後工程は着手可能日で制限し、出荷前工程にだけ出荷期限を適用する。
    if problem.lateness_hard and not task.is_post_shipment:
        order = problem.orders.get(task.order_id)
        if order is not None and order.shipping_day_idx is not None and end_day > order.shipping_day_idx - 1:
            return False
    allowed_wd = set(task.allowed_weekdays) if task.allowed_weekdays is not None else None
    for d in range(start_day, end_day + 1):
        if d not in worker.available_days:
            return False
        if allowed_wd is not None and weekday_number(problem.working_days[d]) not in allowed_wd:
            return False
    # 工程終了直後に続く連休日数（拠点休日＋担当作業者の休み）が許容上限を超える配置を禁止する。
    if task.max_holidays_after is not None:
        holidays = problem.worker_holidays_after(worker_id, end_day)
        if holidays is not None and holidays > task.max_holidays_after:
            return False
    return True


# グループキーから CP-SAT 変数名に埋め込む短い識別子を作る。
def _group_tag(key: tuple[Any, ...]) -> str:
    if key[0] == "group":
        return f"g_{key[1]}_{key[2]}"
    return f"t_{key[1]}"


# ロック済みタスクの固定変数を作成する（手動固定同士の競合で求解不能にしない）。
def _add_locked_task(ctx: _DayBuildContext, task: DayTask) -> _DayTaskVars:
    m = ctx.model
    lk = task.lock
    assert lk is not None
    sched = m.NewBoolVar(f"dsch_{task.id}")
    m.Add(sched == 1)
    s_day = m.NewIntVar(lk.start_day, lk.start_day, f"ds_{task.id}")
    e_day = m.NewIntVar(lk.end_day, lk.end_day, f"de_{task.id}")
    tv = _DayTaskVars(
        task=task,
        scheduled=sched,
        start_day=s_day,
        end_day=e_day,
        usable_worker_ids={lk.worker_id},
    )
    w_var = m.NewBoolVar(f"dw_{task.id}_{lk.worker_id}")
    m.Add(w_var == 1)
    tv.worker_vars[lk.worker_id] = w_var
    slot_var = m.NewBoolVar(f"dx_{task.id}_{lk.worker_id}_{lk.start_day}")
    m.Add(slot_var == 1)
    tv.slot_vars[(lk.worker_id, lk.start_day)] = slot_var
    if lk.resource_id is not None:
        r_var = m.NewBoolVar(f"dr_{task.id}_{lk.resource_id}")
        m.Add(r_var == 1)
        tv.resource_vars[lk.resource_id] = r_var
    ctx.task_vars[task.id] = tv
    return tv


# 割付不能な非ロックタスク用の変数（scheduled == 0）を作成し、理由を記録する。
def _add_unschedulable_task(ctx: _DayBuildContext, task: DayTask, note: str) -> _DayTaskVars:
    m = ctx.model
    max_day = max(0, ctx.problem.num_days - 1)
    sched = m.NewBoolVar(f"dsch_{task.id}")
    m.Add(sched == 0)
    s_day = m.NewIntVar(0, max_day, f"ds_{task.id}")
    e_day = m.NewIntVar(0, max_day + task.duration_days, f"de_{task.id}")
    tv = _DayTaskVars(task=task, scheduled=sched, start_day=s_day, end_day=e_day)
    ctx.notes.append(note)
    ctx.task_vars[task.id] = tv
    return tv


# ハイブリッド方式で各タスクの変数を構築する（作業者・リソースは区分単位で共有、日程は工程単位）。
def _add_tasks(ctx: _DayBuildContext) -> None:
    m, p = ctx.model, ctx.problem
    num_days = p.num_days
    max_day = max(0, num_days - 1)

    # 同一オーダー×同一工程区分ごとにタスクを束ね、工程番号順で処理する。
    grouped: dict[tuple[Any, ...], list[DayTask]] = defaultdict(list)
    for task in p.tasks.values():
        # 手動タスクの作業者候補はボード専用。配置済みのものは通常の固定枠として扱う。
        if task.product_process_id is None and task.lock is None:
            _add_unschedulable_task(ctx, task, f"{task.name} は計画ボードで手動配置してください。")
            continue
        grouped[task.group_key].append(task)

    for gkey, gtasks in grouped.items():
        gtasks.sort(key=lambda t: (t.sequence_number, t.id))
        gtag = _group_tag(gkey)
        locked_tasks = [t for t in gtasks if t.lock is not None]
        free_tasks = [t for t in gtasks if t.lock is None]

        # ロック済みタスクは既存の手動固定をそのまま反映する。
        for task in locked_tasks:
            _add_locked_task(ctx, task)
        if not free_tasks:
            continue

        # 固定済みの全工程に共通する人を共通担当候補にする。追加担当者は工程ごとに選べる。
        locked_sets = [set(t.lock.worker_ids) for t in locked_tasks if t.lock is not None]
        common_locked = set.intersection(*locked_sets) if locked_sets else None
        group_candidate_wids = sorted({wid for t in free_tasks for wid in t.eligible_worker_ids})

        # 区分内のリソース必須タスクについて、ロック済みリソースとの整合をとった共通候補を求める。
        locked_res_tasks = [t for t in locked_tasks if t.requires_resource]
        locked_resources = {t.lock.resource_id for t in locked_res_tasks if t.lock is not None}
        res_locked_conflict = len(locked_resources) >= 2 or (None in locked_resources)
        single_locked_rid = (
            next(iter(locked_resources)) if len(locked_resources) == 1 and None not in locked_resources else None
        )
        # 固定設備の制限は共通担当者に適用する。設備不要の工程の追加担当者には適用しない。
        if single_locked_rid is not None:
            locked_res = p.resources.get(single_locked_rid)
            if locked_res is not None and locked_res.allowed_worker_ids is not None:
                if common_locked is not None:
                    common_locked.intersection_update(locked_res.allowed_worker_ids)

        # 各非ロックタスクの実行可能な (作業者 -> 開始稼働日一覧) とリソース候補を事前算出する。
        task_valid_days: dict[int, dict[int, list[int]]] = {}
        task_res_candidates: dict[int, list[int]] = {}
        schedulable_tasks: list[DayTask] = []

        for task in free_tasks:
            elig_set = set(task.eligible_worker_ids)
            valid_by_worker: dict[int, list[int]] = {}
            for wid in group_candidate_wids:
                if wid not in elig_set:
                    continue
                days = [
                    d for d in range(task.release_day_idx, num_days - task.duration_days + 1)
                    if _slot_allowed(p, task, wid, d)
                ]
                if days:
                    valid_by_worker[wid] = days
            task_valid_days[task.id] = valid_by_worker

            if task.requires_resource:
                if res_locked_conflict:
                    rids: list[int] = []
                elif single_locked_rid is not None:
                    rids = [single_locked_rid] if single_locked_rid in task.eligible_resource_ids else []
                else:
                    rids = list(task.eligible_resource_ids)
                # 1オーダーの数量がリソースの同時作業台数上限（一度に対応できる台数）を超える候補は除外する。
                order = p.orders.get(task.order_id)
                order_qty = order.quantity_scaled if order is not None and order.quantity_scaled > 0 else 0
                rids = [
                    rid for rid in rids
                    if rid in p.resources and (
                        p.resources[rid].capacity_qty is None
                        or order_qty <= p.resources[rid].capacity_qty
                    )
                ]
                # リソース担当作業者の制約を満たせる組み合わせだけを残す（未設定=Noneは全員許可）。
                rids = [
                    rid for rid in rids
                    if p.resources[rid].allowed_worker_ids is None
                    or any(wid in p.resources[rid].allowed_worker_ids for wid in valid_by_worker)
                ]
                if rids:
                    valid_by_worker = {
                        wid: days
                        for wid, days in valid_by_worker.items()
                        if any(
                            p.resources[rid].allowed_worker_ids is None
                            or wid in p.resources[rid].allowed_worker_ids
                            for rid in rids
                        )
                    }
                    task_valid_days[task.id] = valid_by_worker
                task_res_candidates[task.id] = rids
            else:
                task_res_candidates[task.id] = []

            if not valid_by_worker:
                _add_unschedulable_task(ctx, task, f"task {task.id}: no usable worker/day slot")
            elif task.requires_resource and not task_res_candidates[task.id]:
                _add_unschedulable_task(ctx, task, f"task {task.id}: no usable resource")
            else:
                schedulable_tasks.append(task)

        if not schedulable_tasks:
            continue

        # 区分内で少なくとも1タスクが実行可能な作業者だけ共有変数を作成する。
        usable_group_wids = sorted({wid for t in schedulable_tasks for wid in task_valid_days[t.id]})
        group_worker_vars: dict[int, Any] = {
            wid: m.NewBoolVar(f"dgw_{gtag}_{wid}") for wid in usable_group_wids
        }

        if common_locked is not None:
            for wid, selected in group_worker_vars.items():
                if wid not in common_locked:
                    m.Add(selected == 0)

        # 区分内のリソース必須タスクで共有するリソース変数を1組だけ作成する。
        res_tasks = [t for t in schedulable_tasks if t.requires_resource]
        usable_group_rids = sorted({rid for t in res_tasks for rid in task_res_candidates[t.id]})
        group_resource_vars: dict[int, Any] = {
            rid: m.NewBoolVar(f"dgr_{gtag}_{rid}") for rid in usable_group_rids
        }

        # 各タスクの日程変数を作成し、区分共有の作業者・リソース変数へ接続する。
        group_tvs: list[_DayTaskVars] = []
        res_tvs: list[_DayTaskVars] = []
        for task in schedulable_tasks:
            sched = m.NewBoolVar(f"dsch_{task.id}")
            s_day = m.NewIntVar(0, max_day, f"ds_{task.id}")
            e_day = m.NewIntVar(0, max_day + task.duration_days, f"de_{task.id}")
            valid_by_worker = task_valid_days[task.id]
            tv = _DayTaskVars(
                task=task,
                scheduled=sched,
                start_day=s_day,
                end_day=e_day,
                worker_vars=group_worker_vars,
                resource_vars=group_resource_vars if task.requires_resource else {},
                usable_worker_ids=set(valid_by_worker.keys()),
            )

            if task.counts_for_daily_cap:
                # 通常日の計上対象となる先頭工程のみ (作業者×開始日) の変数を作成する。
                by_worker: dict[int, list[Any]] = defaultdict(list)
                all_slots: list[tuple[int, Any]] = []
                for wid, days in valid_by_worker.items():
                    for d in days:
                        x = m.NewBoolVar(f"dx_{task.id}_{wid}_{d}")
                        tv.slot_vars[(wid, d)] = x
                        by_worker[wid].append(x)
                        all_slots.append((d, x))
                m.Add(sum(x for _, x in all_slots) == sched)
                m.Add(s_day == sum(d * x for d, x in all_slots)).OnlyEnforceIf(sched)
                m.Add(e_day == s_day + (task.duration_days - 1)).OnlyEnforceIf(sched)
                # 区分で選ばれた作業者以外のスロットを禁止し、このタスクで実行不可な作業者の選択も防ぐ。
                for wid, wv in group_worker_vars.items():
                    xs = by_worker.get(wid)
                    if xs:
                        m.Add(sum(xs) <= wv)
                    else:
                        m.Add(sched + wv <= 1)
            else:
                # 後続工程は開始日だけを持ち、担当先との組み合わせは日別設定日に限って作成する。
                all_valid_days = sorted({d for days in valid_by_worker.values() for d in days})
                for d in all_valid_days:
                    tv.day_vars[d] = m.NewBoolVar(f"dd_{task.id}_{d}")
                m.Add(sum(tv.day_vars.values()) == sched)
                m.Add(s_day == sum(d * dv for d, dv in tv.day_vars.items())).OnlyEnforceIf(sched)
                m.Add(e_day == s_day + (task.duration_days - 1)).OnlyEnforceIf(sched)
                # 作業者ごとに実行不可な開始日を線形制約1本で禁止する（不在日・連休前制限・スキル外に対応）。
                for wid, wv in group_worker_vars.items():
                    allowed_days = set(valid_by_worker.get(wid, ()))
                    bad_vars = [dv for d, dv in tv.day_vars.items() if d not in allowed_days]
                    if bad_vars:
                        m.Add(sum(bad_vars) + wv <= 1)

            if task.required_worker_count > 1:
                _add_extra_workers(ctx, tv, valid_by_worker)

            # 同一区分内でタスク固有に許可されないリソース候補がある場合は禁止する。
            if task.requires_resource:
                allowed_rids = set(task_res_candidates[task.id])
                for rid, rv in group_resource_vars.items():
                    if rid not in allowed_rids:
                        m.Add(sched + rv <= 1)
                res_tvs.append(tv)

            ctx.task_vars[task.id] = tv
            group_tvs.append(tv)

        # 区分内で1工程でも割付される場合、区分共有の作業者をちょうど1人選ぶ。
        if len(group_tvs) == 1:
            group_active = group_tvs[0].scheduled
        else:
            group_active = m.NewBoolVar(f"dga_w_{gtag}")
            for tv in group_tvs:
                m.Add(tv.scheduled <= group_active)
            m.Add(group_active <= sum(tv.scheduled for tv in group_tvs))
        m.Add(sum(group_worker_vars.values()) == group_active)

        # 区分内のリソース必須工程が1つでも割付される場合、区分共有のリソースをちょうど1つ選ぶ。
        if res_tvs:
            if len(res_tvs) == 1:
                res_active = res_tvs[0].scheduled
            elif len(res_tvs) == len(group_tvs):
                res_active = group_active
            else:
                res_active = m.NewBoolVar(f"dga_r_{gtag}")
                for tv in res_tvs:
                    m.Add(tv.scheduled <= res_active)
                m.Add(res_active <= sum(tv.scheduled for tv in res_tvs))
            m.Add(sum(group_resource_vars.values()) == res_active)
            # 担当作業者が設定されたリソースを選んだ場合、そのリソースに紐づく作業者のみを許可する（HARD制約）。
            for rid, rv in group_resource_vars.items():
                allowed = p.resources[rid].allowed_worker_ids
                if allowed is None:
                    continue
                allowed_wvs = [group_worker_vars[wid] for wid in allowed if wid in group_worker_vars]
                if allowed_wvs:
                    m.Add(rv <= sum(allowed_wvs))
                else:
                    m.Add(rv == 0)

        # 前回計画の位置があれば初期解ヒントとして与える（共有変数は区分で1回だけ設定）。
        worker_hint_set = False
        resource_hint_set = False
        for tv in group_tvs:
            hint = tv.task.hint
            if hint is None:
                continue
            if tv.slot_vars:
                if (hint.worker_id, hint.start_day) in tv.slot_vars:
                    m.AddHint(tv.scheduled, 1)
                    m.AddHint(tv.start_day, hint.start_day)
                    for key, x in tv.slot_vars.items():
                        m.AddHint(x, 1 if key == (hint.worker_id, hint.start_day) else 0)
            elif hint.start_day in tv.day_vars and hint.start_day in task_valid_days[tv.task.id].get(hint.worker_id, ()):
                m.AddHint(tv.scheduled, 1)
                m.AddHint(tv.start_day, hint.start_day)
                for d, dv in tv.day_vars.items():
                    m.AddHint(dv, 1 if d == hint.start_day else 0)
            if not worker_hint_set and hint.worker_id in group_worker_vars:
                for wid, wv in group_worker_vars.items():
                    m.AddHint(wv, 1 if wid == hint.worker_id else 0)
                worker_hint_set = True
            if (
                not resource_hint_set
                and tv.task.requires_resource
                and hint.resource_id is not None
                and hint.resource_id in group_resource_vars
            ):
                hint_res = p.resources.get(hint.resource_id)
                if hint_res is not None and (
                    hint_res.allowed_worker_ids is None
                    or hint.worker_id in hint_res.allowed_worker_ids
                ):
                    for rid, rv in group_resource_vars.items():
                        m.AddHint(rv, 1 if rid == hint.resource_id else 0)
                    resource_hint_set = True


def _add_extra_workers(
    ctx: _DayBuildContext, tv: _DayTaskVars, valid_by_worker: dict[int, list[int]]
) -> None:
    """日程と設備は共通担当者と共有し、空き・スキル条件を満たす追加担当だけを選択する。"""
    m, p = ctx.model, ctx.problem
    starts = _task_start_day_exprs(tv)
    for wid, days in valid_by_worker.items():
        selected = m.NewBoolVar(f"dextra_{tv.task.id}_{wid}")
        tv.extra_workers[wid] = selected
        # 未割付または勤務できない日から開始する場合は選択不可。共通担当者との重複も防ぐ。
        available = set(days)
        unavailable = sum(expr for day, expr in starts.items() if day not in available)
        m.Add(selected + unavailable <= tv.scheduled)
        m.Add(selected + tv.worker_vars[wid] <= 1)
        for rid, rv in tv.resource_vars.items():
            allowed = p.resources[rid].allowed_worker_ids
            if allowed is not None and wid not in allowed:
                m.Add(selected + rv <= 1)
    m.Add(sum(tv.extra_workers.values()) <= tv.task.required_worker_count - 1)


# タスクが各開始稼働日に配置されたかを表す線形表現（開始日 -> 変数または和）を返す。
def _task_start_day_exprs(tv: _DayTaskVars) -> dict[int, Any]:
    if tv.day_vars:
        return dict(tv.day_vars)
    by_day: dict[int, list[Any]] = defaultdict(list)
    for (_wid, start_d), x in tv.slot_vars.items():
        by_day[start_d].append(x)
    return {d: (xs[0] if len(xs) == 1 else sum(xs)) for d, xs in by_day.items()}


# 同一オーダーの隣接工程について、最小・最大稼働日間隔制約を追加する。
def _add_dependencies(ctx: _DayBuildContext) -> None:
    m = ctx.model
    for dep in ctx.problem.dependencies:
        a = ctx.task_vars.get(dep.pred)
        b = ctx.task_vars.get(dep.succ)
        if a is None or b is None:
            continue
        # 両方がロック済みの場合は手動固定を受け入れ、違反は評価処理で検出する。
        if a.task.lock is not None and b.task.lock is not None:
            continue
        m.AddImplication(b.scheduled, a.scheduled)
        both = [a.scheduled, b.scheduled]
        if dep.max_lag_days is not None and dep.max_lag_days == dep.min_lag_days:
            # 間隔が固定の隣接工程（例: エージング→ガス校正の1稼働日固定）は等式で直結する。
            m.Add(b.start_day == a.end_day + dep.min_lag_days).OnlyEnforceIf(both)
            # 後続工程が開始日変数を持つ場合はブール変数同士も直接結び、制約伝播を速める。
            if b.day_vars:
                if a.task.lock is not None:
                    fixed_b_day = a.task.lock.end_day + dep.min_lag_days
                    for d_b, b_dv in b.day_vars.items():
                        if d_b != fixed_b_day:
                            m.Add(b_dv == 0)
                else:
                    a_starts = _task_start_day_exprs(a)
                    offset = (a.task.duration_days - 1) + dep.min_lag_days
                    for d_b, b_dv in b.day_vars.items():
                        a_expr = a_starts.get(d_b - offset)
                        if a_expr is None:
                            m.Add(b_dv == 0)
                        else:
                            m.Add(b_dv <= a_expr)
        else:
            m.Add(b.start_day >= a.end_day + dep.min_lag_days).OnlyEnforceIf(both)
            if dep.max_lag_days is not None:
                m.Add(b.start_day <= a.end_day + dep.max_lag_days).OnlyEnforceIf(both)


def _exception_day_slots(
    ctx: _DayBuildContext, locked: DailyLoads, *, for_resource: bool,
) -> Iterator[tuple[int, int, _DayTaskVars, Any]]:
    """日別設定日について、固定済みの数量に追加する担当先・日・代表工程・計上条件を返す。"""
    p, m = ctx.problem, ctx.model
    targets = p.resources if for_resource else p.workers
    counted = locked.resource_groups if for_resource else locked.worker_groups
    days_by_target = {
        target.id: target.daily_quantity_exceptions
        for target in targets.values() if target.daily_quantity_exceptions
    }
    if not days_by_target:
        return

    # 同じオーダー・工程区分の非固定工程は担当先の選択変数を共有する。
    grouped: dict[GroupKey, list[_DayTaskVars]] = defaultdict(list)
    for tv in ctx.task_vars.values():
        if tv.task.lock is not None:
            continue
        if not tv.worker_vars or (for_resource and not tv.resource_vars):
            continue
        order = p.orders.get(tv.task.order_id)
        if (
            order is None
            or order.exclude_from_daily_cap
            or tv.task.exclude_from_daily_cap
            or order.quantity_scaled <= 0
        ):
            continue
        grouped[tv.task.group_key].append(tv)

    for group, tasks in grouped.items():
        # 各区分の担当先は共通なので、対象日ごとに工程の有無を先にまとめる。
        representative = tasks[0]
        choices = representative.resource_vars if for_resource else representative.worker_vars
        targets_by_day: dict[int, list[int]] = defaultdict(list)
        for target_id in choices:
            for day in days_by_target.get(target_id, ()):
                if (target_id, day, group) not in counted:
                    targets_by_day[day].append(target_id)

        for day, target_ids in targets_by_day.items():
            day_vars = []
            for tv in tasks:
                day_active = _task_day_active_vars(ctx, tv).get(day)
                if day_active is not None:
                    day_vars.append(day_active)
            if not day_vars:
                continue
            tag = f"{'r' if for_resource else 'w'}_{_group_tag(group)}_{day}"
            # 複数工程が同じ日に重なっても、最大値は1なので区分の数量を一度だけ加える。
            active = day_vars[0]
            if len(day_vars) > 1:
                active = m.NewBoolVar(f"dexc_active_{tag}")
                m.AddMaxEquality(active, day_vars)
            for target_id in target_ids:
                # 当日の作業と担当先の選択が両方成立するときだけ数量を加える。
                used = m.NewBoolVar(f"dexc_used_{tag}_{target_id}")
                m.AddMinEquality(used, [active, choices[target_id]])
                if not for_resource:
                    # 日別設定日は後続工程だけの参加も含め、同じ人・日・区分を一度だけ数える。
                    flags = [used]
                    for tv in tasks:
                        extra = tv.extra_workers.get(target_id)
                        if extra is None:
                            continue
                        occupied = _task_day_active_vars(ctx, tv).get(day)
                        if occupied is not None:
                            flag = m.NewBoolVar(f"dexc_extra_{tv.task.id}_{target_id}_{day}")
                            m.AddMinEquality(flag, [extra, occupied])
                            flags.append(flag)
                    if len(flags) > 1:
                        used = m.NewBoolVar(f"dexc_any_{tag}_{target_id}")
                        m.AddMaxEquality(used, flags)
                yield target_id, day, representative, used


# 作業者×稼働日ごとの1日作業台数上限制約を追加する。
# 作業者×工程区分の作業負荷除外（別枠）を考慮し、超過分のみ1日上限へ合算する。
# 当日使用するリソースの1日上限が作業者上限より小さい場合は、そのリソース上限へ作業者の1日合計上限を引き下げる。
def _add_daily_capacity(ctx: _DayBuildContext, fixed: DailyLoads) -> None:
    m, p = ctx.model, ctx.problem
    locked_qty = fixed.worker_qty
    # (worker_id, day_idx) -> [(変数, 数量, 工程区分ID), ...]
    free_terms: dict[tuple[int, int], list[tuple[Any, int, int | None]]] = defaultdict(list)
    # (worker_id, day_idx, resource_id) ごとに「その作業者がその日にそのリソースを使う条件」を収集する。
    free_worker_res_slots: dict[tuple[int, int, int], list[tuple[Any, Any]]] = defaultdict(list)

    # 日別設定日は先頭・後続をまとめ、通常日の集計からは除く。
    for wid, d, tv, used in _exception_day_slots(ctx, fixed, for_resource=False):
        free_terms[(wid, d)].append((used, p.orders[tv.task.order_id].quantity_scaled, tv.task.process_group_id))
        for rid, selected in tv.resource_vars.items():
            free_worker_res_slots[(wid, d, rid)].append((used, selected))

    for tv in ctx.task_vars.values():
        task = tv.task
        if task.lock is not None or not task.counts_for_daily_cap:
            continue
        order = p.orders.get(task.order_id)
        if order is None or order.quantity_scaled <= 0:
            continue
        qty = order.quantity_scaled

        # 作業者×稼働日ごとの占有スロットを集計し、台数合計とリソース上限引き下げの両方に使用する。
        worker_day_slots: dict[tuple[int, int], list[Any]] = defaultdict(list)
        for (wid, start_d), x in tv.slot_vars.items():
            for d in range(start_d, start_d + task.duration_days):
                if 0 <= d < p.num_days and d not in p.workers[wid].daily_quantity_exceptions:
                    free_terms[(wid, d)].append((x, qty, task.process_group_id))
                    worker_day_slots[(wid, d)].append(x)

        # 通常日の追加担当者にも工程の全台数を計上する。設備の負荷は工程単位で別途集計。
        for wid, selected in tv.extra_workers.items():
            for d, active in _task_day_active_vars(ctx, tv).items():
                if d in p.workers[wid].daily_quantity_exceptions:
                    continue
                used = m.NewBoolVar(f"dextra_day_{task.id}_{wid}_{d}")
                m.AddMinEquality(used, [selected, active])
                free_terms[(wid, d)].append((used, qty, task.process_group_id))
                worker_day_slots[(wid, d)].append(used)

        if task.counts_for_resource_cap and tv.resource_vars:
            for (wid, d), xs in worker_day_slots.items():
                bounded_rids = [
                    rid for rid in tv.resource_vars
                    if rid in p.resources and p.resources[rid].daily_limit(d) is not None
                ]
                if not bounded_rids:
                    continue
                if len(xs) == 1:
                    w_day_act = xs[0]
                else:
                    w_day_act = m.NewBoolVar(f"dwda_{task.id}_{wid}_{d}")
                    m.Add(w_day_act == sum(xs))
                for rid in bounded_rids:
                    free_worker_res_slots[(wid, d, rid)].append((w_day_act, tv.resource_vars[rid]))

    # (worker_id, day_idx) ごとの除外後実効負荷式をキャッシュし、通常上限と設備引き下げ上限で共用する。
    eff_expr_cache: dict[tuple[int, int], Any] = {}

    def effective_load_expr(wid: int, d: int) -> Any:
        key = (wid, d)
        cached = eff_expr_cache.get(key)
        if cached is not None:
            return cached
        worker = p.workers[wid]
        terms = free_terms[key]
        active_excl = worker.active_cap_exclusions(d)
        locked_eff = locked_qty.get(key, 0)
        if not active_excl:
            expr = locked_eff + sum(qty * x for x, qty, _ in terms)
            eff_expr_cache[key] = expr
            return expr
        # 除外対象外の通常項と、除外対象の工程区分別項へ分ける。
        normal_terms: list[tuple[Any, int]] = []
        excl_terms_by_pg: dict[int, list[tuple[Any, int]]] = defaultdict(list)
        for x, qty, pg_id in terms:
            if pg_id is not None and pg_id in active_excl:
                excl_terms_by_pg[pg_id].append((x, qty))
            else:
                normal_terms.append((x, qty))
        # 非固定タスクが存在する除外区分は、固定分と非固定分を合算してから除外するため一度差し引く。
        const_part = locked_eff - sum(
            max(0, fixed.worker_pg_qty.get((wid, d, pg_id), 0) - active_excl[pg_id])
            for pg_id in excl_terms_by_pg
        )
        lin_terms: list[tuple[Any, int]] = list(normal_terms)
        for pg_id, pg_terms in excl_terms_by_pg.items():
            excl = active_excl[pg_id]
            locked_pg = fixed.worker_pg_qty.get((wid, d, pg_id), 0)
            max_raw = locked_pg + sum(qty for _, qty in pg_terms)
            if max_raw <= excl:
                # 全タスクが入っても除外枠を超えない場合は超過分0のため変数不要。
                continue
            if locked_pg >= excl:
                # 固定分だけで除外枠を使い切っている場合は、非固定分がそのまま超過分となる。
                const_part += locked_pg - excl
                lin_terms.extend(pg_terms)
                continue
            # 非負の超過変数 excess >= max(0, locked_pg + free_pg - excl) で線形化する。
            excess = m.NewIntVar(0, max_raw - excl, f"dwex_{wid}_{d}_{pg_id}")
            m.Add(excess >= locked_pg + sum(qty * x for x, qty in pg_terms) - excl)
            lin_terms.append((excess, 1))
        expr = const_part + sum(qty * x for x, qty in lin_terms)
        eff_expr_cache[key] = expr
        return expr

    # 作業者本来の1日上限（およびロック済み使用リソースによる引き下げ上限）を適用する。
    base_caps: dict[tuple[int, int], int | None] = {}
    for (wid, d) in free_terms:
        worker = p.workers.get(wid)
        if worker is None:
            continue
        fixed_limit = fixed.worker_min_resource.get((wid, d))
        base_cap = minimum_daily_limit(worker.daily_limit(d), fixed_limit[0] if fixed_limit else None)
        base_caps[(wid, d)] = base_cap
        if base_cap is None:
            continue
        # ロック済みタスクだけで既に上限を超えている日は、実効負荷を増やす追加割付のみを禁止する。
        locked_eff = locked_qty.get((wid, d), 0)
        m.Add(effective_load_expr(wid, d) <= max(base_cap, locked_eff))

    # 非ロックタスクで作業者上限より小さいリソースを使う日は、その日の作業者合計上限をリソース上限へ引き下げる。
    for (wid, d, rid), triggers in free_worker_res_slots.items():
        res = p.resources.get(rid)
        res_cap = res.daily_limit(d) if res is not None else None
        if res_cap is None:
            continue
        if not free_terms.get((wid, d)):
            continue
        base_cap = base_caps.get((wid, d))
        # ベース上限の方が既に厳しい（同じまたは小さい）場合は追加制約不要。
        if base_cap is not None and res_cap >= base_cap:
            continue
        locked_eff = locked_qty.get((wid, d), 0)
        if locked_eff >= res_cap:
            # 既にロック済み実効台数がリソース上限以上の日は、このリソースを使う非ロック割付自体を禁止する。
            for w_day_act, rv in triggers:
                m.Add(w_day_act + rv <= 1)
            continue
        used_res = m.NewBoolVar(f"dwru_{wid}_{d}_{rid}")
        for w_day_act, rv in triggers:
            m.Add(used_res == 1).OnlyEnforceIf([w_day_act, rv])
        m.Add(effective_load_expr(wid, d) <= res_cap).OnlyEnforceIf(used_res)


# 非ロックタスクが各稼働日 d に占有しているかを表すブール変数（稼働日 -> BoolVar）をキャッシュ付きで返す。
def _task_day_active_vars(ctx: _DayBuildContext, tv: _DayTaskVars) -> dict[int, Any]:
    task = tv.task
    cached = ctx.day_active_cache.get(task.id)
    if cached is not None:
        return cached
    m, num_days = ctx.model, ctx.problem.num_days
    day_slots: dict[int, list[Any]] = defaultdict(list)
    if tv.slot_vars:
        for (_wid, start_d), x in tv.slot_vars.items():
            for d in range(start_d, start_d + task.duration_days):
                if 0 <= d < num_days:
                    day_slots[d].append(x)
    else:
        for start_d, dv in tv.day_vars.items():
            for d in range(start_d, start_d + task.duration_days):
                if 0 <= d < num_days:
                    day_slots[d].append(dv)
    active_by_day: dict[int, Any] = {}
    for d, xs in day_slots.items():
        if len(xs) == 1:
            active_by_day[d] = xs[0]
        else:
            day_act = m.NewBoolVar(f"dda_{task.id}_{d}")
            m.Add(day_act == sum(xs))
            active_by_day[d] = day_act
    ctx.day_active_cache[task.id] = active_by_day
    return active_by_day


# 設備の日別設定は担当作業者の日別設定と独立して適用する。
def _add_resource_daily_capacity(ctx: _DayBuildContext, fixed: DailyLoads) -> None:
    m, p = ctx.model, ctx.problem
    locked_qty = fixed.resource_qty
    free_qty_terms: dict[tuple[int, int], list[tuple[Any, int]]] = defaultdict(list)

    for rid, d, tv, used in _exception_day_slots(ctx, fixed, for_resource=True):
        free_qty_terms[(rid, d)].append((used, p.orders[tv.task.order_id].quantity_scaled))

    # 通常日は従来どおり先頭工程だけを計上する。
    for tv in ctx.task_vars.values():
        task = tv.task
        if task.lock is not None or not task.counts_for_resource_cap:
            continue
        order = p.orders.get(task.order_id)
        if order is None or order.quantity_scaled <= 0:
            continue
        qty = order.quantity_scaled

        if not tv.resource_vars:
            continue
        # 日別設定日は上で計上済みのため、通常上限のある日だけを集計する。
        for d, day_act in _task_day_active_vars(ctx, tv).items():
            for rid, rv in tv.resource_vars.items():
                resource = p.resources.get(rid)
                if resource is None or resource.daily_capacity_qty is None or d in resource.daily_quantity_exceptions:
                    continue
                # リソース選択（rv）と稼働日占有（day_act）の論理積を線形制約で表現する。
                used = m.NewBoolVar(f"dru_{task.id}_{rid}_{d}")
                m.Add(used <= rv)
                m.Add(used <= day_act)
                m.Add(used >= rv + day_act - 1)
                free_qty_terms[(rid, d)].append((used, qty))

    # 1日の稼働上限数量制約（リソースを使用する各工程のオーダー数量を合計）。
    for (rid, d), terms in free_qty_terms.items():
        res = p.resources.get(rid)
        res_cap = res.daily_limit(d) if res is not None else None
        if res_cap is None:
            continue
        remaining = max(0, res_cap - locked_qty.get((rid, d), 0))
        m.Add(sum(qty * u for u, qty in terms) <= remaining)


@dataclass
class _GroupingUnit:
    """まとめ対象の評価単位（1オーダー×1工程区分）。"""

    order_id: int
    pg_key: tuple[Any, ...]
    product_id: int | None
    base_day: int
    tvs: list[_DayTaskVars]
    res_tvs: list[_DayTaskVars]
    candidate_rids: set[int]
    has_resource: bool


# 基準日（標準作業日）の昇順に並べ、先頭オーダーの基準日から range_days 稼働日先以内ごとにウィンドウ分割する。
def _partition_grouping_windows(units: list[_GroupingUnit], range_days: int) -> list[list[_GroupingUnit]]:
    ordered = sorted(units, key=lambda u: (u.base_day, u.order_id))
    windows: list[list[_GroupingUnit]] = []
    cur_window: list[_GroupingUnit] = []
    window_start: int | None = None
    for unit in ordered:
        if window_start is None or unit.base_day > window_start + range_days:
            if len({u.order_id for u in cur_window}) >= 2:
                windows.append(cur_window)
            cur_window = [unit]
            window_start = unit.base_day
        else:
            cur_window.append(unit)
    if len({u.order_id for u in cur_window}) >= 2:
        windows.append(cur_window)
    return windows


# 稼働日ごとの活動フラグ（True＝ロック固定稼働 / BoolVar＝可変稼働）から立ち上げ回数を数えて目的関数へ加算する。
def _add_run_start_penalties(
    ctx: _DayBuildContext,
    tag: str,
    day_activity: dict[int, Any],
    weight: int,
) -> None:
    if not weight or not day_activity:
        return
    m = ctx.model
    for d in sorted(day_activity):
        cur = day_activity[d]
        prev = day_activity.get(d - 1)
        # 前稼働日にこのバケットの稼働があり得ない場合は、当日の稼働そのものが立ち上げになる。
        if prev is None:
            if cur is not True:
                ctx.add_penalty(cur, weight)
            continue
        # 前稼働日がロック固定で稼働確定なら、当日は連続扱いとなり立ち上げは起きない。
        if prev is True:
            continue
        # 当日がロック固定で稼働確定なら、前稼働日が非稼働のときだけ立ち上げになる。
        if cur is True:
            ctx.add_penalty(1 - prev, weight)
            continue
        # 前日0・当日1のときだけ1以上になる立ち上げ変数を作り、飛び飛びの実施を抑える。
        sr = m.NewBoolVar(f"dgs_{tag}_{d}")
        m.Add(sr >= cur - prev)
        ctx.add_penalty(sr, weight)


# 同じ製品または同じリソースを利用する工程区分を、基準日から指定稼働日範囲内で固めるペナルティを追加する。
def _add_grouping_penalties(ctx: _DayBuildContext, grouping_w: int) -> None:
    m, p = ctx.model, ctx.problem
    range_days = p.grouping_range_days
    if range_days <= 0 or grouping_w <= 0:
        return

    # 同一オーダー×同一工程区分ごとにまとめ単位を組み立てる。
    by_order_group: dict[tuple[Any, ...], list[_DayTaskVars]] = defaultdict(list)
    for tv in ctx.task_vars.values():
        by_order_group[tv.task.group_key].append(tv)

    by_res_axis: dict[tuple[tuple[Any, ...], int], list[_GroupingUnit]] = defaultdict(list)
    by_prod_axis: dict[tuple[tuple[Any, ...], int], list[_GroupingUnit]] = defaultdict(list)

    for tvs in by_order_group.values():
        first_task = tvs[0].task
        order = p.orders.get(first_task.order_id)
        if order is None:
            continue
        # 工程区分の基準日は、区分内で最も早い標準作業日（計画開始前は0に丸める）を使う。
        std_days = [tv.task.standard_day_idx for tv in tvs if tv.task.standard_day_idx is not None]
        if not std_days:
            continue
        base_day = max(0, min(std_days))

        if first_task.process_group_id is not None:
            pg_key: tuple[Any, ...] = ("pg", first_task.process_group_id)
        elif first_task.product_process_id is not None:
            pg_key = ("pp", first_task.product_process_id)
        else:
            continue

        res_tvs = [tv for tv in tvs if tv.task.requires_resource]
        candidate_rids: set[int] = set()
        for tv in res_tvs:
            if tv.task.lock is not None:
                if tv.task.lock.resource_id is not None:
                    candidate_rids.add(tv.task.lock.resource_id)
            else:
                candidate_rids.update(tv.resource_vars.keys())
        has_resource = bool(res_tvs and candidate_rids)

        unit = _GroupingUnit(
            order_id=order.id,
            pg_key=pg_key,
            product_id=order.product_id,
            base_day=base_day,
            tvs=tvs,
            res_tvs=res_tvs,
            candidate_rids=candidate_rids,
            has_resource=has_resource,
        )
        # リソースを使う工程区分は、候補リソースごとに「同じリソースを使う工程区分」軸へ登録する。
        if has_resource:
            for rid in sorted(candidate_rids):
                by_res_axis[(pg_key, rid)].append(unit)
        # 製品が紐づく工程区分は、リソース有無にかかわらず「同じ製品」軸へ登録する。
        if order.product_id is not None:
            by_prod_axis[(pg_key, order.product_id)].append(unit)

    # 軸1：同じ工程区分 × 同じリソース（製品が異なっていても固める）。
    res_bucket_seq = 0
    for (_pg_key, rid), units in by_res_axis.items():
        for window in _partition_grouping_windows(units, range_days):
            res_bucket_seq += 1
            locked_days: set[int] = set()
            day_terms: dict[int, list[tuple[Any, Any]]] = defaultdict(list)
            for unit in window:
                for tv in unit.res_tvs:
                    if tv.task.lock is not None:
                        if tv.task.lock.resource_id == rid:
                            for d in range(tv.task.lock.start_day, tv.task.lock.end_day + 1):
                                if 0 <= d < p.num_days:
                                    locked_days.add(d)
                        continue
                    rv = tv.resource_vars.get(rid)
                    if rv is None:
                        continue
                    for d, day_act in _task_day_active_vars(ctx, tv).items():
                        day_terms[d].append((day_act, rv))

            day_activity: dict[int, Any] = {}
            for d in sorted(locked_days | set(day_terms.keys())):
                if d in locked_days:
                    day_activity[d] = True
                    continue
                act = m.NewBoolVar(f"dga_r_{res_bucket_seq}_{d}")
                for day_act, rv in day_terms[d]:
                    # タスク稼働(day_act)かつリソース選択(rv)のときだけ act == 1 を強制する。
                    m.Add(act >= day_act + rv - 1)
                day_activity[d] = act
            _add_run_start_penalties(ctx, f"r_{res_bucket_seq}", day_activity, grouping_w)

    # 軸2：同じ工程区分 × 同じ製品（リソースなしは主重み、リソースありは同リソース内の連続化補助重み）。
    prod_bucket_seq = 0
    for (_pg_key, _prod_id), units in by_prod_axis.items():
        for window in _partition_grouping_windows(units, range_days):
            prod_bucket_seq += 1
            locked_days = set()
            prod_day_terms: dict[int, list[Any]] = defaultdict(list)
            for unit in window:
                for tv in unit.tvs:
                    if tv.task.lock is not None:
                        for d in range(tv.task.lock.start_day, tv.task.lock.end_day + 1):
                            if 0 <= d < p.num_days:
                                locked_days.add(d)
                        continue
                    for d, day_act in _task_day_active_vars(ctx, tv).items():
                        prod_day_terms[d].append(day_act)

            day_activity = {}
            for d in sorted(locked_days | set(prod_day_terms.keys())):
                if d in locked_days:
                    day_activity[d] = True
                    continue
                act = m.NewBoolVar(f"dga_p_{prod_bucket_seq}_{d}")
                for day_act in prod_day_terms[d]:
                    m.Add(act >= day_act)
                day_activity[d] = act
            # リソース必須区分では軸1と合算されるため補助重み（半分）にし、同じ製品かつ同じリソースを最優先にする。
            has_res_unit = any(u.has_resource for u in window)
            prod_w = max(1, grouping_w // 2) if has_res_unit else grouping_w
            _add_run_start_penalties(ctx, f"p_{prod_bucket_seq}", day_activity, prod_w)


# 未割付・出荷日超過・標準日からのずれ（前倒し優先）・安定性の目的関数を組み立てる。
def _add_objective(ctx: _DayBuildContext) -> None:
    m, p = ctx.model, ctx.problem
    num_days = max(1, p.num_days)
    max_bound = max(
        num_days + 10,
        max((t.lock.end_day for t in p.tasks.values() if t.lock is not None), default=0) + 10,
    )

    # 計算設定の重みをそのまま適用する（実験検証のため下限ガードは設けない）。
    unsched_w = ctx.weight("unscheduled")
    late_w = 0 if p.lateness_hard else ctx.weight("lateness")
    task_deadline_w = ctx.weight("task_deadline")
    grouping_w = ctx.weight("grouping") if p.grouping_range_days > 0 else 0
    late_shift_w = ctx.weight("late_shift")
    early_shift_w = ctx.weight("early_shift")
    worker_priority_w = ctx.weight("worker_priority")
    shortage_w = ctx.weight("worker_shortage")
    stab_w = ctx.weight("stability")
    ctx.objective_weights = {
        "unscheduled": unsched_w, "lateness": late_w, "task_deadline": task_deadline_w,
        "grouping": grouping_w,
        "late_shift": late_shift_w, "early_shift": early_shift_w,
        "worker_shortage": shortage_w,
        "worker_priority": worker_priority_w, "stability": stab_w,
    }

    # 出荷後工程も未割付・標準日ずれの評価対象だが、出荷遅延の集計からは除く。
    pre_shipment_by_order: dict[int, list[_DayTaskVars]] = defaultdict(list)
    for tv in ctx.task_vars.values():
        if not tv.task.is_post_shipment:
            pre_shipment_by_order[tv.task.order_id].append(tv)
        # 未割付時も不足分を免除して有利にならないよう、確保できた追加人数に応じて減点を減らす。
        if tv.extra_workers:
            target = tv.task.required_worker_count - 1
            ctx.add_penalty(target - sum(tv.extra_workers.values()), shortage_w)
        order = p.orders.get(tv.task.order_id)
        # 納期制約がHARDのときは、オーダー優先度倍率を未割付ペナルティへ適用して高優先度オーダーを守る。
        if p.lateness_hard and order is not None:
            ctx.add_penalty(1 - tv.scheduled, unsched_w * priority_factor(order.priority) // 10)
        else:
            ctx.add_penalty(1 - tv.scheduled, unsched_w)

    # オーダー単位の出荷日超過（SOFT設定時のみ減点評価。HARD設定時は配置候補で禁止済み）
    if not p.lateness_hard:
        for order_id, tvs in pre_shipment_by_order.items():
            order = p.orders.get(order_id)
            if order is None or order.shipping_day_idx is None:
                continue
            # 出荷日の1稼働日前までを許容上限（遅れ0）とする。
            target_finish = order.shipping_day_idx - 1
            min_end = min([0, target_finish] + [tv.task.lock.end_day for tv in tvs if tv.task.lock is not None])
            order_end = m.NewIntVar(min_end, max_bound, f"doend_{order_id}")
            for tv in tvs:
                m.Add(order_end >= tv.end_day).OnlyEnforceIf(tv.scheduled)
                m.Add(order_end >= num_days).OnlyEnforceIf(tv.scheduled.Not())
            late_days = m.NewIntVar(0, max_bound + abs(target_finish) + 10, f"dlate_{order_id}")
            m.Add(late_days >= order_end - target_finish)
            ctx.add_penalty(late_days, late_w * priority_factor(order.priority) // 10)

    # タスク単位の標準作業日からのずれ（後ろ倒し > 前倒し とし、前倒し分散を優先する）
    for tv in ctx.task_vars.values():
        task = tv.task
        if task.lock is not None:
            continue
        if task.deadline_day_idx is not None:
            t_late = m.NewIntVar(0, max_bound + abs(task.deadline_day_idx) + 10, f"dtlate_{task.id}")
            m.Add(t_late >= tv.end_day - task.deadline_day_idx).OnlyEnforceIf(tv.scheduled)
            ctx.add_penalty(t_late, task_deadline_w)

        if task.standard_day_idx is not None:
            # 標準日が計画開始日より前の場合は計画初日（0）を目標日として扱う。
            std = max(0, task.standard_day_idx)
            max_span = max_bound + abs(std) + 10
            early = m.NewIntVar(0, max_span, f"dearly_{task.id}")
            late_s = m.NewIntVar(0, max_span, f"dlshift_{task.id}")
            m.Add(early >= std - tv.start_day).OnlyEnforceIf(tv.scheduled)
            m.Add(late_s >= tv.start_day - std).OnlyEnforceIf(tv.scheduled)
            ctx.add_penalty(early, early_shift_w)
            ctx.add_penalty(late_s, late_shift_w)

        # 教育対象の優先作業者が候補にいる場合、工程区分ごとに1回だけ非優先作業者の選択へペナルティを課す。
        if worker_priority_w and task.is_group_head and task.priority_worker_ids:
            non_priority_vars = [
                wv for wid, wv in tv.worker_vars.items()
                if wid not in task.priority_worker_ids
            ]
            has_priority_candidate = any(wid in task.priority_worker_ids for wid in tv.usable_worker_ids)
            if has_priority_candidate and non_priority_vars:
                for wv in non_priority_vars:
                    ctx.add_penalty(wv, worker_priority_w)

        # REPAIRスコープ時は前回計画からの作業日・作業者変更を抑える。
        if stab_w and task.hint is not None:
            dev = m.NewIntVar(0, max_bound + num_days, f"ddev_{task.id}")
            m.Add(dev >= tv.start_day - task.hint.start_day).OnlyEnforceIf(tv.scheduled)
            m.Add(dev >= task.hint.start_day - tv.start_day).OnlyEnforceIf(tv.scheduled)
            ctx.add_penalty(dev, stab_w * 10)
            for wid in task.hint.worker_ids:
                w_var = tv.worker_vars.get(wid)
                if w_var is not None:
                    ctx.add_penalty(1 - w_var - tv.extra_workers.get(wid, 0), stab_w * 30)
            if task.hint.resource_id is not None:
                r_var = tv.resource_vars.get(task.hint.resource_id)
                if r_var is not None:
                    ctx.add_penalty(1 - r_var, stab_w * 20)

    # 同じ製品・同じリソースを利用する工程区分を基準日から指定稼働日範囲内で固める評価を追加する。
    _add_grouping_penalties(ctx, grouping_w)

    if ctx.objective:
        m.Minimize(sum(coef * expr for expr, coef in ctx.objective))


# 固定済みの工程を検証・ボードと同じ形式に揃え、同日・同区分の数量を一度だけ差し引く。
def _locked_assignments(problem: DayProblem) -> list[SAssignment]:
    return [
        SAssignment(
            task_id=t.id,
            resource_id=t.lock.resource_id,
            start=t.lock.start_day,
            end=t.lock.end_day,
            setup=0,
            locked=True,
            worker_ids=t.lock.worker_ids,
        )
        for t in problem.tasks.values()
        if t.lock is not None
    ]


# DayProblem から日次バケット用の CP-SAT モデルを構築する。
def build_day_model(problem: DayProblem) -> _DayBuildContext:
    ctx = _DayBuildContext(problem=problem, model=cp_model.CpModel())
    _add_tasks(ctx)
    _add_dependencies(ctx)
    fixed = collect_daily_loads(problem, _locked_assignments(problem))
    _add_daily_capacity(ctx, fixed)
    _add_resource_daily_capacity(ctx, fixed)
    _add_objective(ctx)
    return ctx


# 日次バケット問題を CP-SAT で解き、作業者と稼働日インデックスの割付結果を返す。
def solve_day_problem(
    problem: DayProblem,
    workers: int = 8,
    on_progress: Callable[[dict], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    max_time_seconds: float | None = None,
) -> SolveResult:
    if problem.num_days == 0:
        locked_out = _locked_assignments(problem)
        return SolveResult(
            "OPTIMAL", 0.0, 0.0, 0.0, locked_out, ["計画期間内に稼働日がありません"],
            stop_reason="NO_WORKING_DAYS",
        )

    model_started = perf_counter()
    ctx = build_day_model(problem)
    model_seconds = perf_counter() - model_started
    solver, result = solve_model(
        ctx.model, workers, on_progress, should_stop, max_time_seconds=max_time_seconds
    )
    result.model_seconds = model_seconds
    result.notes = ctx.notes
    result.objective_weights = ctx.objective_weights
    if result.status not in ("OPTIMAL", "FEASIBLE"):
        return result

    for tv in ctx.task_vars.values():
        if not solver.BooleanValue(tv.scheduled):
            continue
        chosen_worker = next(wid for wid, wv in tv.worker_vars.items() if solver.BooleanValue(wv))
        # 固定配置では追加担当も含めて保持する。共通担当が誰でも同じ組合せは同一結果とする。
        assigned_workers = tv.task.lock.worker_ids if tv.task.lock else tuple(sorted(
            [chosen_worker] + [wid for wid, selected in tv.extra_workers.items() if solver.BooleanValue(selected)]
        ))
        chosen_resource = next((rid for rid, rv in tv.resource_vars.items() if solver.BooleanValue(rv)), None)
        result.assignments.append(SAssignment(
            task_id=tv.task.id,
            resource_id=chosen_resource,
            start=solver.Value(tv.start_day),
            end=solver.Value(tv.end_day),
            setup=0,
            locked=tv.task.lock is not None,
            worker_ids=assigned_workers,
        ))
    return result
