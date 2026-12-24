"""作業者の通常稼働時間・例外休日・スキルマップ・作業負荷除外の保存と、日別稼働時間の取得処理。"""
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import exists, false, select
from sqlalchemy.orm import Session

from app.engine.solve import refresh_day_plan_evaluation
from app.models.masters import (
    CalculationSetting,
    Calendar,
    Location,
    ProcessGroup,
    Product,
    ProductProcess,
    Worker,
    WorkerCalendar,
    WorkerCalendarException,
    WorkerExcludeProcessGroupDailyCap,
    WorkerProcessGroupSkillMap,
    WorkerSkillMap,
)
from app.models.transactions import Plan, RUN_STATUS_RUNNING, SolverRun
from app.services.calendar_service import _validate_work_times, calendar_specs
from app.services.plan_validation import lock_plan_location
from app.services.product_validation import _value
from app.services.worker_service import _locked_worker, validate_max_daily_quantity
from app.services.worktime import (
    ExceptionSpec,
    Interval,
    WorkSpec,
    expand_worker_working_time,
    expand_working_time,
    intersect,
)


# 有効な所属拠点の作業者を取得し、本人の削除と設定保存が同時に進まないよう保護する。
def _worker(db: Session, worker_id: int | None) -> Worker:
    worker = db.get(Worker, worker_id) if worker_id is not None else None
    if worker is None or worker.DeleteFlag:
        raise HTTPException(422, "有効な作業者を指定してください。")
    worker = _locked_worker(db, worker)
    # 削除済み拠点の作業者へ新しい設定を保存しない。
    location = db.get(Location, worker.LocationID)
    if location is None or location.DeleteFlag:
        raise HTTPException(422, "有効な拠点の作業者を指定してください。")
    return worker


# 任意の文字入力の上限を確認し、空欄を未設定に揃える。
def _optional_text(original: Any, values: dict[str, Any], key: str, label: str, maximum: int) -> None:
    value = _value(original, values, key)
    if value is not None and len(value) > maximum:
        raise HTTPException(422, f"{label}は{maximum}文字以内で入力してください。")
    if key in values and value is not None:
        values[key] = value.strip() or None


# 作業者の曜日・同日内の時間帯を確認し、既存カレンダーと同じ単位で勤務を保存する。
def save_worker_calendar(db: Session, original: WorkerCalendar | None, values: dict[str, Any], user: str) -> WorkerCalendar:
    worker_id = _value(original, values, "WorkerID")
    _worker(db, worker_id)
    if original is not None:
        db.refresh(original)
        if original.DeleteFlag:
            raise HTTPException(404, "削除済みの通常稼働時間です。")
        if original.WorkerID != worker_id:
            raise HTTPException(422, "登録済みの通常稼働時間の作業者は変更できません。")
    if "DeleteFlag" in values and values["DeleteFlag"] is not False:
        raise HTTPException(422, "通常稼働時間を削除するときは削除操作を使ってください。")
    # 曜日番号は拠点カレンダーと同じ日曜0～土曜6とする。
    day = _value(original, values, "DayOfWeek")
    if not isinstance(day, int) or isinstance(day, bool) or not 0 <= day <= 6:
        raise HTTPException(422, "曜日は0（日曜）～6（土曜）で指定してください。")
    _validate_work_times(_value(original, values, "StartTime"), _value(original, values, "EndTime"),
                         original.WorkerCalendarsID if original is not None else None)
    _optional_text(original, values, "WorkName", "勤務名", 50)
    if original is None:
        row = WorkerCalendar(**values, CreatedBy=user)
        db.add(row)
        return row
    for key, value in values.items():
        setattr(original, key, value)
    original.UpdatedBy = user
    return original


# 通常稼働時間だけを論理削除し、本人へ直接紐づく例外休日には触れない。
def delete_worker_calendar(db: Session, original: WorkerCalendar, user: str) -> None:
    _worker(db, original.WorkerID)
    db.refresh(original)
    if original.DeleteFlag:
        raise HTTPException(404, "削除済みの通常稼働時間です。")
    original.DeleteFlag = True
    original.UpdatedBy = user


