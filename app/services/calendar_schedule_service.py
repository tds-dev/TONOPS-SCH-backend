"""月次カレンダー画面向けの拠点・作業者稼働日取得および日別設定更新処理。"""
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.core.timeutil import weekday_number
from app.models.masters import (
    Calendar,
    CalendarException,
    Location,
    Worker,
    WorkerCalendar,
    WorkerCalendarException,
)
from app.services.calendar_service import _location, calendar_specs
from app.services.worktime import (
    ExceptionSpec,
    Interval,
    WorkSpec,
    expand_worker_working_time,
    expand_working_time,
)

CalendarDayMode = Literal["DEFAULT", "WORKING", "OFF"]
CalendarDayStatusCode = Literal[
    "DEFAULT_WORKING",
    "DEFAULT_OFF",
    "EXCEPTION_WORKING",
    "EXCEPTION_OFF",
]


# 1日分の展開済み稼働区間を HH:MM 形式の辞書リストへ変換する。
def _day_slots(intervals: list[Interval], day_start: datetime, day_end: datetime) -> list[dict[str, str]]:
    slots: list[dict[str, str]] = []
    for s, e in intervals:
        if e <= day_start or s >= day_end:
            continue
        cs = max(s, day_start)
        ce = min(e, day_end)
        if ce <= cs:
            continue
        end_label = "24:00" if ce == day_end else ce.strftime("%H:%M")
        slots.append({"start": cs.strftime("%H:%M"), "end": end_label})
    return slots


# 展開済み区間（複数日またぎを含む）から、1分でも稼働時間が残る日付集合を求める。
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


# 指定拠点の有効作業者と、その通常勤務・期間内例外をまとめて読み込む。
def _load_location_workers_data(
    db: Session,
    location_id: int,
    range_start: datetime,
    range_end: datetime,
) -> tuple[list[Worker], dict[int, list[WorkSpec]], dict[int, list[WorkerCalendarException]]]:
    workers = list(db.scalars(
        select(Worker)
        .where(Worker.LocationID == location_id, Worker.DeleteFlag == false())
        .order_by(Worker.WorkerID)
    ))
    worker_ids = [w.WorkerID for w in workers]
    worker_cals: dict[int, list[WorkSpec]] = {wid: [] for wid in worker_ids}
    worker_excs: dict[int, list[WorkerCalendarException]] = {wid: [] for wid in worker_ids}
    if not worker_ids:
        return workers, worker_cals, worker_excs

    for wc in db.scalars(
        select(WorkerCalendar).where(
            WorkerCalendar.WorkerID.in_(worker_ids),
            WorkerCalendar.DeleteFlag == false(),
        )
    ):
        worker_cals[wc.WorkerID].append(WorkSpec(wc.DayOfWeek, wc.StartTime, wc.EndTime))

    for we in db.scalars(
        select(WorkerCalendarException)
        .where(
            WorkerCalendarException.WorkerID.in_(worker_ids),
            WorkerCalendarException.StartAt < range_end,
            WorkerCalendarException.EndAt > range_start,
        )
        .order_by(WorkerCalendarException.StartAt, WorkerCalendarException.ExceptionID)
    ):
        worker_excs[we.WorkerID].append(we)

    return workers, worker_cals, worker_excs


