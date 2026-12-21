"""作業者・リソースの日別上限を拠点単位で一覧・一括登録・変更する。"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.engine.solve import refresh_day_plan_evaluation
from app.models.masters import (
    CalculationSetting,
    Location,
    Resource,
    ResourceDailyQuantityException,
    Worker,
    WorkerDailyQuantityException,
)
from app.models.transactions import Plan, RUN_STATUS_RUNNING, SolverRun
from app.routers.deps import current_user
from app.schemas.base import ApiModel
from app.services.plan_validation import lock_plan_location
from app.services.worker_service import validate_max_daily_quantity

router = APIRouter(prefix="/daily-quantity-exceptions", tags=["Daily quantity exceptions"])
QuantityScope = Literal["workers", "resources"]


class Period(ApiModel):
    """開始日と終了日を両方含む日付範囲。"""

    start_date: date
    end_date: date


class ExistingQuantity(Period):
    """画面を開いた後に期間や数量が変更されていないか照合するための元データ。"""

    id: Annotated[int, Field(gt=0)]
    quantity: Annotated[Decimal, Field(allow_inf_nan=False)]


class QuantityRow(ApiModel):
    """新規登録では備考を受け取り、登録済みの行では数量だけを変更する。"""

    target_id: Annotated[int, Field(gt=0)]
    quantity: Annotated[Decimal, Field(allow_inf_nan=False)]
    remarks: Annotated[str | None, Field(max_length=500)] = None
    existing: ExistingQuantity | None = None


class BulkCreate(Period):
    """新規の期間と、選択期間に重なる登録済みの上限をまとめて保存する。"""

    rows: Annotated[list[QuantityRow], Field(min_length=1)]


class UpdateException(Period):
    """登録済みの1件の期間・数量・備考を更新する。"""

    quantity: Annotated[Decimal, Field(allow_inf_nan=False)]
    remarks: Annotated[str | None, Field(max_length=500)] = None


def _table(scope: QuantityScope):
    """種別ごとに対象と例外のマスタ、識別列、数量列を選ぶ。"""
    if scope == "workers":
        return Worker, WorkerDailyQuantityException, "WorkerID", "WorkerDailyQuantityExceptionID", "DailyCapacityQuantity", "WorkerName"
    return Resource, ResourceDailyQuantityException, "ResourceID", "ResourceDailyQuantityExceptionID", "DailyCapacityQuantity", "ResourceName"


def _require_day_location(location: Location | None) -> None:
    """削除されていない日単位拠点だけで日別上限を扱う。"""
    if location is None or location.DeleteFlag:
        raise HTTPException(404, "拠点が見つかりません。")
    if location.LocationTimeUnit != "DAY":
        raise HTTPException(422, "日別上限は日単位モードの拠点で設定できます。")


def _location_targets(db: Session, scope: QuantityScope, location_id: int):
    """通常値の一覧を取得し、別拠点・削除済みの対象を除く。"""
    parent, _, _, _, _, _ = _table(scope)
    # SQL Serverでは同じ列をORDER BYに重複指定できない。
    order_columns = (Resource.SortOrder, Resource.ResourceID) if scope == "resources" else (Worker.WorkerID,)
    return db.scalars(select(parent)
        .where(parent.LocationID == location_id, parent.DeleteFlag == false())
        .order_by(*order_columns)).all()


def _location_exceptions(db: Session, scope: QuantityScope, location_id: int):
    """例外を所有する拠点と対象の有効性を照合する。"""
    parent, model, target_key, _, _, _ = _table(scope)
    return (select(model).join(parent, getattr(model, target_key) == getattr(parent, target_key))
            .where(parent.LocationID == location_id, parent.DeleteFlag == false()))


def _quantity_text(value: Decimal | int | None) -> str | None:
    """作業者の日別上限を小数の丸めなしで画面へ渡す。"""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value) if value is not None else None


@router.get("/{scope}/{location_id}")
def list_exceptions(scope: QuantityScope, location_id: int, db: Session = Depends(get_db)):
    """対象ごとの通常値と、編集できる登録済みの期間を同時に返す。"""
    _require_day_location(db.get(Location, location_id))
    _, model, target_key, pk, qty_key, name_key = _table(scope)
    targets = [{
        "id": getattr(row, target_key),
        "name": getattr(row, name_key),
        "defaultQuantity": _quantity_text(getattr(row, qty_key)),
    } for row in _location_targets(db, scope, location_id)]
    exceptions = db.scalars(_location_exceptions(db, scope, location_id)
        .order_by(model.StartDate.desc(), getattr(model, target_key), getattr(model, pk))).all()
    return {"targets": targets, "exceptions": [{
        "id": getattr(row, pk),
        "targetId": getattr(row, target_key),
        "startDate": row.StartDate,
        "endDate": row.EndDate,
        "quantity": _quantity_text(getattr(row, qty_key)),
        "remarks": row.Remarks,
    } for row in exceptions]}


def _validate_period(period: Period) -> None:
    """終了日が開始日より早い入力を拒否する。同じ日付は1日分として許可する。"""
    if period.end_date < period.start_date:
        raise HTTPException(422, "終了日は開始日以降を指定してください。")


def _validated_quantity(scope: QuantityScope, quantity: Decimal) -> Decimal | int:
    """作業者は小数第3位まで、リソースは正の整数に揃える。"""
    if scope == "workers":
        validate_max_daily_quantity(quantity, "日別上限")
        return quantity
    if not 1 <= quantity <= 2147483647 or quantity != quantity.to_integral_value():
        raise HTTPException(422, "リソースの日別上限は1以上の整数で入力してください。")
    return int(quantity)


def _affected_plans(db: Session, location_id: int, periods: list[tuple[date, date]]) -> list[Plan]:
    """変更期間に重なる日単位の下書きを抽出し、計算中の結果との競合を防ぐ。"""
    overlaps = []
    for first, last in periods:
        overlap = Plan.EndAt > datetime.combine(first, time.min)
        if last < date.max:
            overlap &= Plan.StartAt < datetime.combine(last + timedelta(days=1), time.min)
        overlaps.append(overlap)
    matching_plans = select(Plan).join(CalculationSetting,
        CalculationSetting.CalculationSettingID == Plan.CalculationSettingID).where(
        Plan.LocationID == location_id, Plan.Status == "DRAFT", CalculationSetting.TimeUnit == "DAY",
        or_(*overlaps),
    )
    if db.scalar(select(SolverRun.RunID).where(
        SolverRun.PlanID.in_(matching_plans.with_only_columns(Plan.PlanID)),
        SolverRun.Status == RUN_STATUS_RUNNING,
    ).limit(1)) is not None:
        raise HTTPException(409, "対象期間の計画を計算中です。計算が終わってから保存してください。")
    return list(db.scalars(matching_plans.order_by(Plan.PlanID)))


def _save(db: Session, plans: list[Plan], user: str) -> Response:
    """例外と再評価を同じトランザクションで確定する。"""
    db.flush()
    for plan in plans:
        refresh_day_plan_evaluation(db, plan, user, daily_quantity_changed=True)
    db.commit()
    return Response(status_code=204)


def _check_overlaps(
    db: Session, scope: QuantityScope, location_id: int, period: Period, targets: dict[int, str],
    exclude_id: int | None = None,
) -> dict[int, WorkerDailyQuantityException | ResourceDailyQuantityException]:
    """新規期間の重複を検査し、同じ検索結果を登録済みの数量変更の照合にも使う。"""
    _, model, target_key, pk, _, _ = _table(scope)
    query = _location_exceptions(db, scope, location_id).where(
        model.StartDate <= period.end_date, model.EndDate >= period.start_date,
    )
    if exclude_id is not None:
        query = query.where(getattr(model, pk) != exclude_id)
    existing = {}
    for row in db.scalars(query.order_by(model.StartDate, getattr(model, pk))):
        target_id = getattr(row, target_key)
        if target_id in targets:
            period_text = str(row.StartDate) if row.StartDate == row.EndDate else f"{row.StartDate}〜{row.EndDate}"
            raise HTTPException(409, f"{targets[target_id]}の登録済み期間（{period_text}）と重複しています。")
        existing[getattr(row, pk)] = row
    return existing


@router.post("/{scope}/{location_id}", status_code=204)
def create_exceptions(
    scope: QuantityScope, location_id: int, body: BulkCreate,
    db: Session = Depends(get_db), user: str = Depends(current_user),
):
    """新規と変更をすべて照合してから保存し、対象の計画を一度ずつ再評価する。"""
    _validate_period(body)
    _require_day_location(lock_plan_location(db, location_id))
    _, model, target_key, _, qty_key, name_key = _table(scope)
    targets = {getattr(row, target_key): getattr(row, name_key)
               for row in _location_targets(db, scope, location_id)}
    new_rows = [row for row in body.rows if row.existing is None]
    selected = {row.target_id: targets[row.target_id] for row in new_rows if row.target_id in targets}
    if len(selected) != len(new_rows):
        raise HTTPException(422, "設定対象が重複しているか、拠点内に存在しません。一覧を再読込してください。")
    existing = _check_overlaps(db, scope, location_id, body, selected)
    periods = {(body.start_date, body.end_date)} if new_rows else set()
    updates = []
    for item in body.rows:
        original = item.existing
        if original is None:
            continue
        # 取得範囲は同じ拠点・選択期間内に限定し、同じ設定の二重更新も防ぐ。
        row = existing.pop(original.id, None)
        if (row is None or getattr(row, target_key) != item.target_id
                or (row.StartDate, row.EndDate) != (original.start_date, original.end_date)
                or getattr(row, qty_key) != original.quantity):
            raise HTTPException(409, "登録済みの日別上限が変更されています。一覧を再読み込みしてください。")
        quantity = _validated_quantity(scope, item.quantity)
        if quantity != original.quantity:
            updates.append((row, quantity))
            # 選択日が1日でも、登録済みの数量変更は元の期間全体に適用する。
            periods.add((row.StartDate, row.EndDate))

    if not periods:
        return Response(status_code=204)
    plans = _affected_plans(db, location_id, sorted(periods))
    db.add_all([model(**{
        target_key: row.target_id, qty_key: _validated_quantity(scope, row.quantity),
        "StartDate": body.start_date, "EndDate": body.end_date,
        "Remarks": (row.remarks or "").strip() or None, "CreatedBy": user,
    }) for row in new_rows])
    for row, quantity in updates:
        setattr(row, qty_key, quantity)
        row.UpdatedBy = user
    return _save(db, plans, user)


def _get_exception(db: Session, scope: QuantityScope, location_id: int, exception_id: int):
    """一致する拠点の設定1件を、変更用のロック取得後に読み込む。"""
    _require_day_location(lock_plan_location(db, location_id))
    _, model, _, pk, _, _ = _table(scope)
    row = db.scalar(_location_exceptions(db, scope, location_id).where(getattr(model, pk) == exception_id))
    if row is None:
        raise HTTPException(404, "日別上限の設定が見つかりません。")
    return row


@router.put("/{scope}/{location_id}/{exception_id}", status_code=204)
def update_exception(
    scope: QuantityScope, location_id: int, exception_id: int, body: UpdateException,
    db: Session = Depends(get_db), user: str = Depends(current_user),
):
    """元の期間と変更後の期間の両方を再評価する。"""
    _validate_period(body)
    row = _get_exception(db, scope, location_id, exception_id)
    parent, _, target_key, _, qty_key, name_key = _table(scope)
    target_id = getattr(row, target_key)
    target = db.get(parent, target_id)
    _check_overlaps(db, scope, location_id, body, {target_id: getattr(target, name_key)}, exception_id)
    plans = _affected_plans(db, location_id, [(row.StartDate, row.EndDate), (body.start_date, body.end_date)])
    setattr(row, qty_key, _validated_quantity(scope, body.quantity))
    row.StartDate, row.EndDate = body.start_date, body.end_date
    row.Remarks = (body.remarks or "").strip() or None
    row.UpdatedBy = user
    return _save(db, plans, user)


@router.delete("/{scope}/{location_id}/{exception_id}", status_code=204)
def delete_exception(
    scope: QuantityScope, location_id: int, exception_id: int,
    db: Session = Depends(get_db), user: str = Depends(current_user),
):
    """期間設定を取り消して、その期間を通常値で再評価する。"""
    row = _get_exception(db, scope, location_id, exception_id)
    plans = _affected_plans(db, location_id, [(row.StartDate, row.EndDate)])
    db.delete(row)
    return _save(db, plans, user)