# 拠点の曜日・時間帯・勤務名で通常勤務を置換し、例外休日には触れない。
def copy_location_calendar(db: Session, worker_id: int, user: str) -> None:
    worker = _worker(db, worker_id)
    calendars = list(db.scalars(select(Calendar).where(
        Calendar.LocationID == worker.LocationID, Calendar.DeleteFlag == false(),
    ).order_by(Calendar.DayOfWeek, Calendar.StartTime, Calendar.CalendarID)))
    # 未登録の拠点をコピーして、作業者の通常勤務を空にしない。
    if not calendars:
        raise HTTPException(422, "拠点の稼働日が未登録です。カレンダーマスタで登録してください。")
    # 追加前の行だけを置換対象とし、新しくコピーした行は残す。
    existing = list(db.scalars(select(WorkerCalendar).where(
        WorkerCalendar.WorkerID == worker_id, WorkerCalendar.DeleteFlag == false(),
    )))
    # 既存の保存処理を共用し、日単位でも拠点に保存された時刻を保持する。
    for calendar in calendars:
        save_worker_calendar(db, None, {
            "WorkerID": worker_id,
            "DayOfWeek": calendar.DayOfWeek,
            "StartTime": calendar.StartTime,
            "EndTime": calendar.EndTime,
            "WorkName": calendar.WorkName,
        }, user)
    for row in existing:
        row.DeleteFlag = True
        row.UpdatedBy = user


# 例外（休日・特別出勤）の作業者を直接確認し、勤務未登録でも登録を受け付ける。
def validate_worker_exception(db: Session, original: WorkerCalendarException | None, values: dict[str, Any]) -> None:
    worker_id = _value(original, values, "WorkerID")
    _worker(db, worker_id)
    if original is not None and original.WorkerID != worker_id:
        raise HTTPException(422, "登録済み例外の作業者は変更できません。")
    # 時刻だけでなく日付を持つため、複数日にまたがる期間も同じ条件で受け付ける。
    start, end = _value(original, values, "StartAt"), _value(original, values, "EndAt")
    if not isinstance(start, datetime) or not isinstance(end, datetime) or end <= start:
        raise HTTPException(422, "終了日時は開始日時より後にしてください。")
    if "IsWorking" in values and not isinstance(values["IsWorking"], bool):
        raise HTTPException(422, "稼働日フラグ（isWorking）は真偽値で指定してください。")
    _optional_text(original, values, "Remark", "備考", 500)


# 作業者の通常稼働時間と例外（休日・特別出勤）に、所属拠点の稼働・例外（案A）を反映して展開する。
def worker_working_time(db: Session, worker_id: int, start: datetime, end: datetime, tz: str) -> list[Interval]:
    worker = db.get(Worker, worker_id)
    rows = list(db.scalars(select(WorkerCalendar).where(
        WorkerCalendar.WorkerID == worker_id, WorkerCalendar.DeleteFlag == false(),
    ).order_by(WorkerCalendar.DayOfWeek, WorkerCalendar.StartTime, WorkerCalendar.WorkerCalendarsID)))
    for row in rows:
        _validate_work_times(row.StartTime, row.EndTime, row.WorkerCalendarsID)
    # 通常勤務が未登録の作業者は、週表示上の稼働なしとする既存仕様を維持する。
    if not rows:
        return []
    exceptions = list(db.scalars(select(WorkerCalendarException).where(
        WorkerCalendarException.WorkerID == worker_id,
    )))
    w_work = [WorkSpec(row.DayOfWeek, row.StartTime, row.EndTime) for row in rows]
    w_excs = [ExceptionSpec(row.StartAt, row.EndAt, bool(row.IsWorking)) for row in exceptions]
    if worker is None:
        return expand_working_time(w_work, w_excs, start, end, tz)
    loc_work, loc_excs = calendar_specs(db, worker.LocationID)
    # 案A（拠点連動型）で作業者稼働を展開し、拠点が開いている時間帯との積集合を返す。
    w_intervals = expand_worker_working_time(w_work, loc_excs, w_excs, start, end, tz)
    if not loc_work:
        return w_intervals
    loc_intervals = expand_working_time(loc_work, loc_excs, start, end, tz)
    return intersect(w_intervals, loc_intervals)


# 工程単位・工程区分単位スキルマップ共通の担当可否・優先割当フラグを検証し、担当不可時は優先を自動解除する。
def _validate_skill_flags(original: Any, values: dict[str, Any]) -> None:
    can_execute = _value(original, values, "CanExecute", False)
    if not isinstance(can_execute, bool):
        raise HTTPException(422, "担当可否を指定してください。")
    is_priority = _value(original, values, "IsPriority", False)
    if not isinstance(is_priority, bool):
        raise HTTPException(422, "優先割当を指定してください。")
    # 担当不可の行では優先割当を有効にできない。担当可能を外した場合は優先割当も自動で解除する。
    if not can_execute and is_priority:
        if values.get("IsPriority") is True:
            raise HTTPException(422, "担当可能が有効な場合のみ優先割当を設定できます。")
        values["IsPriority"] = False