# 指定日の拠点稼働状態と作業者人数サマリを1日分のレスポンス辞書へまとめる。
def _build_day_item(
    target_date: date,
    has_base_calendars: bool,
    working_weekdays: set[int],
    exceptions: list[CalendarException],
    intervals: list[Interval],
    *,
    total_worker_count: int = 0,
    working_worker_count: int = 0,
) -> dict:
    dow = weekday_number(target_date)
    day_start = datetime.combine(target_date, time(0, 0))
    day_end = day_start + timedelta(days=1)

    default_working = (not has_base_calendars) or (dow in working_weekdays)
    slots = _day_slots(intervals, day_start, day_end)
    effective_working = (not has_base_calendars) or len(slots) > 0

    day_excs = [exc for exc in exceptions if exc.StartAt < day_end and exc.EndAt > day_start]
    has_exc_working = any(bool(exc.IsWorking) for exc in day_excs)
    has_exc_off = any(not bool(exc.IsWorking) for exc in day_excs)

    if effective_working and has_exc_working:
        status_code: CalendarDayStatusCode = "EXCEPTION_WORKING"
    elif (not effective_working) and has_exc_off:
        status_code = "EXCEPTION_OFF"
    elif effective_working:
        status_code = "DEFAULT_WORKING"
    else:
        status_code = "DEFAULT_OFF"

    reasons: list[str] = []
    for exc in day_excs:
        text = (exc.Reason or "").strip()
        if text and text not in reasons:
            reasons.append(text)

    actual_working_workers = working_worker_count if effective_working else 0
    off_worker_count = max(0, total_worker_count - actual_working_workers) if effective_working else 0

    return {
        "date": target_date.isoformat(),
        "dayOfWeek": dow,
        "defaultWorking": default_working,
        "effectiveWorking": effective_working,
        "status": status_code,
        "reason": " / ".join(reasons) if reasons else None,
        "hasExceptions": len(day_excs) > 0,
        "workingSlots": slots,
        "totalWorkerCount": total_worker_count,
        "workingWorkerCount": actual_working_workers,
        "offWorkerCount": off_worker_count,
    }


# 拠点稼働日（通常稼働または案Aによる拠点例外稼働日）を前提に、各作業者の日別状態を組み立てる。
def _build_day_workers(
    target_date: date,
    loc_work: list[WorkSpec],
    loc_default_working: bool,
    workers: list[Worker],
    worker_cals: dict[int, list[WorkSpec]],
    worker_excs: dict[int, list[WorkerCalendarException]],
    tz: str,
) -> list[dict]:
    dow = weekday_number(target_date)
    day_start = datetime.combine(target_date, time(0, 0))
    day_end = day_start + timedelta(days=1)

    # 案A（拠点連動型）：拠点がもともと定休日（土日など）を稼働日にする場合、
    # 拠点の例外稼働を反映した状態では原則全作業者が出勤可能となる。
    simulated_loc_excs = (
        [ExceptionSpec(day_start, day_end, is_working=True)]
        if not loc_default_working
        else []
    )

    items: list[dict] = []
    for w in workers:
        w_work = worker_cals[w.WorkerID] if worker_cals[w.WorkerID] else loc_work
        base_weekday_working = (not w_work) or any(row.day_of_week == dow for row in w_work)
        # 拠点が稼働日であるときの既定の出勤可否（案Aでは拠点定休日→例外稼働時は全員既定で稼働日）。
        default_working = True if not loc_default_working else base_weekday_working

        day_w_excs = [
            exc for exc in worker_excs[w.WorkerID]
            if exc.StartAt < day_end and exc.EndAt > day_start
        ]
        exc_specs = [
            ExceptionSpec(exc.StartAt, exc.EndAt, bool(exc.IsWorking))
            for exc in day_w_excs
        ]

        if not w_work:
            effective_working = True
        else:
            intervals = expand_worker_working_time(
                w_work, simulated_loc_excs, exc_specs, day_start, day_end, tz
            )
            effective_working = len(intervals) > 0

        remarks: list[str] = []
        for exc in day_w_excs:
            text = (exc.Remark or "").strip()
            if text and text not in remarks:
                remarks.append(text)

        items.append({
            "workerId": w.WorkerID,
            "workerName": w.WorkerName,
            "workerRemarks": w.Remarks,
            "defaultWorking": default_working,
            "effectiveWorking": effective_working,
            "hasException": len(day_w_excs) > 0,
            "remark": " / ".join(remarks) if remarks else None,
        })

    return items


