"""月次カレンダー画面向けの拠点・作業者稼働日取得および日別設定API。"""
from datetime import date, time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.routers.deps import current_user
from app.schemas.base import ApiModel
from app.services.calendar_schedule_service import (
    get_location_calendar_day_detail,
    get_location_calendar_month,
    save_location_calendar_day,
)

router = APIRouter(prefix="/locations", tags=["Calendars"])


# 日別の稼働時間帯（HH:MM形式）を表すレスポンスモデル。
class CalendarDaySlot(ApiModel):
    start: str
    end: str


# カレンダー1日分の拠点稼働状態と作業者人数サマリを表すレスポンスモデル。
class CalendarDayItem(ApiModel):
    date: str
    day_of_week: int
    default_working: bool
    effective_working: bool
    status: Literal["DEFAULT_WORKING", "DEFAULT_OFF", "EXCEPTION_WORKING", "EXCEPTION_OFF"]
    reason: str | None = None
    has_exceptions: bool
    working_slots: list[CalendarDaySlot]
    total_worker_count: int = 0
    working_worker_count: int = 0
    off_worker_count: int = 0


# 月次カレンダー全体のレスポンスモデル。
class LocationCalendarMonthResponse(ApiModel):
    location_id: int
    location_time_unit: str
    year: int
    month: int
    has_base_calendars: bool
    working_weekdays: list[int]
    days: list[CalendarDayItem]


# 右側詳細パネルに表示する作業者1名分の稼働状態。
class CalendarDayWorkerItem(ApiModel):
    worker_id: int
    worker_name: str
    worker_remarks: str | None = None
    default_working: bool
    effective_working: bool
    has_exception: bool
    remark: str | None = None


# 特定日の詳細（拠点状態＋作業者一覧）レスポンスモデル。
class LocationCalendarDayDetailResponse(ApiModel):
    location_id: int
    location_time_unit: str
    has_base_calendars: bool
    day: CalendarDayItem
    workers: list[CalendarDayWorkerItem]


# 作業者1名分の稼働/休日更新入力。
class WorkerCalendarDayUpdate(ApiModel):
    worker_id: int
    working: bool
    remark: str | None = None


# 特定日の拠点稼働状態および作業者別稼働設定を一括変更するリクエストモデル。
class LocationCalendarDayUpdate(ApiModel):
    mode: Literal["DEFAULT", "WORKING", "OFF"]
    reason: str | None = None
    start_time: time | None = None
    end_time: time | None = None
    workers: list[WorkerCalendarDayUpdate] | None = None


# 指定年月の拠点カレンダー（日別の稼働・休日・作業者人数サマリ）を返す。
@router.get("/{location_id}/calendar-month", response_model=LocationCalendarMonthResponse)
def get_calendar_month(
    location_id: int,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    db: Session = Depends(get_db),
):
    tz = get_settings().app_timezone
    return get_location_calendar_month(db, location_id, year, month, tz)


# 指定日の拠点稼働状態と作業者一覧（右側詳細欄用）を返す。
@router.get("/{location_id}/calendar-days/{target_date}", response_model=LocationCalendarDayDetailResponse)
def get_calendar_day_detail(
    location_id: int,
    target_date: date,
    db: Session = Depends(get_db),
):
    tz = get_settings().app_timezone
    return get_location_calendar_day_detail(db, location_id, target_date, tz)


# 指定日の拠点稼働状態と作業者ごとの稼働/休日設定を一括保存する。
@router.put("/{location_id}/calendar-days/{target_date}", response_model=LocationCalendarDayDetailResponse)
def put_calendar_day(
    location_id: int,
    target_date: date,
    body: LocationCalendarDayUpdate,
    db: Session = Depends(get_db),
    user: str = Depends(current_user),
):
    tz = get_settings().app_timezone
    worker_payload = (
        [item.model_dump() for item in body.workers]
        if body.workers is not None
        else None
    )
    try:
        detail = save_location_calendar_day(
            db,
            location_id,
            target_date,
            body.mode,
            body.reason,
            body.start_time,
            body.end_time,
            worker_payload,
            user,
            tz,
        )
        db.commit()
        return detail
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