# 同じ拠点の製品工程だけへ担当可否・優先割当・日上限・備考を保存し、監査列のない既存定義を維持する。
def save_worker_skill_map(db: Session, original: WorkerSkillMap | None, values: dict[str, Any], _user: str) -> WorkerSkillMap:
    worker_id = _value(original, values, "WorkerID")
    worker = _worker(db, worker_id)
    # 登録済みの組合せを別人・別工程へ移さず、既存の担当関係を保つ。
    process_id = _value(original, values, "ProductProcessID")
    if original is not None:
        db.refresh(original)
        if original.WorkerID != worker_id or original.ProductProcessID != process_id:
            raise HTTPException(422, "登録済みスキルマップの作業者・工程は変更できません。")
    process = db.get(ProductProcess, process_id) if process_id is not None else None
    product = db.get(Product, process.ProductID) if process is not None else None
    if product is None or product.DeleteFlag or product.LocationID != worker.LocationID:
        raise HTTPException(422, "同じ拠点の有効な製品工程を指定してください。")
    # 同じ担当関係の二重登録を、DB制約違反になる前に案内する。
    duplicate = db.scalar(select(WorkerSkillMap.WorkerSkillMapID).where(
        WorkerSkillMap.WorkerID == worker_id, WorkerSkillMap.ProductProcessID == process_id,
    ))
    if duplicate is not None and (original is None or duplicate != original.WorkerSkillMapID):
        raise HTTPException(409, "この工程のスキルマップは登録済みです。一覧から編集してください。")
    _validate_skill_flags(original, values)
    # 工程別の日上限は正の数量・小数第3位まで。未設定は上限なしとして保持する。
    validate_max_daily_quantity(_value(original, values, "MaxDailyProcessQuantity"), "1日の生産上限")
    _optional_text(original, values, "Remarks", "備考", 500)
    if original is None:
        row = WorkerSkillMap(**values)
        db.add(row)
        return row
    for key, value in values.items():
        setattr(original, key, value)
    return original


# 全工程との対応関係は残し、担当可否の変更から担当を解除する。
def prevent_worker_skill_map_deletion(db: Session, original: WorkerSkillMap, _user: str) -> None:
    _worker(db, original.WorkerID)
    raise HTTPException(409, "スキルマップは削除せず、担当可能を無効にしてください。")


# 一覧では有効な同じ拠点の製品工程だけを表示し、削除済み製品との既存リンクは保持する。
def filter_worker_skill_maps(statement: Any, _request: Request) -> Any:
    return statement.join(ProductProcess, ProductProcess.ProductProcessID == WorkerSkillMap.ProductProcessID).join(
        Product, Product.ProductID == ProductProcess.ProductID,
    ).join(Worker, Worker.WorkerID == WorkerSkillMap.WorkerID).where(
        Product.DeleteFlag == false(), Worker.DeleteFlag == false(), Product.LocationID == Worker.LocationID,
    )


# 日単位計画向けの製品×工程区分スキルマップを保存する。
def save_worker_process_group_skill_map(
    db: Session, original: WorkerProcessGroupSkillMap | None, values: dict[str, Any], _user: str
) -> WorkerProcessGroupSkillMap:
    worker_id = _value(original, values, "WorkerID")
    worker = _worker(db, worker_id)
    product_id = _value(original, values, "ProductID")
    group_id = _value(original, values, "ProcessGroupID")
    if original is not None:
        db.refresh(original)
        if (original.WorkerID, original.ProductID, original.ProcessGroupID) != (worker_id, product_id, group_id):
            raise HTTPException(422, "登録済みスキルマップの作業者・製品・工程区分は変更できません。")
    product = db.get(Product, product_id) if product_id is not None else None
    group = db.get(ProcessGroup, group_id) if group_id is not None else None
    if (product is None or product.DeleteFlag or product.LocationID != worker.LocationID
            or group is None or group.DeleteFlag or group.LocationID != worker.LocationID):
        raise HTTPException(422, "同じ拠点の有効な製品と工程区分を指定してください。")
    # 製品に該当工程区分の工程が1件以上ある組合せのみ保存を許可する。
    has_process = db.scalar(select(ProductProcess.ProductProcessID).where(
        ProductProcess.ProductID == product_id, ProductProcess.ProcessGroupID == group_id,
    ).limit(1))
    if has_process is None:
        raise HTTPException(422, "この製品の工程で使用している工程区分を指定してください。")
    duplicate = db.scalar(select(WorkerProcessGroupSkillMap.WorkerProcessGroupSkillMapID).where(
        WorkerProcessGroupSkillMap.WorkerID == worker_id,
        WorkerProcessGroupSkillMap.ProductID == product_id,
        WorkerProcessGroupSkillMap.ProcessGroupID == group_id,
    ))
    if duplicate is not None and (original is None or duplicate != original.WorkerProcessGroupSkillMapID):
        raise HTTPException(409, "この製品・工程区分のスキルマップは登録済みです。一覧から編集してください。")
    _validate_skill_flags(original, values)
    _optional_text(original, values, "Remarks", "備考", 500)
    if original is None:
        row = WorkerProcessGroupSkillMap(**values)
        db.add(row)
        return row
    for key, value in values.items():
        setattr(original, key, value)
    return original