# 指定拠点・年月の月次カレンダー表示データを組み立てる。
def get_location_calendar_month(db: Session, location_id: int, year: int, month: int, tz: str) -> dict:
    location = db.get(Location, location_id)
    if location is None or location.DeleteFlag:
        raise HTTPException(404, f"Location {location_id} not found")

    last_day_num = monthrange(year, month)[1]
    first_day = date(year, month, 1)
    last_day = date(year, month, last_day_num)
    month_start = datetime.combine(first_day, time(0, 0))
    month_end = datetime.combine(last_day + timedelta(days=1), time(0, 0))

    work_rows, exc_specs = calendar_specs(db, location_id)
    has_base_calendars = len(work_rows) > 0
    working_weekdays = sorted({row.day_of_week for row in work_rows})
    working_weekday_set = set(working_weekdays)

    exceptions = list(db.scalars(
        select(CalendarException).where(
            CalendarException.LocationID == location_id,
            CalendarException.StartAt < month_end,
            CalendarException.EndAt > month_start,
        ).order_by(CalendarException.StartAt, CalendarException.ExceptionID)
    ))

    intervals = (
        expand_working_time(work_rows, exc_specs, month_start, month_end, tz)
        if has_base_calendars
        else [(month_start, month_end)]
    )

    # 月内の各日における出勤可能作業者数を案Aロジックで集計する。
    workers, worker_cals, worker_excs = _load_location_workers_data(
        db, location_id, month_start, month_end
    )
    loc_active_dates = (
        _intervals_to_dates(intervals)
        if has_base_calendars
        else {date(year, month, d) for d in range(1, last_day_num + 1)}
    )
    working_count_by_date: dict[date, int] = {
        date(year, month, d): 0 for d in range(1, last_day_num + 1)
    }
    for w in workers:
        w_work = worker_cals[w.WorkerID] if worker_cals[w.WorkerID] else work_rows
        if not w_work:
            w_dates = loc_active_dates
        else:
            w_exc_specs = [
                ExceptionSpec(e.StartAt, e.EndAt, bool(e.IsWorking))
                for e in worker_excs[w.WorkerID]
            ]
            w_intervals = expand_worker_working_time(
                w_work, exc_specs, w_exc_specs, month_start, month_end, tz
            )
            w_dates = _intervals_to_dates(w_intervals) & loc_active_dates
        for d in w_dates:
            if d in working_count_by_date:
                working_count_by_date[d] += 1

    total_workers = len(workers)
    days = [
        _build_day_item(
            date(year, month, d),
            has_base_calendars,
            working_weekday_set,
            exceptions,
            intervals,
            total_worker_count=total_workers,
            working_worker_count=working_count_by_date[date(year, month, d)],
        )
        for d in range(1, last_day_num + 1)
    ]

    return {
        "locationId": location.LocationID,
        "locationTimeUnit": location.LocationTimeUnit,
        "year": year,
        "month": month,
        "hasBaseCalendars": has_base_calendars,
        "workingWeekdays": working_weekdays,
        "days": days,
    }


# 指定日の拠点稼働状態と全作業者の出勤状態（右側詳細パネル用）を取得する。
def get_location_calendar_day_detail(
    db: Session,
    location_id: int,
    target_date: date,
    tz: str,
) -> dict:
    location = db.get(Location, location_id)
    if location is None or location.DeleteFlag:
        raise HTTPException(404, f"Location {location_id} not found")

    day_start = datetime.combine(target_date, time(0, 0))
    day_end = day_start + timedelta(days=1)

    work_rows, exc_specs = calendar_specs(db, location_id)
    has_base = len(work_rows) > 0
    working_weekday_set = {row.day_of_week for row in work_rows}
    loc_default_working = (not has_base) or (weekday_number(target_date) in working_weekday_set)

    day_excs = list(db.scalars(
        select(CalendarException).where(
            CalendarException.LocationID == location_id,
            CalendarException.StartAt < day_end,
            CalendarException.EndAt > day_start,
        ).order_by(CalendarException.StartAt, CalendarException.ExceptionID)
    ))
    intervals = (
        expand_working_time(work_rows, exc_specs, day_start, day_end, tz)
        if has_base
        else [(day_start, day_end)]
    )

    workers, worker_cals, worker_excs = _load_location_workers_data(
        db, location_id, day_start, day_end
    )
    worker_items = _build_day_workers(
        target_date,
        work_rows,
        loc_default_working,
        workers,
        worker_cals,
        worker_excs,
        tz,
    )
    working_worker_count = sum(1 for item in worker_items if item["effectiveWorking"])

    day_item = _build_day_item(
        target_date,
        has_base,
        working_weekday_set,
        day_excs,
        intervals,
        total_worker_count=len(workers),
        working_worker_count=working_worker_count,
    )

    return {
        "locationId": location.LocationID,
        "locationTimeUnit": location.LocationTimeUnit,
        "hasBaseCalendars": has_base,
        "day": day_item,
        "workers": worker_items,
    }


