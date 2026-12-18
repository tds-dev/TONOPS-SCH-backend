"""拠点ごとのマスタの表示順を1始まりの連番で保存・並べ替えする処理。"""
from typing import Any, TypeVar

from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.models.masters import (
    Location,
    ProcessGroup,
    ProductProcessGroupResource,
    Resource,
    ResourceGroup,
    ResourceWorker,
    Worker,
    WorkerRole,
)
from app.services.calendar_service import validate_resource_location_write

# リソース・リソースグループ・工程区分・役割の共通並び替え対象。
OrderedMaster = TypeVar("OrderedMaster", Resource, ResourceGroup, ProcessGroup, WorkerRole)


# 同じ拠点の更新を直列化し、削除されていない対象行を現在の表示順で取得する。
def _locked_rows(db: Session, model: type[OrderedMaster], location_id: int | None) -> list[OrderedMaster]:
    # SQL Serverでは拠点行を更新用にロックし、同時更新による連番の崩れを防ぐ。
    location = db.scalar(
        select(Location)
        .where(Location.LocationID == location_id)
        .with_hint(Location, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
        .execution_options(populate_existing=True)
    ) if location_id is not None else None
    if location is None or location.DeleteFlag:
        raise HTTPException(422, "有効な拠点を指定してください。")
    pk_col = list(model.__table__.primary_key.columns)[0]
    return list(
        db.scalars(
            select(model)
            .where(model.LocationID == location_id, model.DeleteFlag == false())
            .order_by(model.SortOrder, pk_col)
            .execution_options(populate_existing=True)
        )
    )


# 表示順が1～上限の整数であることを確認し、0以下や不正値を拒否する。
def _validate_sort_order(value: Any, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise HTTPException(422, f"表示順は1～{maximum}の整数で指定してください。")
    return value


# 変更が発生した行だけ表示順と更新者を書き換え、未変更行の更新履歴を保つ。
def _assign_sort_orders(rows: list[OrderedMaster], user: str, start: int = 1) -> None:
    for number, row in enumerate(rows, start=start):
        if row.SortOrder != number:
            row.SortOrder = number
            row.UpdatedBy = user


# 拠点別マスタの追加・更新を行い、表示順を1始まりの連番へ揃える。
def _save_ordered(
    db: Session,
    model: type[OrderedMaster],
    original: OrderedMaster | None,
    values: dict[str, Any],
    user: str,
    validate_extra=None,
) -> OrderedMaster:
    location_id = original.LocationID if original is not None else values.get("LocationID")
    if original is not None and "LocationID" in values and values["LocationID"] != original.LocationID:
        raise HTTPException(422, "登録済みデータの拠点は変更できません。")
    if values.get("DeleteFlag"):
        raise HTTPException(422, "削除するときは削除操作を使ってください。")
    rows = _locked_rows(db, model, location_id)
    if original is not None and original not in rows:
        raise HTTPException(404, "対象データは削除されています。一覧を再読込してください。")
    if validate_extra is not None:
        validate_extra(db, original, values)

    # 新規は末尾の次まで、編集は現在の件数までを許可する。
    maximum = len(rows) + (1 if original is None else 0)
    if original is None:
        target = _validate_sort_order(values.get("SortOrder", maximum), maximum)
        # 挿入位置より後ろの行を1つずつ繰り下げて連番を保つ。
        for index, row in enumerate(rows, start=1):
            new_order = index if index < target else index + 1
            if row.SortOrder != new_order:
                row.SortOrder = new_order
                row.UpdatedBy = user
        created = model(**{**values, "SortOrder": target}, CreatedBy=user)
        db.add(created)
        db.flush()
        return created

    if "SortOrder" in values:
        target = _validate_sort_order(values["SortOrder"], maximum)
        current_index = rows.index(original)
        # 対象行を移動先へ差し込み、拠点内の全有効行を1から振り直す。
        rows.pop(current_index)
        rows.insert(target - 1, original)
        _assign_sort_orders(rows, user)
    for key, value in values.items():
        if key != "SortOrder":
            setattr(original, key, value)
    original.UpdatedBy = user
    db.flush()
    return original


# 論理削除を実行し、残った有効行の表示順を1からの連番へ詰め直す。
def _delete_ordered(db: Session, model: type[OrderedMaster], original: OrderedMaster, user: str) -> None:
    rows = _locked_rows(db, model, original.LocationID)
    if original not in rows:
        raise HTTPException(404, "対象データは削除されています。一覧を再読込してください。")
    original.DeleteFlag = True
    original.UpdatedBy = user
    rows.remove(original)
    _assign_sort_orders(rows, user)
    db.flush()


# リソース・リソースグループ共通の対象工程区分を確認する（NULLは全工程区分共通として許可）。
def _validate_target_process_group(db: Session, location_id: int | None, process_group_id: int | None) -> None:
    if process_group_id is None:
        return
    group = db.get(ProcessGroup, process_group_id)
    if group is None or group.DeleteFlag or group.LocationID != location_id:
        raise HTTPException(422, "同じ拠点の有効な工程区分を指定してください。")


# 既存製品のリソース候補で使用中の工程区分と矛盾する変更を防ぐ。
def _protect_mismatched_group_resource_reference(
    db: Session, column: Any, identifier: int, process_group_id: int | None
) -> None:
    if process_group_id is None:
        return
    mismatched = db.scalar(
        select(ProductProcessGroupResource.ProductProcessGroupResourceID)
        .where(column == identifier, ProductProcessGroupResource.ProcessGroupID != process_group_id)
        .limit(1)
    )
    if mismatched is not None:
        raise HTTPException(
            409,
            "別の工程区分の製品リソース候補で使用中です。先に製品側のリソース候補設定を変更してください。",
        )


# リソース保存時に所属拠点・能力値・対象工程区分・所属グループとの整合を確認する。
def _validate_resource_write(db: Session, original: Resource | None, values: dict[str, Any]) -> None:
    validate_resource_location_write(db, original, values)
    location_id = original.LocationID if original is not None else values.get("LocationID")
    process_group_id = values["ProcessGroupID"] if "ProcessGroupID" in values else getattr(original, "ProcessGroupID", None)
    resource_group_id = values["ResourceGroupID"] if "ResourceGroupID" in values else getattr(original, "ResourceGroupID", None)
    _validate_target_process_group(db, location_id, process_group_id)
    if resource_group_id is not None:
        rgroup = db.get(ResourceGroup, resource_group_id)
        if rgroup is None or rgroup.DeleteFlag or rgroup.LocationID != location_id:
            raise HTTPException(422, "同じ拠点の有効なリソースグループを指定してください。")
        # 所属グループに工程区分が指定されている場合、別区分のリソースは所属させない。
        if rgroup.ProcessGroupID is not None and process_group_id is not None and rgroup.ProcessGroupID != process_group_id:
            raise HTTPException(422, "所属リソースグループの対象工程区分と異なる工程区分は指定できません。")
    if original is not None:
        _protect_mismatched_group_resource_reference(
            db, ProductProcessGroupResource.ResourceID, original.ResourceID, process_group_id
        )


# リソースグループ保存時に対象工程区分・所属リソース・製品候補との整合を確認する。
def _validate_resource_group_write(db: Session, original: ResourceGroup | None, values: dict[str, Any]) -> None:
    location_id = original.LocationID if original is not None else values.get("LocationID")
    process_group_id = values["ProcessGroupID"] if "ProcessGroupID" in values else getattr(original, "ProcessGroupID", None)
    _validate_target_process_group(db, location_id, process_group_id)
    if original is not None and process_group_id is not None:
        _protect_mismatched_group_resource_reference(
            db, ProductProcessGroupResource.ResourceGroupID, original.ResourceGroupID, process_group_id
        )
        # すでに別工程区分が設定されている所属リソースがある場合は変更を止める。
        mismatched_member = db.scalar(
            select(Resource.ResourceID)
            .where(
                Resource.ResourceGroupID == original.ResourceGroupID,
                Resource.DeleteFlag == false(),
                Resource.ProcessGroupID.is_not(None),
                Resource.ProcessGroupID != process_group_id,
            )
            .limit(1)
        )
        if mismatched_member is not None:
            raise HTTPException(
                409,
                "異なる工程区分が設定された所属リソースが存在します。先にリソース側の対象工程区分を変更してください。",
            )


# リソースへ紐づける担当作業者ID一覧の重複・同一拠点・未削除を確認する。
def _validate_resource_worker_ids(
    db: Session, original: Resource | None, location_id: int | None, worker_ids: list[int]
) -> None:
    if len(worker_ids) != len(set(worker_ids)):
        raise HTTPException(422, "同じ作業者を重複して指定できません。")
    existing_ids = {link.WorkerID for link in original.worker_links} if original is not None else set()
    # 既存の参照は維持でき、新しく追加する指定は同じ拠点の未削除作業者に限定する。
    valid_ids = set(
        db.scalars(
            select(Worker.WorkerID).where(
                Worker.LocationID == location_id,
                Worker.DeleteFlag == false(),
            )
        ).all()
    )
    if set(worker_ids) - existing_ids - valid_ids:
        raise HTTPException(422, "同じ拠点の有効な作業者を指定してください。")


# リソースの登録・更新時に、拠点・稼働上限時間・対象工程区分・表示順・担当作業者をまとめて処理する。
def save_resource(db: Session, original: Resource | None, values: dict[str, Any], user: str) -> Resource:
    # 未送信と全解除（空配列）を区別し、他項目だけの編集では既存紐づけを維持する。
    worker_ids = values.pop("worker_ids", None)
    if worker_ids is not None:
        location_id = original.LocationID if original is not None else values.get("LocationID")
        _validate_resource_worker_ids(db, original, location_id, worker_ids)
    resource = _save_ordered(db, Resource, original, values, user, validate_extra=_validate_resource_write)
    if worker_ids is not None:
        # ロック再取得後の最新リンクを使って差分同期し、解除された行だけ削除する。
        current_links = {link.WorkerID: link for link in resource.worker_links}
        resource.worker_links = [
            current_links[worker_id] if worker_id in current_links else ResourceWorker(WorkerID=worker_id)
            for worker_id in sorted(worker_ids)
        ]
        db.flush()
    return resource


# リソースを論理削除し、同拠点の残りリソースの表示順を連番へ整える。
def delete_resource(db: Session, original: Resource, user: str) -> None:
    _protect_group_resource_reference(db, ProductProcessGroupResource.ResourceID, original.ResourceID)
    _delete_ordered(db, Resource, original, user)


# リソースグループの登録・更新時に、対象工程区分・1始まりの表示順を連番として保存する。
def save_resource_group(
    db: Session, original: ResourceGroup | None, values: dict[str, Any], user: str
) -> ResourceGroup:
    return _save_ordered(db, ResourceGroup, original, values, user, validate_extra=_validate_resource_group_write)


# リソースグループを論理削除し、同拠点の残りグループの表示順を連番へ整える。
def delete_resource_group(db: Session, original: ResourceGroup, user: str) -> None:
    _protect_group_resource_reference(db, ProductProcessGroupResource.ResourceGroupID, original.ResourceGroupID)
    _delete_ordered(db, ResourceGroup, original, user)


# 論理削除で外部キーが残る設備も、製品の区分設定から使用中なら削除を止める。
def _protect_group_resource_reference(db: Session, column: Any, identifier: int) -> None:
    used = db.scalar(select(ProductProcessGroupResource.ProductProcessGroupResourceID).where(column == identifier).limit(1))
    if used is not None:
        raise HTTPException(409, "製品の工程区分で使用中です。先にリソース候補の設定を削除してください。")