# 製品×工程区分のスキルマップ行は削除せず、担当可否の変更から担当を解除する。
def prevent_worker_process_group_skill_map_deletion(
    db: Session, original: WorkerProcessGroupSkillMap, _user: str
) -> None:
    _worker(db, original.WorkerID)
    raise HTTPException(409, "スキルマップは削除せず、担当可能を無効にしてください。")


# 一覧では有効な製品・工程区分かつ、該当工程区分の工程を持つ組合せだけを表示する。
def filter_worker_process_group_skill_maps(statement: Any, _request: Request) -> Any:
    used_in_product = exists().where(
        ProductProcess.ProductID == WorkerProcessGroupSkillMap.ProductID,
        ProductProcess.ProcessGroupID == WorkerProcessGroupSkillMap.ProcessGroupID,
    )
    return (
        statement
        .join(Product, Product.ProductID == WorkerProcessGroupSkillMap.ProductID)
        .join(ProcessGroup, ProcessGroup.ProcessGroupID == WorkerProcessGroupSkillMap.ProcessGroupID)
        .join(Worker, Worker.WorkerID == WorkerProcessGroupSkillMap.WorkerID)
        .where(
            Product.DeleteFlag == false(),
            ProcessGroup.DeleteFlag == false(),
            Worker.DeleteFlag == false(),
            Product.LocationID == Worker.LocationID,
            ProcessGroup.LocationID == Worker.LocationID,
            used_in_product,
        )
    )


# 作業負荷除外の変更対象となる日単位の下書き計画を抽出し、計算中の競合を防ぐ。
def _affected_day_draft_plans(db: Session, location_id: int) -> list[Plan]:
    matching_plans = select(Plan).join(
        CalculationSetting,
        CalculationSetting.CalculationSettingID == Plan.CalculationSettingID,
    ).where(
        Plan.LocationID == location_id,
        Plan.Status == "DRAFT",
        CalculationSetting.TimeUnit == "DAY",
    )
    if db.scalar(select(SolverRun.RunID).where(
        SolverRun.PlanID.in_(matching_plans.with_only_columns(Plan.PlanID)),
        SolverRun.Status == RUN_STATUS_RUNNING,
    ).limit(1)) is not None:
        raise HTTPException(409, "計画を計算中です。計算が終わってから保存してください。")
    return list(db.scalars(matching_plans.order_by(Plan.PlanID)))


# 日単位拠点のロックを先に取得したうえで、対象作業者と日単位モードを検証する。
def _lock_day_worker_for_cap(db: Session, worker_id: int | None) -> tuple[Worker, Location]:
    worker = db.get(Worker, worker_id) if worker_id is not None else None
    if worker is None or worker.DeleteFlag:
        raise HTTPException(422, "有効な作業者を指定してください。")
    # 日別上限APIと同じ順序（Location→Worker）でロックし、デッドロックを防ぐ。
    location = lock_plan_location(db, worker.LocationID)
    if location is None or location.DeleteFlag:
        raise HTTPException(422, "有効な拠点の作業者を指定してください。")
    if location.LocationTimeUnit != "DAY":
        raise HTTPException(422, "作業負荷除外は日単位計算の拠点でのみ設定できます。")
    worker = _locked_worker(db, worker)
    return worker, location