# 対象日の範囲に重なる既存例外を切り抜き、複数日またぎの他日設定を保護する共通処理。
def _carve_out_exceptions(
    db: Session,
    model: type[CalendarException] | type[WorkerCalendarException],
    owner_col: Any,
    owner_field: str,
    owner_id: int,
    text_field: str,
    day_start: datetime,
    day_end: datetime,
    user: str,
) -> None:
    overlapping = list(db.scalars(
        select(model).where(
            owner_col == owner_id,
            model.StartAt < day_end,
            model.EndAt > day_start,
        )
    ))
    for exc in overlapping:
        has_before = exc.StartAt < day_start
        has_after = exc.EndAt > day_end
        if has_before and has_after:
            # 対象日の前後どちらにも期間が残る場合は、後ろ側の区間を別行へ分割する。
            tail = model(**{
                owner_field: getattr(exc, owner_field),
                "StartAt": day_end,
                "EndAt": exc.EndAt,
                "IsWorking": exc.IsWorking,
                text_field: getattr(exc, text_field),
                "CreatedBy": exc.CreatedBy or user,
                "UpdatedBy": user,
            })
            exc.EndAt = day_start
            exc.UpdatedBy = user
            db.add(tail)
        elif has_before:
            exc.EndAt = day_start
            exc.UpdatedBy = user
        elif has_after:
            exc.StartAt = day_end
            exc.UpdatedBy = user
        else:
            db.delete(exc)


# 分単位モードで時刻未指定時の例外稼働時間帯を、拠点の通常勤務から推定する。
def _default_working_window(base_cals: list[Calendar]) -> tuple[time, time]:
    if not base_cals:
        return time(9, 0), time(18, 0)
    min_start = min(row.StartTime for row in base_cals)
    max_end = max(row.EndTime for row in base_cals)
    return (min_start, max_end) if max_end > min_start else (time(9, 0), time(18, 0))


