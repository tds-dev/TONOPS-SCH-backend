"""分単位計算に必要なデータをすべて DB から読み込み `Problem` を作る。

対象:
  * 計画の拠点のリソース（未削除）と、そのカレンダー（なければ拠点の既定
    カレンダー）から求めた稼働枠
  * 拠点のオーダーのうち DONE / CANCELLED 以外、生産スケジューラ管理、計画期間終了前に
    着手可能なもの。その非集約・未完了タスク
  * 製品工程と数量から組み立てるリソース候補（グループ指定は所属リソースごとに展開）
  * 製品工程順と待ち時間から組み立てる対象タスク間の依存関係
  * ロック: この計画と元計画のロック済み割付、および確定期間内に始まる元計画のタスク
  * ヒント: それ以外のこの計画（または元計画）の割付。初期解として使う
  * 拠点の有効な段取り替えマトリクスとルール
"""
from fastapi import HTTPException
from sqlalchemy import false, or_, select, true
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.engine.calculation_log import CalculationInputs
from app.engine.minute.problem import (
    PChangeover,
    PDependency,
    PLock,
    POption,
    POrder,
    PResource,
    PTask,
    Problem,
)
from app.models.masters import CalculationSetting, Location, ProductSwitchTime, Resource
from app.models.transactions import Order, Plan, PlanAssignment, Task
from app.services.calendar_service import working_time
from app.services.product_switch_service import validate_switch_rule_scope
from app.services.task_conditions import build_task_conditions
from app.services.worktime import Interval


