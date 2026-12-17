"""日単位計算の拠点ごとに役割名・表示順を管理し、使用中の役割を保護する。"""
from typing import Any

from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.orm import Session

from app.models.masters import Location, ProductProcess, Worker, WorkerRole
from app.models.transactions import Task
from app.services.product_validation import _name, _value
from app.services.resource_order_service import _delete_ordered, _save_ordered


def worker_role_scope() -> ColumnElement[bool]:
    """一覧・個別取得・変更対象の検索を日単位計算の有効な拠点に限る。"""
    return WorkerRole.LocationID.in_(select(Location.LocationID).where(
        Location.LocationTimeUnit == "DAY",
        Location.DeleteFlag == false(),
    ))


def _validate_role(db: Session, original: WorkerRole | None, values: dict[str, Any]) -> None:
    """拠点のロック取得後に重複を確認し、削除済みの名称は再登録できるようにする。"""
    location_id = _value(original, values, "LocationID")
    location = db.get(Location, location_id)
    if location is None or location.LocationTimeUnit != "DAY":
        raise HTTPException(422, "役割マスタは日単位計算の拠点でのみ利用できます。")
    if "DeleteFlag" in values and values["DeleteFlag"] is not False:
        raise HTTPException(422, "役割を削除する場合は削除操作を使ってください。")
    name = _name(original, values, "WorkerRoleName", "役割名")
    duplicate = db.scalar(select(WorkerRole.WorkerRoleID).where(
        WorkerRole.LocationID == location_id,
        WorkerRole.WorkerRoleName == name,
        WorkerRole.DeleteFlag == false(),
    ))
    if duplicate is not None and (original is None or duplicate != original.WorkerRoleID):
        raise HTTPException(409, "同じ役割名が登録されています。")
    if values.get("Remarks") is not None:
        remarks = values["Remarks"].strip()
        if len(remarks) > 500:
            raise HTTPException(422, "備考は500文字以内で入力してください。")
        values["Remarks"] = remarks or None


def save_worker_role(
    db: Session, original: WorkerRole | None, values: dict[str, Any], user: str
) -> WorkerRole:
    """工程区分と同じ並べ替え処理で、挿入・移動後の表示順を連番にする。"""
    return _save_ordered(db, WorkerRole, original, values, user, validate_extra=_validate_role)


def delete_worker_role(db: Session, original: WorkerRole, user: str) -> None:
    """作業者・製品工程・タスクで未使用の役割だけを論理削除する。"""
    role_id = original.WorkerRoleID
    references = (
        ("作業者", select(Worker.WorkerID).where(
            Worker.WorkerRoleID == role_id, Worker.DeleteFlag == false(),
        )),
        ("製品工程", select(ProductProcess.ProductProcessID).where(
            ProductProcess.DefaultWorkerRoleID == role_id,
        )),
        ("タスク", select(Task.TaskID).where(Task.RequiredWorkerRoleID == role_id)),
    )
    for label, statement in references:
        if db.scalar(statement.limit(1)) is not None:
            raise HTTPException(409, f"{label}で使用中のため、この役割は削除できません。")
    _delete_ordered(db, WorkerRole, original, user)