# 指定日の拠点稼働状態および作業者ごとの稼働/休日設定を一括保存し、更新後の詳細を返す。
def save_location_calendar_day(
    db: Session,
    location_id: int,
    target_date: date,
    mode: CalendarDayMode,
    reason: str | None,
    start_time: time | None,
    end_time: time | None,
    worker_updates: list[dict[str, Any]] | None,
    user: str,
    tz: str,
) -> dict:
    location = _location(db, location_id)
    base_cals = list(db.scalars(
        select(Calendar).where(
            Calendar.LocationID == location_id,
            Calendar.DeleteFlag == false(),
        ).order_by(Calendar.DayOfWeek, Calendar.StartTime, Calendar.CalendarID)
    ))
    if mode != "DEFAULT" and not base_cals:
        raise HTTPException(422, "週間の稼働日を登録してから日別の稼働日・休日を設定してください。")

    clean_reason = reason.strip() if isinstance(reason, str) else None
    if clean_reason == "":
        clean_reason = None
    if clean_reason is not None and len(clean_reason) > 100:
        raise HTTPException(422, "理由は100文字以内で入力してください。")

    if (start_time is None) != (end_time is None):
        raise HTTPException(422, "開始時刻と終了時刻は両方指定してください。")
    if start_time is not None and end_time is not None:
        if start_time.tzinfo is not None or end_time.tzinfo is not None:
            raise HTTPException(422, "時刻は日本時間の時刻で指定してください。")
        if end_time <= start_time:
            raise HTTPException(422, "終了時刻は開始時刻より後にしてください。")

    day_start = datetime.combine(target_date, time(0, 0))
    day_end = day_start + timedelta(days=1)

    # 1. 対象日に重なる拠点の既存例外を切り抜く。
    _carve_out_exceptions(
        db, CalendarException, CalendarException.LocationID, "LocationID",
        location_id, "Reason", day_start, day_end, user,
    )

    dow = weekday_number(target_date)
    default_working = (not base_cals) or any(row.DayOfWeek == dow for row in base_cals)

    if mode != "DEFAULT":
        is_day_mode = location.LocationTimeUnit == "DAY"
        has_custom_time = (not is_day_mode) and (start_time is not None and end_time is not None)

        # 通常設定と同じ結果になり、理由も時間帯指定もない場合は冗長な例外行を作らない。
        matches_default = (mode == "WORKING" and default_working) or (mode == "OFF" and not default_working)
        if not (matches_default and clean_reason is None and not has_custom_time):
            if is_day_mode:
                exc_start, exc_end = day_start, day_end
            elif has_custom_time and start_time is not None and end_time is not None:
                exc_start = datetime.combine(target_date, start_time)
                exc_end = datetime.combine(target_date, end_time)
            elif mode == "WORKING":
                def_start, def_end = _default_working_window(base_cals)
                exc_start = datetime.combine(target_date, def_start)
                exc_end = datetime.combine(target_date, def_end)
            else:
                exc_start, exc_end = day_start, day_end

            db.add(CalendarException(
                LocationID=location_id,
                StartAt=exc_start,
                EndAt=exc_end,
                IsWorking=(mode == "WORKING"),
                Reason=clean_reason,
                CreatedBy=user,
            ))

    # 2. 拠点の最終結果が稼働日である場合のみ、作業者ごとの稼働/休日設定を反映する。
    final_loc_working = (
        True if mode == "WORKING" else (False if mode == "OFF" else default_working)
    )
    if final_loc_working and worker_updates:
        workers, worker_cals, _ = _load_location_workers_data(
            db, location_id, day_start, day_end
        )
        valid_worker_ids = {w.WorkerID for w in workers}
        loc_work_specs = [WorkSpec(c.DayOfWeek, c.StartTime, c.EndTime) for c in base_cals]

        for upd in worker_updates:
            wid = upd["worker_id"]
            if wid not in valid_worker_ids:
                raise HTTPException(422, f"拠点に属する有効な作業者ではありません（WorkerID={wid}）。")
            w_working = bool(upd["working"])
            w_remark = upd.get("remark")
            clean_remark = w_remark.strip() if isinstance(w_remark, str) else None
            if clean_remark == "":
                clean_remark = None
            if clean_remark is not None and len(clean_remark) > 500:
                raise HTTPException(422, "作業者の備考は500文字以内で入力してください。")

            # 対象日に重なる本人の既存例外を整理する。
            _carve_out_exceptions(
                db, WorkerCalendarException, WorkerCalendarException.WorkerID, "WorkerID",
                wid, "Remark", day_start, day_end, user,
            )

            # 案Aにおける作業者の既定稼働状態を判定し、異なる場合（または備考あり）だけ例外を保存する。
            w_work = worker_cals[wid] if worker_cals[wid] else loc_work_specs
            base_w_working = (not w_work) or any(row.day_of_week == dow for row in w_work)
            w_default_working = True if not default_working else base_w_working

            if w_working != w_default_working or clean_remark is not None:
                db.add(WorkerCalendarException(
                    WorkerID=wid,
                    StartAt=day_start,
                    EndAt=day_end,
                    IsWorking=w_working,
                    Remark=clean_remark,
                    CreatedBy=user,
                ))

    db.flush()
    return get_location_calendar_day_detail(db, location_id, target_date, tz)