# 稼働時間の区間を、計画開始からの分数と計画期間内の範囲へ変換する。
def _windows(intervals: list[Interval], problem_start, horizon: int) -> list[tuple[int, int]]:
    out = []
    for s, e in intervals:
        a = int((s - problem_start).total_seconds() // 60)
        b = int((e - problem_start).total_seconds() // 60)
        a, b = max(0, a), min(horizon, b)
        if b > a:
            out.append((a, b))
    return out


# 計画の拠点に属するタスク・設備・カレンダー・ルールを分単位計算条件へまとめる。
def build_problem(
    db: Session, plan: Plan, scope: str = "FULL", *, calculation_inputs: CalculationInputs | None = None
) -> Problem:
    # 対象の拠点情報。現地時刻や既定設定の参照に使う。
    location = db.get(Location, plan.LocationID)
    setting = db.get(CalculationSetting, plan.CalculationSettingID)
    tz = get_settings().app_timezone
    start, end = plan.StartAt, plan.EndAt
    horizon = int((end - start).total_seconds() // 60)
    to_min = lambda dt: int((dt - start).total_seconds() // 60)  # noqa: E731

    weights = dict(setting.ObjectiveWeightsJSON or {}) if setting else {}
    if scope == "REPAIR":
        weights.setdefault("stability", 20)

    # ---- リソースとカレンダー
    resources: dict[int, PResource] = {}
    rows = db.scalars(
        select(Resource).where(Resource.LocationID == location.LocationID, Resource.DeleteFlag == false())
    ).all()
    # 拠点共通の週間勤務・停止予定を一度だけ展開し、設備間で共有する。
    calendar_windows: list[tuple[int, int]] | None = None
    for r in rows:
        if calendar_windows is None:
            intervals = working_time(db, location.LocationID, start, end, tz, calculation_inputs=calculation_inputs)
            calendar_windows = _windows(intervals, start, horizon)
        resources[r.ResourceID] = PResource(
            id=r.ResourceID, name=r.ResourceName,
            capacity=max(1, int(r.Capacity or 1)), windows=calendar_windows, group_id=r.ResourceGroupID,
        )
    members: dict[int, list[int]] = {}
    for r in rows:
        if r.ResourceGroupID:
            members.setdefault(r.ResourceGroupID, []).append(r.ResourceID)

    # ---- オーダーとタスク。所属拠点・状態・開始可能日時で計算対象を選ぶ。
    order_filter = (
        Order.LocationID == location.LocationID,
        Order.DeleteFlag == false(),
        Order.Status.notin_(["DONE", "CANCELLED"]),
        or_(Order.ReleaseAt.is_(None), Order.ReleaseAt < end),
    )
    orders_rows = db.scalars(select(Order).where(*order_filter)).all()
    orders = {
        j.OrderID: POrder(id=j.OrderID, no=j.WBSNumber, due=to_min(j.DeadLine) if j.DeadLine else None,
                          priority=j.Priority, product_id=j.ProductID)
        for j in orders_rows
    }
    order_release = {j.OrderID: max(0, to_min(j.ReleaseAt)) if j.ReleaseAt else 0 for j in orders_rows}
    # IN 句は値のリストではなくサブクエリにする（SQL Server のパラメータ上限 2,100 を超えないように）
    task_filter = (
        Task.OrderID.in_(select(Order.OrderID).where(*order_filter)),
        Task.Status.notin_(["DONE", "CANCELLED"]),
    )
    task_rows = db.scalars(select(Task).where(*task_filter)).all()
    if calculation_inputs is not None:
        calculation_inputs.record_rows((plan, location, setting))
        calculation_inputs.record_rows(rows)
        calculation_inputs.record_rows(orders_rows)
        calculation_inputs.record_rows(task_rows)
    # 画面表示・自動計算・手動編集の検証で、同じ最新マスタの条件を利用する。
    conditions = build_task_conditions(
        db, task_rows, use_process_group_resources=False, calculation_inputs=calculation_inputs
    )
    if conditions.errors:
        # 工程の抜けた不完全な作業一覧から、実行可能に見える計画を作らない。
        raise HTTPException(422, " ".join(conditions.errors))

    # ---- 前回の位置: この計画を優先し、なければ元計画
    # 指定した計画の割付を、タスクの識別番号で引ける形にする。
    def assignments_of(plan_id: int | None) -> dict[int, PlanAssignment]:
        if plan_id is None:
            return {}
        return {a.TaskID: a for a in db.scalars(select(PlanAssignment).where(PlanAssignment.PlanID == plan_id))}

    own = assignments_of(plan.PlanID)
    base = assignments_of(plan.BasePlanID)
    if calculation_inputs is not None:
        calculation_inputs.record_rows((own.get(task.TaskID) or base.get(task.TaskID) for task in task_rows))
        calculation_inputs.details["task_timings_and_options"] = conditions
    frozen_end = (setting.FrozenWindowHours if setting else 0) * 60

    tasks: dict[int, PTask] = {}
    for t in task_rows:
        options: list[POption] = []
        for o in conditions.options[t.TaskID]:
            targets = [o.resource_id] if o.resource_id else members.get(o.resource_group_id, [])
            options.extend(POption(rid, o.duration_min) for rid in targets if rid in resources)
        release = order_release.get(t.OrderID, 0)
        if t.EarliestStartAt:
            release = max(release, to_min(t.EarliestStartAt))
        release = max(release, frozen_end)  # 確定期間内には新しいタスクを開始しない
        task = PTask(
            id=t.TaskID, order_id=t.OrderID, name=f"{orders[t.OrderID].no} {t.TaskName}",
            options=options, release=release,
            product_process_id=t.ProductProcessID,
            allowed_weekdays=(conditions.weekday_restrictions[t.TaskID].allowed_at(start)
                              if t.TaskID in conditions.weekday_restrictions else None),
            deadline=to_min(t.DeadlineAt) if t.DeadlineAt else None,
        )
        prev = own.get(t.TaskID) or base.get(t.TaskID)
        if prev is not None and prev.ResourceID is not None:
            pos = PLock(prev.ResourceID, to_min(prev.StartAt), to_min(prev.EndAt))
            frozen = prev is base.get(t.TaskID) and pos.start < frozen_end
            if (prev.IsLocked or frozen) and pos.end > 0 and pos.end > pos.start:
                task.lock = pos
            elif 0 <= pos.start < horizon:
                task.hint = pos
        tasks[t.TaskID] = task

    # 計算対象の隣接工程を「前工程の終了後に次工程を開始する」関係で結ぶ。
    deps = [
        PDependency(d.predecessor_task_id, d.successor_task_id, d.dependency_type, d.lag_min, d.max_lag_min)
        for d in conditions.dependencies
    ]

    # ---- 前後する製品工程による段取り替え
    changeovers = []
    for switch_time in db.scalars(
        select(ProductSwitchTime).where(ProductSwitchTime.LocationID == location.LocationID, ProductSwitchTime.IsActive == true())
    ):
        if calculation_inputs is not None:
            calculation_inputs.record_rows((switch_time,))
            calculation_inputs.record_rows(switch_time.rules)
        # 旧データやDB直接登録の全工程禁止も、計算開始前に修正箇所を案内する。
        for rule in switch_time.rules:
            validate_switch_rule_scope(rule.FromProductProcessID, rule.ToProductProcessID, rule.IsForbidden)
        # 単体指定を優先して対象集合へ展開し、自動計算・手動検証で同じ対象を使う。
        if switch_time.ResourceID is not None:
            rids = {switch_time.ResourceID} & set(resources)
        else:
            rids = set(members.get(switch_time.ResourceGroupID, [])) if switch_time.ResourceGroupID else set(resources)
        changeovers.append(PChangeover(
            id=switch_time.ProductSwitchTimeID, resource_ids=rids,
            default=int(switch_time.DefaultMinutes or 0),
            entries={(rule.FromProductProcessID, rule.ToProductProcessID): (int(rule.SetupMinutes or 0), bool(rule.IsForbidden))
                     for rule in switch_time.rules},
        ))
    return Problem(
        horizon_start=start, horizon=horizon, tz=tz, resources=resources, tasks=tasks, orders=orders,
        dependencies=deps, changeovers=changeovers, weights=weights,
    )
