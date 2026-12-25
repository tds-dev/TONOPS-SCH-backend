"""DBから日次バケット計算・検証・手動編集用の DayProblem を構築する。"""
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import chunks
from app.engine.calculation_log import CalculationInputs
from app.engine.day.problem import (
    DayDependency,
    DayLock,
    DayOrder,
    DayProblem,
    DayResource,
    DayTask,
    DayWorker,
    DayWorkerProcessGroupCapExclusion,
    scale_qty,
)
from app.models.masters import (
    CalculationSetting,
    Location,
    ProcessGroup,
    Product,
    ProductProcess,
    ProductProcessResource,
    Resource,
    ResourceDailyQuantityException,
    ResourceGroup,
    ResourceWorker,
    Worker,
    WorkerCalendar,
    WorkerCalendarException,
    WorkerDailyQuantityException,
    WorkerExcludeProcessGroupDailyCap,
    WorkerProcessGroupSkillMap,
    WorkerSkillMap,
)
from app.models.transactions import (
    Order,
    Plan,
    PlanAssignment,
    RUN_TYPE_FULL,
    RUN_TYPE_PARTIAL,
    Task,
)
from app.services.calendar_service import calendar_specs
from app.services.process_group_resource_service import load_process_group_resources
from app.services.product_validation import validate_weekday_settings
from app.services.task_conditions import TaskWeekdayRestriction, generated_process_ids
from app.services.worktime import (
    ExceptionSpec,
    Interval,
    WorkSpec,
    expand_worker_working_time,
    expand_working_time,
)

# 出荷前後の作業日計算・期間外ロックの変換に使う計画前後の稼働日展開バッファ（暦日）。
CALENDAR_BUFFER_DAYS = 90


# 展開済み稼働区間（複数日またぎを含む）から、1分でも稼働時間が残る日付の集合を返す。
def _intervals_to_dates(intervals: list[Interval]) -> set[date]:
    dates: set[date] = set()
    for s, e in intervals:
        if e <= s:
            continue
        cur = s.date()
        last = (e - timedelta(microseconds=1)).date()
        while cur <= last:
            dates.add(cur)
            cur += timedelta(days=1)
    return dates


# 期間内の全暦日集合を返す（勤務未登録時のフォールバック用）。
def _all_dates(first_day: date, last_day: date) -> set[date]:
    out: set[date] = set()
    cur = first_day
    while cur <= last_day:
        out.add(cur)
        cur += timedelta(days=1)
    return out


# 週次勤務と例外（休日・稼働）を展開し、1分でも稼働時間が残る日付の集合を返す。
def _active_dates(
    work_rows: list[WorkSpec],
    exceptions: list[ExceptionSpec],
    first_day: date,
    last_day: date,
    tz: str,
) -> set[date]:
    if last_day < first_day:
        return set()
    # 勤務未登録の拠点は全暦日を稼働日として扱う。
    if not work_rows:
        return _all_dates(first_day, last_day)
    start_dt = datetime.combine(first_day, time(0, 0))
    end_dt = datetime.combine(last_day + timedelta(days=1), time(0, 0))
    intervals = expand_working_time(work_rows, exceptions, start_dt, end_dt, tz)
    return _intervals_to_dates(intervals)


# 案A（拠点連動型）で作業者の出勤可能日集合を返す。
# 拠点の例外稼働日は原則出勤可能とし、作業者個人の例外休日で除外できるようにする。
def _worker_active_dates(
    worker_work_rows: list[WorkSpec],
    location_exceptions: list[ExceptionSpec],
    worker_exceptions: list[ExceptionSpec],
    first_day: date,
    last_day: date,
    tz: str,
) -> set[date]:
    if last_day < first_day:
        return set()
    if not worker_work_rows:
        return _all_dates(first_day, last_day)
    start_dt = datetime.combine(first_day, time(0, 0))
    end_dt = datetime.combine(last_day + timedelta(days=1), time(0, 0))
    intervals = expand_worker_working_time(
        worker_work_rows, location_exceptions, worker_exceptions, start_dt, end_dt, tz
    )
    return _intervals_to_dates(intervals)


# 指定日以前で最も近い稼働日の拡張インデックスを返す（非稼働日の出荷日対応）。
def _floor_working_idx(target: date, ext_dates: list[date], date_to_ext: dict[date, int]) -> int | None:
    if target in date_to_ext:
        return date_to_ext[target]
    best: int | None = None
    for d in ext_dates:
        if d <= target:
            best = date_to_ext[d]
        else:
            break
    return best


