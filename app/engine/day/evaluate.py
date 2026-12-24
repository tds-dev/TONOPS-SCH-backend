"""日次バケット方式のスケジュール検証と KPI 算出（純粋Python）。

自動計算後の結果評価と、手動編集時の保存前検証で共通使用する。
"""
from collections import defaultdict
from dataclasses import dataclass, field

from app.core.timeutil import weekday_number
from app.engine.common.constants import DAY_NAMES
from app.engine.common.result import SAssignment, Violation
from app.engine.day.problem import DayProblem, GroupKey, fmt_qty, minimum_daily_limit


@dataclass
class DailyLoads:
    """割付の検証・負荷率・ボードで共用する、担当先と稼働日ごとの計上結果。"""

    # 固定割付と同じ日に同一区分を追加する際も、計上済みの組み合わせを参照する。
    worker_groups: set[tuple[int, int, GroupKey]] = field(default_factory=set)
    resource_groups: set[tuple[int, int, GroupKey]] = field(default_factory=set)
    # 作業者×日ごとの除外後実効負荷（1日上限判定・負荷率・ボード表示に使用）。
    worker_qty: dict[tuple[int, int], int] = field(default_factory=lambda: defaultdict(int))
    # 作業者×日ごとの除外前の計上台数合計。
    worker_raw_qty: dict[tuple[int, int], int] = field(default_factory=lambda: defaultdict(int))
    # 作業者×日ごとに別枠として除外された台数合計。
    worker_excluded_qty: dict[tuple[int, int], int] = field(default_factory=lambda: defaultdict(int))
    # 作業者×日×工程区分ごとの除外前合計（ソルバーの固定負荷と非固定負荷の合算に使用）。
    worker_pg_qty: dict[tuple[int, int, int | None], int] = field(default_factory=lambda: defaultdict(int))
    worker_last_task: dict[tuple[int, int], int] = field(default_factory=dict)
    worker_min_resource: dict[tuple[int, int], tuple[int, str]] = field(default_factory=dict)
    resource_qty: dict[tuple[int, int], int] = field(default_factory=lambda: defaultdict(int))
    resource_tasks: dict[tuple[int, int], list[int]] = field(default_factory=lambda: defaultdict(list))
    over_batch: set[tuple[int, int]] = field(default_factory=set)


def collect_daily_loads(problem: DayProblem, assignments: list[SAssignment]) -> DailyLoads:
    """日別設定のある担当先では、同日の同一オーダー・工程区分を後続工程も含めて1回数える。"""
    loads = DailyLoads()
    for a in assignments:
        task = problem.tasks.get(a.task_id)
        if task is None:
            continue
        order = problem.orders.get(task.order_id)
        if order is None or order.quantity_scaled <= 0:
            continue
        worker = problem.workers.get(a.worker_id)
        resource = problem.resources.get(a.resource_id) if task.requires_resource else None
        for day in range(max(0, a.start), min(problem.num_days, a.end + 1)):
            # 同時作業台数の制限は日上限の除外製品にも適用する。
            if resource and resource.capacity_qty is not None and order.quantity_scaled > resource.capacity_qty:
                loads.over_batch.add((resource.id, day))
            # 日上限除外の製品または工程（夜間エイジングなど）は作業者・設備の日別上限から除く。
            if order.exclude_from_daily_cap or task.exclude_from_daily_cap:
                continue

            if worker and (task.counts_for_daily_cap or day in worker.daily_quantity_exceptions):
                worker_key = (worker.id, day)
                worker_group = (worker.id, day, task.group_key)
                if worker_group not in loads.worker_groups:
                    loads.worker_groups.add(worker_group)
                    loads.worker_raw_qty[worker_key] += order.quantity_scaled
                    loads.worker_pg_qty[(worker.id, day, task.process_group_id)] += order.quantity_scaled
                    loads.worker_last_task[worker_key] = task.id
                # 作業者の実効上限には、計上対象の作業で使う設備の最小上限を反映する。
                if resource:
                    limit = resource.daily_limit(day)
                    previous = loads.worker_min_resource.get(worker_key)
                    if limit is not None and (previous is None or limit < previous[0]):
                        loads.worker_min_resource[worker_key] = (limit, resource.name)

            if resource and (task.counts_for_resource_cap or day in resource.daily_quantity_exceptions):
                resource_key = (resource.id, day)
                resource_group = (resource.id, day, task.group_key)
                if resource_group not in loads.resource_groups:
                    loads.resource_groups.add(resource_group)
                    loads.resource_qty[resource_key] += order.quantity_scaled
                    loads.resource_tasks[resource_key].append(task.id)

    # 工程区分別の合計から有効な除外台数を差し引き、超過分のみ作業者の実効負荷へ合算する。
    for (wid, day, pg_id), pg_qty in loads.worker_pg_qty.items():
        worker = problem.workers.get(wid)
        excl = worker.daily_exclude_qty(day, pg_id) if worker is not None else 0
        deducted = min(pg_qty, excl)
        loads.worker_qty[(wid, day)] += pg_qty - deducted
        if deducted > 0:
            loads.worker_excluded_qty[(wid, day)] += deducted

    return loads