# 日単位計画向けの作業者×工程区分の作業負荷除外を保存し、下書き計画の評価を更新する。
def save_worker_exclude_process_group_daily_cap(
    db: Session, original: WorkerExcludeProcessGroupDailyCap | None, values: dict[str, Any], user: str
) -> WorkerExcludeProcessGroupDailyCap:
    worker_id = _value(original, values, "WorkerID")
    worker, location = _lock_day_worker_for_cap(db, worker_id)
    if original is not None:
        db.refresh(original)
        orig_worker = db.get(Worker, original.WorkerID)
        if orig_worker is not None and orig_worker.LocationID != location.LocationID:
            raise HTTPException(422, "別の拠点の作業者へ変更することはできません。")
    group_id = _value(original, values, "ProcessGroupID")
    group = db.get(ProcessGroup, group_id) if group_id is not None else None
    if group is None or group.DeleteFlag or group.LocationID != location.LocationID:
        raise HTTPException(422, "同じ拠点の有効な工程区分を指定してください。")
    # 同じ作業者×工程区分の重複登録を保存前に防止する。
    duplicate = db.scalar(select(WorkerExcludeProcessGroupDailyCap.WorkerExcludeProcessGroupDailyCapID).where(
        WorkerExcludeProcessGroupDailyCap.WorkerID == worker_id,
        WorkerExcludeProcessGroupDailyCap.ProcessGroupID == group_id,
    ))
    if duplicate is not None and (original is None or duplicate != original.WorkerExcludeProcessGroupDailyCapID):
        raise HTTPException(409, "同じ作業者・工程区分の除外設定が登録済みです。一覧から編集してください。")
    exclude_qty = _value(original, values, "ExcludeQuantity")
    if exclude_qty is None or isinstance(exclude_qty, bool):
        raise HTTPException(422, "1日除外台数は正の数量を小数第3位までで入力してください。")
    validate_max_daily_quantity(exclude_qty, "1日除外台数")
    if "ExcludeQuantity" in values:
        values["ExcludeQuantity"] = Decimal(str(exclude_qty))
    apply_on_exc = _value(original, values, "ApplyOnExceptionDays", False)
    if not isinstance(apply_on_exc, bool):
        raise HTTPException(422, "例外日適用フラグは真偽値で指定してください。")
    _optional_text(original, values, "Remarks", "備考", 500)
    plans = _affected_day_draft_plans(db, location.LocationID)
    if original is None:
        row = WorkerExcludeProcessGroupDailyCap(**values, CreatedBy=user)
        db.add(row)
    else:
        for key, value in values.items():
            setattr(original, key, value)
        original.UpdatedBy = user
        row = original
    db.flush()
    # 割付自体は保持しつつ、作業負荷除外の変更を既存下書き計画の評価へ反映する。
    for plan in plans:
        refresh_day_plan_evaluation(db, plan, user, daily_quantity_changed=True)
    return row


# 作業負荷除外を物理削除し、対象拠点の下書き計画の評価を更新する。
def delete_worker_exclude_process_group_daily_cap(
    db: Session, original: WorkerExcludeProcessGroupDailyCap, user: str
) -> None:
    worker = db.get(Worker, original.WorkerID)
    plans: list[Plan] = []
    if worker is not None:
        location = lock_plan_location(db, worker.LocationID)
        if location is not None and not location.DeleteFlag and location.LocationTimeUnit == "DAY":
            plans = _affected_day_draft_plans(db, location.LocationID)
    db.delete(original)
    db.flush()
    for plan in plans:
        refresh_day_plan_evaluation(db, plan, user, daily_quantity_changed=True)


# 一覧では有効な作業者・工程区分に絞り込み、locationId指定時は拠点単位で抽出する。
def filter_worker_exclude_process_group_daily_caps(statement: Any, request: Request) -> Any:
    stmt = (
        statement
        .join(Worker, Worker.WorkerID == WorkerExcludeProcessGroupDailyCap.WorkerID)
        .join(ProcessGroup, ProcessGroup.ProcessGroupID == WorkerExcludeProcessGroupDailyCap.ProcessGroupID)
        .where(
            Worker.DeleteFlag == false(),
            ProcessGroup.DeleteFlag == false(),
            ProcessGroup.LocationID == Worker.LocationID,
        )
    )
    location_param = request.query_params.get("locationId")
    if location_param is not None:
        try:
            location_id = int(location_param)
        except ValueError:
            raise HTTPException(422, "検索条件の数値が不正です。") from None
        stmt = stmt.where(Worker.LocationID == location_id)
    return stmt