# 指定日以降で最も近い稼働日の拡張インデックスを返す（着手可能日対応）。
def _ceil_working_idx(target: date, ext_dates: list[date], date_to_ext: dict[date, int]) -> int:
    if target in date_to_ext:
        return date_to_ext[target]
    for d in ext_dates:
        if d >= target:
            return date_to_ext[d]
    return date_to_ext[ext_dates[-1]] + 1 if ext_dates else 0


# 計画の拠点に属する稼働日・作業者・オーダー・タスクを DayProblem へまとめる。
# 計画内の稼働日だけへ期間設定を展開する。開始日・終了日ともに含める。
def _apply_daily_quantity_exceptions(
    db: Session,
    model: type,
    target_id,
    quantity,
    targets: dict[int, DayWorker] | dict[int, DayResource],
    working_days: list[date],
    calculation_inputs: CalculationInputs | None,
) -> None:
    if not working_days:
        return
    for batch in chunks(list(targets)):
        rows = db.scalars(select(model).where(
            target_id.in_(batch), model.StartDate <= working_days[-1], model.EndDate >= working_days[0],
        )).all()
        if calculation_inputs is not None:
            calculation_inputs.record_rows(rows)
        for row in rows:
            first = bisect_left(working_days, row.StartDate)
            last = bisect_right(working_days, row.EndDate)
            limit = scale_qty(getattr(row, quantity.key))
            targets[getattr(row, target_id.key)].daily_quantity_exceptions.update(
                (day, limit) for day in range(first, last)
            )