# 日次割付と計算条件を照合し、必須違反（HARD）と納期遅れ（SOFT）を返す。
def check_day_schedule(problem: DayProblem, assignments: list[SAssignment]) -> list[Violation]:
    out: list[Violation] = []
    by_task = {a.task_id: a for a in assignments}
    tasks = problem.tasks

    # 未割付タスク
    for task in tasks.values():
        if task.id not in by_task:
            out.append(Violation(
                "HARD", "UNSCHEDULED", f"{task.name}（タスク {task.id}）が未割付です", task_id=task.id
            ))

    # タスク単体の基本条件（作業者・スキル・稼働日・着手可能日・曜日制限）
    for a in assignments:
        task = tasks.get(a.task_id)
        if task is None or a.locked:
            continue
        if a.worker_id is None:
            out.append(Violation("HARD", "NO_WORKER", f"{task.name} に作業者が割り当てられていません", task_id=task.id))
            continue
        worker = problem.workers.get(a.worker_id)
        wname = worker.name if worker else f"作業者 {a.worker_id}"

        if a.worker_id not in task.eligible_worker_ids:
            out.append(Violation(
                "HARD", "NOT_ELIGIBLE", f"{task.name} は {wname} が担当できない工程です", task_id=task.id
            ))
        # 工程にリソース候補が登録されている場合は必須割付・候補内・同時作業台数上限を確認する。
        if task.requires_resource:
            if a.resource_id is None:
                out.append(Violation(
                    "HARD", "NO_RESOURCE", f"{task.name} にリソースが割り当てられていません", task_id=task.id
                ))
            elif a.resource_id not in task.eligible_resource_ids:
                res = problem.resources.get(a.resource_id)
                rname = res.name if res else f"リソース {a.resource_id}"
                out.append(Violation(
                    "HARD", "NOT_ELIGIBLE_RESOURCE", f"{task.name} は {rname} で実行できません", task_id=task.id
                ))
            else:
                res = problem.resources.get(a.resource_id)
                order = problem.orders.get(task.order_id)
                order_qty = order.quantity_scaled if order is not None and order.quantity_scaled > 0 else 0
                if res is not None and res.capacity_qty is not None and order_qty > res.capacity_qty:
                    out.append(Violation(
                        "HARD", "RESOURCE_CAPACITY_EXCEEDED",
                        f"{task.name} の数量（{fmt_qty(order_qty)}台）が {res.name} の最大同時作業数"
                        f"（{fmt_qty(res.capacity_qty)}台）を超過しています",
                        task_id=task.id,
                    ))
                if (
                    res is not None
                    and res.allowed_worker_ids is not None
                    and a.worker_id not in res.allowed_worker_ids
                ):
                    out.append(Violation(
                        "HARD", "RESOURCE_WORKER_MISMATCH",
                        f"{task.name} の担当作業者 {wname} は {res.name} の担当作業者に含まれていません",
                        task_id=task.id,
                    ))
        elif a.resource_id is not None:
            res = problem.resources.get(a.resource_id)
            rname = res.name if res else f"リソース {a.resource_id}"
            out.append(Violation(
                "HARD", "NOT_ELIGIBLE_RESOURCE",
                f"{task.name} はリソース指定対象外の工程です（{rname}）", task_id=task.id,
            ))
        if a.start < task.release_day_idx:
            out.append(Violation(
                "HARD", "BEFORE_RELEASE",
                f"{task.name} が着手可能日 {problem.fmt_day(task.release_day_idx)} より前に配置されています",
                task_id=task.id,
            ))

        # 占有する全稼働日が計画期間内かつ作業者の出勤可能日であることを確認する。
        out_of_range = a.start < 0 or a.end >= problem.num_days
        if out_of_range:
            out.append(Violation(
                "HARD", "OUTSIDE_CALENDAR",
                f"{task.name} が計画期間の稼働日外です（{problem.fmt_day(a.start)}）",
                task_id=task.id,
            ))
        else:
            if worker is not None:
                absent_days = [d for d in range(a.start, a.end + 1) if d not in worker.available_days]
                if absent_days:
                    out.append(Violation(
                        "HARD", "OUTSIDE_CALENDAR",
                        f"{task.name} の配置日（{problem.fmt_day(absent_days[0])}）は {wname} の不在日・非稼働日です",
                        task_id=task.id,
                    ))
            if task.allowed_weekdays is not None:
                allowed_set = set(task.allowed_weekdays)
                bad_days = [
                    d for d in range(a.start, a.end + 1)
                    if weekday_number(problem.working_days[d]) not in allowed_set
                ]
                if bad_days:
                    allowed_label = "".join(DAY_NAMES[day] for day in sorted(allowed_set))
                    out.append(Violation(
                        "HARD", "WEEKDAY",
                        f"工程の曜日制限: {task.name} は {allowed_label} のみ実行可能です（{problem.fmt_day(bad_days[0])}）",
                        task_id=task.id,
                    ))
            # 工程終了直後の連休日数（拠点休日＋担当作業者の休み）が上限を超える配置を違反として検出する。
            if task.max_holidays_after is not None:
                holidays = problem.worker_holidays_after(a.worker_id, a.end)
                if holidays is not None and holidays > task.max_holidays_after:
                    out.append(Violation(
                        "HARD", "MAX_HOLIDAYS_AFTER",
                        f"連休前制限: {task.name} は終了後の連休が{task.max_holidays_after}日以内の日のみ配置可能です"
                        f"（{problem.fmt_day(a.end)}の直後は{wname}の休みが{holidays}日間）",
                        task_id=task.id,
                    ))

    # 同一オーダー×同一工程区分の同一作業者チェック
    group_workers: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for a in assignments:
        task = tasks.get(a.task_id)
        if task is None or task.process_group_id is None or a.worker_id is None:
            continue
        group_workers[(task.order_id, task.process_group_id)].append((task.id, a.worker_id))
    for (order_id, _pg_id), entries in group_workers.items():
        distinct = {wid for _, wid in entries}
        if len(distinct) > 1:
            order = problem.orders.get(order_id)
            label = order.no if order else f"オーダー {order_id}"
            names = "・".join(
                problem.workers[wid].name if wid in problem.workers else str(wid)
                for wid in sorted(distinct)
            )
            # 2番目以降のタスクに紐付けて課題一覧から修正箇所を分かりやすくする。
            for tid, _ in entries[1:]:
                out.append(Violation(
                    "HARD", "SAME_WORKER_GROUP",
                    f"{label} の同一工程区分に複数作業者（{names}）が割り当てられています",
                    task_id=tid,
                ))

    # 手動変更・固定済みの割付も、同一オーダー×工程区分で設備が揃っているか確認する。
    group_resources: dict[tuple[int, int], list[SAssignment]] = defaultdict(list)
    for a in assignments:
        task = tasks.get(a.task_id)
        if task is not None and task.process_group_id is not None and task.requires_resource:
            group_resources[(task.order_id, task.process_group_id)].append(a)
    for (order_id, _pg_id), entries in group_resources.items():
        if len({a.resource_id for a in entries}) <= 1:
            continue
        order = problem.orders.get(order_id)
        label = order.no if order else f"オーダー {order_id}"
        for a in entries[1:]:
            out.append(Violation(
                "HARD", "SAME_RESOURCE_GROUP",
                f"{label} の同一工程区分に異なるリソースが割り当てられています", task_id=a.task_id,
            ))

    # 工程間の順序・稼働日間隔チェック（MinLagDays / MaxLagDays）
    for dep in problem.dependencies:
        p_asgn = by_task.get(dep.pred)
        s_asgn = by_task.get(dep.succ)
        if p_asgn is None or s_asgn is None:
            continue
        gap = s_asgn.start - p_asgn.end
        if gap < dep.min_lag_days:
            out.append(Violation(
                "HARD", "DEPENDENCY",
                f"{tasks[dep.succ].name} は {tasks[dep.pred].name} の後 {dep.min_lag_days}稼働日以上空ける必要があります",
                task_id=dep.succ,
            ))
        if dep.max_lag_days is not None and gap > dep.max_lag_days:
            out.append(Violation(
                "HARD", "MAX_LAG",
                f"{tasks[dep.succ].name} は {tasks[dep.pred].name} の後 {dep.max_lag_days}稼働日以内に開始する必要があります",
                task_id=dep.succ,
            ))

    # 日別設定と、使用設備による作業者上限の引き下げを反映して検証する。
    loads = collect_daily_loads(problem, assignments)
    for (wid, d), total_qty in sorted(loads.worker_qty.items()):
        worker = problem.workers.get(wid)
        if worker is None:
            continue
        worker_cap = worker.daily_limit(d)
        res_cap_info = loads.worker_min_resource.get((wid, d))
        res_cap = res_cap_info[0] if res_cap_info is not None else None
        effective_cap = minimum_daily_limit(worker_cap, res_cap)
        limited_by_res = res_cap is not None and (worker_cap is None or res_cap < worker_cap)
        if effective_cap is not None and total_qty > effective_cap:
            limit_label = (
                f"{res_cap_info[1]} 使用時の上限 {fmt_qty(effective_cap)}台"
                if limited_by_res and res_cap_info is not None
                else f"上限 {fmt_qty(effective_cap)}台"
            )
            excluded_qty = loads.worker_excluded_qty.get((wid, d), 0)
            excl_note = f"・別枠除外 {fmt_qty(excluded_qty)}台" if excluded_qty > 0 else ""
            out.append(Violation(
                "HARD", "DAILY_CAPACITY_EXCEEDED",
                f"{worker.name} の {problem.fmt_day(d)} 作業台数が上限を超過しています"
                f"（{fmt_qty(total_qty)}台 / {limit_label}{excl_note}）",
                task_id=loads.worker_last_task[(wid, d)],
            ))

    # 同じ設備を使用する全作業者の台数を合算して検証する。
    for (rid, d), total_qty in sorted(loads.resource_qty.items()):
        res = problem.resources.get(rid)
        cap = res.daily_limit(d) if res is not None else None
        if res is not None and cap is not None and total_qty > cap:
            out.append(Violation(
                "HARD", "RESOURCE_DAILY_QTY_EXCEEDED",
                f"{res.name} の {problem.fmt_day(d)} 稼働数量が上限を超過しています"
                f"（{fmt_qty(total_qty)} / 上限 {fmt_qty(cap)}）",
                task_id=loads.resource_tasks[(rid, d)][-1],
            ))

    # オーダー単位の出荷日超過（計算設定に応じて HARD または SOFT：最終工程終了日 > 出荷日 − 1稼働日）
    lateness_severity = "HARD" if problem.lateness_hard else "SOFT"
    order_finish: dict[int, int] = {}
    for a in assignments:
        task = tasks.get(a.task_id)
        if task is not None:
            order_finish[task.order_id] = max(order_finish.get(task.order_id, a.end), a.end)
    for order_id, end_day in order_finish.items():
        order = problem.orders.get(order_id)
        if order is None or order.shipping_day_idx is None:
            continue
        limit_day = order.shipping_day_idx - 1
        if end_day > limit_day:
            late_days = end_day - limit_day
            ship_str = order.shipping_date.strftime("%m/%d") if order.shipping_date else problem.fmt_day(order.shipping_day_idx)
            out.append(Violation(
                lateness_severity, "LATE_ORDER",
                f"{order.no} が完了期限を{late_days}稼働日超過（出荷日 {ship_str}）",
                penalty=float(late_days),
            ))

    # 検査成績書の対象工程の期限超過（SOFT）
    for task in tasks.values():
        a = by_task.get(task.id)
        if a is not None and task.deadline_day_idx is not None and a.end > task.deadline_day_idx:
            late_days = a.end - task.deadline_day_idx
            out.append(Violation(
                "SOFT", "LATE_TASK",
                f"{task.name} が期限を{late_days}稼働日超過",
                task_id=task.id,
                penalty=float(late_days),
            ))

    return out