def build_day_problem(
    db: Session, plan: Plan, run_type: str = RUN_TYPE_FULL, *, calculation_inputs: CalculationInputs | None = None
) -> DayProblem:
    location = db.get(Location, plan.LocationID)
    setting = db.get(CalculationSetting, plan.CalculationSettingID)
    tz = get_settings().app_timezone
    start, end = plan.StartAt, plan.EndAt
    if calculation_inputs is not None:
        calculation_inputs.record_rows((plan, location, setting))

    weights = setting.weights_dict() if setting else {}
    # 部分計算かつ計算設定の安定性重みが未指定の場合は、既定値20を適用する。
    if run_type == RUN_TYPE_PARTIAL:
        weights.setdefault("stability", 20)

    # ---- 計画期間と前後バッファの稼働日軸を構築する
    plan_first = start.date()
    plan_last = (end - timedelta(seconds=1)).date() if end > start else plan_first
    buf_first = plan_first - timedelta(days=CALENDAR_BUFFER_DAYS)
    buf_last = plan_last + timedelta(days=CALENDAR_BUFFER_DAYS)

    loc_work, loc_excs = calendar_specs(db, location.LocationID, calculation_inputs=calculation_inputs)
    loc_active = _active_dates(loc_work, loc_excs, buf_first, buf_last, tz)
    ext_dates = sorted(loc_active)
    working_days = [d for d in ext_dates if plan_first <= d <= plan_last]

    # 計画期間内の先頭稼働日をインデックス0とし、前後の稼働日も連続整数で番号付けする。
    if working_days:
        origin_pos = ext_dates.index(working_days[0])
    else:
        origin_pos = next((i for i, d in enumerate(ext_dates) if d >= plan_first), len(ext_dates))
    date_to_ext: dict[date, int] = {}
    ext_to_date: dict[int, date] = {}
    for pos, d in enumerate(ext_dates):
        idx = pos - origin_pos
        date_to_ext[d] = idx
        ext_to_date[idx] = d

    # ---- 作業者と出勤可能日（半休は通常勤務が1分でも残れば出勤可能、全休のみ不在）
    worker_rows = db.scalars(
        select(Worker)
        .where(Worker.LocationID == location.LocationID, Worker.DeleteFlag == false())
        .order_by(Worker.WorkerID)
    ).all()
    worker_ids = [w.WorkerID for w in worker_rows]
    if calculation_inputs is not None:
        calculation_inputs.record_rows(worker_rows)

    worker_cals: dict[int, list[WorkSpec]] = {wid: [] for wid in worker_ids}
    worker_excs: dict[int, list[ExceptionSpec]] = {wid: [] for wid in worker_ids}
    if worker_ids:
        for batch in chunks(worker_ids):
            for wc in db.scalars(
                select(WorkerCalendar).where(
                    WorkerCalendar.WorkerID.in_(batch), WorkerCalendar.DeleteFlag == false()
                )
            ):
                worker_cals[wc.WorkerID].append(WorkSpec(wc.DayOfWeek, wc.StartTime, wc.EndTime))
                if calculation_inputs is not None:
                    calculation_inputs.record_rows((wc,))
            for we in db.scalars(
                select(WorkerCalendarException).where(WorkerCalendarException.WorkerID.in_(batch))
            ):
                worker_excs[we.WorkerID].append(ExceptionSpec(we.StartAt, we.EndAt, bool(we.IsWorking)))
                if calculation_inputs is not None:
                    calculation_inputs.record_rows((we,))

    workers: dict[int, DayWorker] = {}
    for w in worker_rows:
        # 作業者の通常勤務が未登録の場合は拠点カレンダーを既定として使用する。
        w_work = worker_cals[w.WorkerID] if worker_cals[w.WorkerID] else loc_work
        # 案A（拠点連動型）：拠点の例外稼働日は原則出勤可能とし、拠点・本人の例外休日を差し引く。
        # 計画最終日の連休前判定にも対応するため、後続バッファ末尾まで出勤可能日を展開する。
        w_active = _worker_active_dates(w_work, loc_excs, worker_excs[w.WorkerID], plan_first, buf_last, tz)
        # 拠点の稼働日と作業者本人の出勤可能日の両方を満たす日だけを採用する。
        w_working_dates = sorted(w_active & loc_active)
        avail = {date_to_ext[d] for d in w_working_dates if d in date_to_ext and 0 <= date_to_ext[d] < len(working_days)}
        max_qty = scale_qty(w.DailyCapacityQuantity) if w.DailyCapacityQuantity is not None else None
        workers[w.WorkerID] = DayWorker(
            id=w.WorkerID,
            name=w.WorkerName,
            max_daily_qty=max_qty,
            available_days=avail,
            available_dates=w_working_dates,
        )

    # ---- 設備・治具リソースとグループ（工程にリソース候補がある場合のみ日単位割付に使用）
    res_group_rows = db.scalars(
        select(ResourceGroup)
        .where(ResourceGroup.LocationID == location.LocationID, ResourceGroup.DeleteFlag == false())
        .order_by(ResourceGroup.SortOrder, ResourceGroup.ResourceGroupID)
    ).all()
    res_group_map = {g.ResourceGroupID: g for g in res_group_rows}
    res_rows = db.scalars(
        select(Resource)
        .where(Resource.LocationID == location.LocationID, Resource.DeleteFlag == false())
        .order_by(Resource.SortOrder, Resource.ResourceID)
    ).all()
    if calculation_inputs is not None:
        calculation_inputs.record_rows(res_group_rows)
        calculation_inputs.record_rows(res_rows)
    resources: dict[int, DayResource] = {}
    group_members: dict[int, list[int]] = {}
    for r in res_rows:
        grp = res_group_map.get(r.ResourceGroupID) if r.ResourceGroupID is not None else None
        resources[r.ResourceID] = DayResource(
            id=r.ResourceID,
            name=r.ResourceName,
            group_id=r.ResourceGroupID,
            group_name=grp.GroupName if grp else None,
            daily_capacity_qty=scale_qty(r.DailyCapacityQuantity) if r.DailyCapacityQuantity is not None else None,
            # 最大同時作業数は一度に対応できる台数上限としてオーダー数量と同じスケールで保持する。
            capacity_qty=scale_qty(r.MaxConcurrency) if r.MaxConcurrency is not None else None,
        )
        if r.ResourceGroupID is not None:
            group_members.setdefault(r.ResourceGroupID, []).append(r.ResourceID)

    # M_ResourceWorkersに1件以上登録されたリソースだけ、紐づけ作業者に制限する（未登録はNone=制限なし）。
    if resources:
        for batch in chunks(resources.keys()):
            rw_rows = db.scalars(
                select(ResourceWorker)
                .where(ResourceWorker.ResourceID.in_(batch))
                .order_by(ResourceWorker.ResourceID, ResourceWorker.WorkerID)
            ).all()
            if calculation_inputs is not None:
                calculation_inputs.record_rows(rw_rows)
            for rw in rw_rows:
                res = resources[rw.ResourceID]
                if res.allowed_worker_ids is None:
                    res.allowed_worker_ids = set()
                if rw.WorkerID in workers:
                    res.allowed_worker_ids.add(rw.WorkerID)

    _apply_daily_quantity_exceptions(
        db, WorkerDailyQuantityException, WorkerDailyQuantityException.WorkerID,
        WorkerDailyQuantityException.DailyCapacityQuantity, workers, working_days, calculation_inputs,
    )
    _apply_daily_quantity_exceptions(
        db, ResourceDailyQuantityException, ResourceDailyQuantityException.ResourceID,
        ResourceDailyQuantityException.DailyCapacityQuantity, resources, working_days, calculation_inputs,
    )
    # 作業者×工程区分ごとの作業負荷除外（別枠）設定を読み込む。
    if worker_ids:
        for batch in chunks(worker_ids):
            cap_rows = db.scalars(
                select(WorkerExcludeProcessGroupDailyCap)
                .join(
                    ProcessGroup,
                    ProcessGroup.ProcessGroupID == WorkerExcludeProcessGroupDailyCap.ProcessGroupID,
                )
                .where(
                    WorkerExcludeProcessGroupDailyCap.WorkerID.in_(batch),
                    ProcessGroup.LocationID == location.LocationID,
                    ProcessGroup.DeleteFlag == false(),
                )
                .order_by(
                    WorkerExcludeProcessGroupDailyCap.WorkerID,
                    WorkerExcludeProcessGroupDailyCap.ProcessGroupID,
                )
            ).all()
            if calculation_inputs is not None:
                calculation_inputs.record_rows(cap_rows)
            for cap in cap_rows:
                excl_qty = scale_qty(cap.ExcludeQuantity)
                if excl_qty > 0 and cap.WorkerID in workers:
                    workers[cap.WorkerID].process_group_cap_exclusions[cap.ProcessGroupID] = (
                        DayWorkerProcessGroupCapExclusion(
                            process_group_id=cap.ProcessGroupID,
                            exclude_qty=excl_qty,
                            apply_on_exception_days=bool(cap.ApplyOnExceptionDays),
                        )
                    )

    # ---- オーダーと製品・工程・タスクの読み込み
    order_filter = (
        Order.LocationID == location.LocationID,
        Order.DeleteFlag == false(),
        Order.Status.notin_(["DONE", "CANCELLED"]),
        or_(Order.ReleaseAt.is_(None), Order.ReleaseAt < end),
    )
    reference_start, reference_end = plan.OrderReferenceStartDate, plan.OrderReferenceEndDate
    if calculation_inputs is not None:
        calculation_inputs.details["order_reference_dates"] = {
            "start_date": reference_start,
            "end_date": reference_end,
            "applied": reference_start is not None and reference_end is not None,
        }
    if reference_start is not None and reference_end is not None:
        # 両端を指定したとき、出荷日が指定範囲にあるオーダーだけを対象にする。
        order_filter += (Order.ShippingDate >= datetime.combine(reference_start, time.min),)
        # 翌日の開始より前として、終了日内のすべての時刻を含める。
        if reference_end < date.max:
            order_filter += (Order.ShippingDate < datetime.combine(reference_end + timedelta(days=1), time.min),)
    order_rows = db.scalars(select(Order).where(*order_filter)).all()
    product_ids = {o.ProductID for o in order_rows if o.ProductID is not None}
    products: dict[int, Product] = {}
    processes: dict[int, ProductProcess] = {}
    by_product: dict[int, list[ProductProcess]] = {}
    for batch in chunks(product_ids):
        for p in db.scalars(select(Product).where(Product.ProductID.in_(batch))):
            products[p.ProductID] = p
        for pp in db.scalars(
            select(ProductProcess)
            .where(ProductProcess.ProductID.in_(batch))
            .order_by(ProductProcess.SequenceNumber, ProductProcess.ProductProcessID)
        ):
            processes[pp.ProductProcessID] = pp
            by_product.setdefault(pp.ProductID, []).append(pp)

    orders: dict[int, DayOrder] = {}
    order_release_idx: dict[int, int] = {}
    for o in order_rows:
        prod = products.get(o.ProductID) if o.ProductID is not None else None
        # 必須の出荷日を出荷基準日として使う。
        ship_date = o.ShippingDate.date() if o.ShippingDate is not None else None
        ship_idx = _floor_working_idx(ship_date, ext_dates, date_to_ext) if ship_date else None
        # 検査成績書納期（任意）を拡張稼働日インデックスへ変換する（非稼働日は直前稼働日へ丸め）。
        rep_date = o.InspectionReportDeadLine.date() if o.InspectionReportDeadLine else None
        rep_idx = _floor_working_idx(rep_date, ext_dates, date_to_ext) if rep_date else None
        orders[o.OrderID] = DayOrder(
            id=o.OrderID,
            no=o.WBSNumber,
            name=o.OrderName,
            quantity_scaled=scale_qty(o.Quantity),
            exclude_from_daily_cap=bool(prod.ExcludeFromDailyCap) if prod else False,
            shipping_day_idx=ship_idx,
            shipping_date=ship_date,
            inspection_report_due_idx=rep_idx,
            inspection_report_due_date=rep_date,
            priority=o.Priority,
            product_id=o.ProductID,
            preferred_worker_ids=set(o.worker_ids),
        )
        if o.ReleaseAt is not None:
            order_release_idx[o.OrderID] = max(0, _ceil_working_idx(o.ReleaseAt.date(), ext_dates, date_to_ext))
        else:
            order_release_idx[o.OrderID] = 0
        if calculation_inputs is not None:
            calculation_inputs.record_rows(o.worker_links)

    # 完了・取消はオーダー単位で判定し、対象オーダーの全工程を計算へ渡す。
    task_filter = Task.OrderID.in_(select(Order.OrderID).where(*order_filter))
    task_rows = db.scalars(select(Task).where(task_filter).order_by(Task.OrderID, Task.Sequence, Task.TaskID)).all()
    if calculation_inputs is not None:
        calculation_inputs.record_rows(order_rows)
        calculation_inputs.record_rows(products.values())
        calculation_inputs.record_rows(processes.values())
        calculation_inputs.record_rows(task_rows)

    # 手動タスクだけのオーダーには、まだ工程を展開していない製品があってもよい。
    generated = generated_process_ids(task_rows)
    if calculation_inputs is not None:
        calculation_inputs.details["generated_product_process_ids_by_order"] = generated
    missing_errors: list[str] = []
    for oid in sorted(generated):
        dorder = orders.get(oid)
        if dorder is None:
            continue
        missing = [
            pp.ProcessName for pp in by_product.get(dorder.product_id, [])
            if pp.ProductProcessID not in generated.get(oid, set())
        ]
        if missing:
            missing_errors.append(
                f"{dorder.display_label()}: 未生成の工程があります（{'、'.join(missing)}）。製品マスタの工程とオーダーのタスクを確認してください。"
            )
    if missing_errors:
        raise HTTPException(422, " ".join(missing_errors))

    # ---- スキルマップ（工程区分ありは製品×工程区分単位、区分未指定は従来の工程単位を参照）
    skill_workers: dict[int, list[int]] = {}
    priority_workers: dict[int, set[int]] = {}
    if processes and worker_ids:
        group_skill_workers: dict[tuple[int, int], list[int]] = {}
        group_priority_workers: dict[tuple[int, int], set[int]] = {}
        skill_product_ids = {pp.ProductID for pp in processes.values() if pp.ProcessGroupID is not None}
        for batch in chunks(skill_product_ids):
            for gsm in db.scalars(
                select(WorkerProcessGroupSkillMap).where(
                    WorkerProcessGroupSkillMap.ProductID.in_(batch),
                    WorkerProcessGroupSkillMap.CanExecute == True,  # noqa: E712
                )
            ):
                if gsm.WorkerID in workers:
                    if calculation_inputs is not None:
                        calculation_inputs.record_rows((gsm,))
                    key = (gsm.ProductID, gsm.ProcessGroupID)
                    group_skill_workers.setdefault(key, []).append(gsm.WorkerID)
                    # 教育対象などで優先割当が有効な作業者を収集する。
                    if gsm.IsPriority:
                        group_priority_workers.setdefault(key, set()).add(gsm.WorkerID)
        for key in group_skill_workers:
            group_skill_workers[key].sort()

        for pp in processes.values():
            if pp.ProcessGroupID is not None:
                key = (pp.ProductID, pp.ProcessGroupID)
                skill_workers[pp.ProductProcessID] = list(group_skill_workers.get(key, []))
                priority_workers[pp.ProductProcessID] = set(group_priority_workers.get(key, set()))

        # 工程区分未指定の工程だけは従来の工程単位スキルマップから担当可能作業者を取得する。
        ungrouped_skill_ppids = [pp.ProductProcessID for pp in processes.values() if pp.ProcessGroupID is None]
        for batch in chunks(ungrouped_skill_ppids):
            for sm in db.scalars(
                select(WorkerSkillMap).where(
                    WorkerSkillMap.ProductProcessID.in_(batch),
                    WorkerSkillMap.CanExecute == True,  # noqa: E712
                )
            ):
                if sm.WorkerID in workers:
                    if calculation_inputs is not None:
                        calculation_inputs.record_rows((sm,))
                    skill_workers.setdefault(sm.ProductProcessID, []).append(sm.WorkerID)
        for ppid in ungrouped_skill_ppids:
            if ppid in skill_workers:
                skill_workers[ppid].sort()

    # ---- 設備候補は製品×工程区分で共有し、未登録の区分は設備不要とする。
    group_resources: dict[tuple[int, int], list[int]] = {}
    product_ids = {pp.ProductID for pp in processes.values()}
    for key, candidates in load_process_group_resources(db, product_ids).items():
        if calculation_inputs is not None:
            calculation_inputs.record_rows(candidates)
        dest = group_resources.setdefault(key, [])
        for candidate in candidates:
            targets = [candidate.ResourceID] if candidate.ResourceID is not None else group_members.get(candidate.ResourceGroupID, [])
            for rid in targets:
                if rid in resources and rid not in dest:
                    dest.append(rid)

    # 区分未指定の既存工程だけは、従来の工程単位の設定を維持する。
    process_requires_resource: set[int] = set()
    process_resources: dict[int, list[int]] = {}
    ungrouped = [pp.ProductProcessID for pp in processes.values() if pp.ProcessGroupID is None]
    if ungrouped:
        for batch in chunks(ungrouped):
            for ppr in db.scalars(
                select(ProductProcessResource)
                .where(ProductProcessResource.ProductProcessID.in_(batch))
                .order_by(ProductProcessResource.ProductProcessResourceID)
            ):
                if calculation_inputs is not None:
                    calculation_inputs.record_rows((ppr,))
                process_requires_resource.add(ppr.ProductProcessID)
                targets = (
                    [ppr.ResourceID]
                    if ppr.ResourceID is not None
                    else group_members.get(ppr.ResourceGroupID, [])
                )
                dest = process_resources.setdefault(ppr.ProductProcessID, [])
                for rid in targets:
                    if rid in resources and rid not in dest:
                        dest.append(rid)

    for pp in processes.values():
        key = (pp.ProductID, pp.ProcessGroupID)
        if key in group_resources:
            process_requires_resource.add(pp.ProductProcessID)
            process_resources[pp.ProductProcessID] = group_resources[key]

    # ---- 前回の割付（自計画優先、なければ元計画）
    def assignments_of(plan_id: int | None) -> dict[int, PlanAssignment]:
        if plan_id is None:
            return {}
        return {a.TaskID: a for a in db.scalars(select(PlanAssignment).where(PlanAssignment.PlanID == plan_id))}

    own = assignments_of(plan.PlanID)
    base = assignments_of(plan.BasePlanID)
    if calculation_inputs is not None:
        # 計算ログから固定・前回の担当者全員を追えるよう、割付と担当者をセットで記録する。
        previous = [own.get(task.TaskID) or base.get(task.TaskID) for task in task_rows]
        calculation_inputs.record_rows(previous)
        calculation_inputs.record_rows(link for row in previous if row is not None for link in row.worker_links)

    # ---- 各オーダー×各工程区分で最小SequenceNumber（区分代表）と、上限対象内の最小SequenceNumber（通常日の計上対象）を特定する
    first_seq_by_order_group: dict[tuple[int, int], int] = {}
    first_cap_seq_by_order_group: dict[tuple[int, int], int] = {}
    for t in task_rows:
        pp = processes.get(t.ProductProcessID) if t.ProductProcessID is not None else None
        if pp is not None and pp.ProcessGroupID is not None:
            key = (t.OrderID, pp.ProcessGroupID)
            if key not in first_seq_by_order_group or pp.SequenceNumber < first_seq_by_order_group[key]:
                first_seq_by_order_group[key] = pp.SequenceNumber
            if not bool(pp.ExcludeFromDailyCap):
                if key not in first_cap_seq_by_order_group or pp.SequenceNumber < first_cap_seq_by_order_group[key]:
                    first_cap_seq_by_order_group[key] = pp.SequenceNumber

    # ---- 各オーダーの検査成績書納期に基づく前倒し情報（対象工程seq・前倒し稼働日数・対象工程の完了期限）
    # 検査成績書納期 − 1稼働日 が出荷日基準の校正予定日より早い場合のみ、対象工程以前を前倒しする。
    order_report_plan: dict[int, tuple[int, int, int]] = {}  # order_id -> (target_seq, shift_days, report_target_idx)
    for oid, dorder in orders.items():
        if dorder.inspection_report_due_idx is None or dorder.product_id is None:
            continue
        target_procs = [
            pp for pp in by_product.get(dorder.product_id, [])
            if getattr(pp, "IsInspectionReportTargetFlag", False)
        ]
        if not target_procs:
            continue
        main_target = max(target_procs, key=lambda p: p.SequenceNumber)
        # 検査成績書納期の1稼働日前までに校正工程を完了させる。
        report_target_idx = dorder.inspection_report_due_idx - 1
        normal_cal_idx = (
            dorder.shipping_day_idx - main_target.StandardOffsetDaysBefore
            if dorder.shipping_day_idx is not None and main_target.StandardOffsetDaysBefore is not None
            else None
        )
        shift_days = max(0, normal_cal_idx - report_target_idx) if normal_cal_idx is not None else 0
        order_report_plan[oid] = (main_target.SequenceNumber, shift_days, report_target_idx)
    if calculation_inputs is not None:
        calculation_inputs.details["inspection_report_adjustments"] = {
            order_id: {"target_sequence": sequence, "shift_days": shift, "deadline_day_index": deadline}
            for order_id, (sequence, shift, deadline) in order_report_plan.items()
        }

    # ---- タスク構築
    tasks: dict[int, DayTask] = {}
    by_order_proc: dict[int, dict[int, Task]] = {}
    for t in task_rows:
        dorder = orders.get(t.OrderID)
        if dorder is None:
            continue
        pp = processes.get(t.ProductProcessID) if t.ProductProcessID is not None else None
        if pp is not None and pp.ProductID == dorder.product_id:
            by_order_proc.setdefault(t.OrderID, {})[pp.ProductProcessID] = t

        seq = pp.SequenceNumber if pp else t.Sequence
        pg_id = pp.ProcessGroupID if pp else None
        before = pp.StandardOffsetDaysBefore if pp else None
        after = pp.StandardOffsetDaysAfter if pp else None
        dur_days = max(1, int(pp.DurationDays or 1)) if pp else 1
        release_idx = order_release_idx.get(t.OrderID, 0)
        std_day_idx = None
        if dorder.shipping_day_idx is not None:
            if after is not None:
                # 目安より前倒しできるが、出荷翌稼働日とオーダー着手可能日の両方を守る。
                std_day_idx = dorder.shipping_day_idx + after
                release_idx = max(release_idx, dorder.shipping_day_idx + 1)
            elif before is not None:
                std_day_idx = dorder.shipping_day_idx - before

        # 検査成績書納期がある場合、対象工程（校正）以前は前倒しシフトし、それ以降の工程は出荷日基準を維持する。
        deadline_idx = None
        report_info = order_report_plan.get(t.OrderID)
        if report_info is not None and pp is not None:
            target_seq, shift_days, report_target_idx = report_info
            # 対象工程の完了期限は検査成績書納期の1稼働日前とする。
            if pp.IsInspectionReportTargetFlag:
                deadline_idx = report_target_idx
            # 出荷後の作業日目安は検査成績書の前倒しに連動させない。
            if after is None and seq <= target_seq:
                if std_day_idx is not None and shift_days > 0:
                    std_day_idx = std_day_idx - shift_days
                elif pp.IsInspectionReportTargetFlag and std_day_idx is None:
                    std_day_idx = report_target_idx

        # 通常日の計上対象を決める。日別設定による後続工程の計上は割付先と稼働日ごとに判定する。
        is_group_head = pg_id is None or first_seq_by_order_group.get((t.OrderID, pg_id)) == seq
        proc_exclude_cap = bool(pp.ExcludeFromDailyCap) if pp is not None else False
        # 工程区分内の先頭工程が日上限除外の場合、除外対象外の最初の工程を通常日の計上対象にする。
        is_cap_head = (not proc_exclude_cap) and (
            pg_id is None or first_cap_seq_by_order_group.get((t.OrderID, pg_id)) == seq
        )
        counts_cap = is_cap_head and (not dorder.exclude_from_daily_cap) and (dorder.quantity_scaled > 0)
        requires_res = pp.ProductProcessID in process_requires_resource if pp is not None else False
        # 設備の通常上限は設備が必要な除外対象外の先頭工程で消費する。
        counts_res_cap = counts_cap and requires_res

        # 工程のない手動タスクはスキルマップを参照できないため、同じ拠点の役割から配置先を選ぶ。
        if t.ProductProcessID is None:
            candidates = [
                w.WorkerID for w in worker_rows
                if t.RequiredWorkerRoleID is None or w.WorkerRoleID == t.RequiredWorkerRoleID
            ]
        else:
            candidates = list(skill_workers.get(t.ProductProcessID, []))
        if pp is not None and dorder.preferred_worker_ids and candidates:
            narrowed = [wid for wid in candidates if wid in dorder.preferred_worker_ids]
            if narrowed:
                candidates = narrowed

        # 曜日制限（既存TaskWeekdayRestrictionと同じ適用期間判定を共用する）
        allowed_weekdays: list[int] | None = None
        if pp is not None:
            validate_weekday_settings(pp, {})
            allowed_weekdays = TaskWeekdayRestriction(
                weekdays=list(pp.AllowedWeekdaysJSON),
                enabled=pp.WeekdayRestrictionEnabled,
                start_at=pp.WeekdayRestrictionStartAt,
                end_at=pp.WeekdayRestrictionEndAt,
            ).allowed_at(start)

        # 実行可能作業者のうち、この製品×工程区分で優先割当（教育）が有効な作業者を抽出する。
        prio_ids = (
            {wid for wid in candidates if wid in priority_workers.get(pp.ProductProcessID, set())}
            if pp is not None
            else set()
        )
        dtask = DayTask(
            id=t.TaskID,
            order_id=t.OrderID,
            name=f"{dorder.display_label()} {t.TaskName}",
            process_name=t.TaskName,
            product_process_id=t.ProductProcessID,
            sequence_number=seq,
            process_group_id=pg_id,
            is_group_head=is_group_head,
            exclude_from_daily_cap=proc_exclude_cap,
            counts_for_daily_cap=counts_cap,
            counts_for_resource_cap=counts_res_cap,
            standard_offset_days_before=before,
            standard_offset_days_after=after,
            standard_day_idx=std_day_idx,
            duration_days=dur_days,
            eligible_worker_ids=candidates,
            required_worker_count=t.RequiredWorkerCount,
            priority_worker_ids=prio_ids,
            requires_resource=requires_res,
            eligible_resource_ids=list(process_resources.get(pp.ProductProcessID, [])) if pp is not None else [],
            release_day_idx=release_idx,
            allowed_weekdays=allowed_weekdays,
            max_holidays_after=int(pp.MaxHolidaysAfter) if pp is not None and pp.MaxHolidaysAfter is not None else None,
            deadline_day_idx=deadline_idx,
        )

        # 前回割付（作業者が割り当てられているもの）からロック／ヒントを復元する。
        prev = own.get(t.TaskID) or base.get(t.TaskID)
        if prev is not None and prev.worker_ids:
            s_idx = date_to_ext.get(prev.StartAt.date())
            end_d = (prev.EndAt - timedelta(seconds=1)).date() if prev.EndAt.time() == time(0, 0) else prev.EndAt.date()
            e_idx = date_to_ext.get(end_d)
            if s_idx is not None and e_idx is not None and e_idx >= s_idx:
                pos = DayLock(prev.worker_ids, s_idx, e_idx, resource_id=prev.ResourceID)
                # 手動タスクはユーザーの配置を再計算で移動・消去しない。
                if prev.IsLocked or t.ProductProcessID is None:
                    dtask.lock = pos
                elif 0 <= s_idx < len(working_days):
                    dtask.hint = pos
        tasks[t.TaskID] = dtask

    # ---- 工程間の前後関係（MinLagDays / MaxLagDays）
    dependencies: list[DayDependency] = []
    for oid, mapped in sorted(by_order_proc.items()):
        ordered_procs = by_product.get(orders[oid].product_id, [])
        for prev_pp, next_pp in zip(ordered_procs, ordered_procs[1:]):
            pred_t = mapped.get(prev_pp.ProductProcessID)
            succ_t = mapped.get(next_pp.ProductProcessID)
            if pred_t is None or succ_t is None:
                continue
            dependencies.append(DayDependency(
                pred=pred_t.TaskID,
                succ=succ_t.TaskID,
                min_lag_days=max(0, int(prev_pp.MinLagDays or 0)),
                max_lag_days=int(prev_pp.MaxLagDays) if prev_pp.MaxLagDays is not None else None,
            ))

    return DayProblem(
        horizon_start=start,
        horizon_end=end,
        tz=tz,
        working_days=working_days,
        date_to_ext_idx=date_to_ext,
        ext_idx_to_date=ext_to_date,
        workers=workers,
        orders=orders,
        tasks=tasks,
        dependencies=dependencies,
        weights=weights,
        buffer_end_date=buf_last,
        resources=resources,
        lateness_hard=bool(setting and setting.DeadLineConstraintType == "HARD"),
        grouping_range_days=max(0, int(setting.GroupingRangeDays or 0)) if setting else 0,
    )