# 日次バケット方式の主要KPI（割付件数・納期遅れ・遅れ日数・標準日ずれ・平均負荷率）を集計する。
def compute_day_kpis(problem: DayProblem, assignments: list[SAssignment]) -> dict[str, float]:
    by_task = {a.task_id: a for a in assignments}

    # オーダー別の最終完了稼働日と出荷日超過日数
    order_finish: dict[int, int] = {}
    for a in assignments:
        task = problem.tasks.get(a.task_id)
        if task is not None:
            order_finish[task.order_id] = max(order_finish.get(task.order_id, a.end), a.end)
    lateness_days: list[int] = []
    for order_id, end_day in order_finish.items():
        order = problem.orders.get(order_id)
        if order is not None and order.shipping_day_idx is not None:
            lateness_days.append(max(0, end_day - (order.shipping_day_idx - 1)))

    # 標準作業日からのずれ稼働日数の合計
    shift_days = 0
    for a in assignments:
        task = problem.tasks.get(a.task_id)
        if task is not None and task.standard_day_idx is not None:
            shift_days += abs(a.start - max(0, task.standard_day_idx))

    # 1日台数上限が設定されている作業者の、出勤日総能力に対する平均台数負荷率（%）
    total_cap = sum(
        w.daily_limit(d) or 0
        for w in problem.workers.values()
        for d in w.available_days
    )
    loads = collect_daily_loads(problem, assignments)
    used_cap = sum(
        qty for (wid, day), qty in loads.worker_qty.items()
        if problem.workers[wid].daily_limit(day) is not None
    )

    return {
        "割付済みタスク": float(len(by_task)),
        "未割付タスク": float(sum(1 for tid in problem.tasks if tid not in by_task)),
        "納期遅れ": float(sum(1 for x in lateness_days if x > 0)),
        "遅れ日数の合計": float(sum(lateness_days)),
        "標準日からのずれ日数": float(shift_days),
        "平均負荷率": round(100.0 * used_cap / total_cap, 1) if total_cap else 0.0,
    }
