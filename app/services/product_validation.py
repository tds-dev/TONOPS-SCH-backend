"""製品・製品工程・実行候補の入力と、所属拠点の整合性を確認する処理。"""
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.masters import (
    Location, ProcessGroup, Product, ProductProcess, ProductProcessGroupResource, Resource, ResourceGroup,
    WorkerRole,
)


# 部分更新では未送信の項目を元の保存値で補う。
def _value(original: Any, values: dict[str, Any], key: str, default: Any = None) -> Any:
    if key in values:
        return values[key]
    if original is not None:
        return getattr(original, key)
    return default


# 名称の前後の空白を除き、必須と最大文字数を確認する。
def _name(original: Any, values: dict[str, Any], key: str, label: str) -> str:
    # 今回保存する名称。Noneを空文字へ変換して必須チェックを共通化する。
    name = str(_value(original, values, key) or "").strip()
    if not name or len(name) > 100:
        raise HTTPException(422, f"{label}は1～100文字で入力してください。")
    if key in values:
        values[key] = name
    return name


# 工程番号や分数に使用する整数の範囲を確認する。
def _integer(value: Any, label: str, minimum: int = 0) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= 2147483647:
        raise HTTPException(422, f"{label}は{minimum}～2147483647の整数で入力してください。")


# 製品の名称・任意コード・所属拠点と、拠点内の名称重複を確認する。
def validate_product_write(db: Session, original: Product | None, values: dict[str, Any]) -> None:
    # 保存する名称と拠点。登録済み製品の所属を変えて既存オーダーと食い違うことを防ぐ。
    name = _name(original, values, "ProductName", "製品名")
    # コードの空欄はNULLへ揃え、NVARCHAR(100)を超える入力を保存前に拒否する。
    if "ProductCode" in values and values["ProductCode"] is not None:
        code = values["ProductCode"].strip()
        if len(code) > 100:
            raise HTTPException(422, "品目（製品）コードは100文字以内で入力してください。")
        values["ProductCode"] = code or None
    location_id = _value(original, values, "LocationID")
    if original is not None and location_id != original.LocationID:
        raise HTTPException(422, "登録済み製品の拠点は変更できません。")
    # 新しい製品を登録できる有効な拠点。
    location = db.get(Location, location_id) if location_id is not None else None
    if location is None or location.DeleteFlag:
        raise HTTPException(422, "有効な拠点を指定してください。")
    # 1日上限除外フラグは真偽値のみ許可する。
    exclude_cap = _value(original, values, "ExcludeFromDailyCap", False)
    if not isinstance(exclude_cap, bool):
        raise HTTPException(422, "日上限除外フラグはtrueまたはfalseで指定してください。")
    # 削除済みも含め、同じ拠点で製品名を重複させない。
    duplicate = db.scalar(select(Product.ProductID).where(Product.LocationID == location_id, Product.ProductName == name))
    if duplicate is not None and (original is None or duplicate != original.ProductID):
        raise HTTPException(409, "同じ拠点で製品名が登録済みです。別の名称を入力してください。")


def validate_worker_role(db: Session, location_id: int, role_id: int | None) -> None:
    """作業者・製品工程・タスクで共通の役割参照を確認する。未指定や選択解除は許可する。"""
    if role_id is None:
        return
    role = db.get(WorkerRole, role_id)
    if role is None or role.DeleteFlag or role.LocationID != location_id:
        raise HTTPException(422, "同じ拠点の有効な役割を指定してください。")
    location = db.get(Location, location_id)
    if location is None or location.DeleteFlag or location.LocationTimeUnit != "DAY":
        raise HTTPException(422, "役割は日単位計算の拠点でのみ設定できます。")


# 製品工程の名称、順序、作業時間、待ち時間と製品参照を確認する。
def validate_product_process_write(db: Session, original: ProductProcess | None, values: dict[str, Any]) -> None:
    _name(original, values, "ProcessName", "工程名")
    # 製品の所属先は登録後に変更せず、既存タスクの生成元を保持する。
    product_id = _value(original, values, "ProductID")
    if original is not None and product_id != original.ProductID:
        raise HTTPException(422, "登録済み工程の製品は変更できません。")
    # 工程を登録する有効な製品。
    product = db.get(Product, product_id) if product_id is not None else None
    if product is None or product.DeleteFlag:
        raise HTTPException(422, "有効な製品を指定してください。")
    validate_worker_role(db, product.LocationID, values.get("DefaultWorkerRoleID"))
    _integer(_value(original, values, "DefaultWorkerCount", 1), "デフォルト担当者数", 1)
    # 工程区分が指定された場合は、製品と同じ拠点の有効な工程区分であることを確認する。
    process_group_id = _value(original, values, "ProcessGroupID")
    if process_group_id is not None:
        group = db.get(ProcessGroup, process_group_id)
        if group is None or group.DeleteFlag or group.LocationID != product.LocationID:
            raise HTTPException(422, "製品と同じ拠点の有効な工程区分を指定してください。")
    # 工程番号と、この工程の後に必要な最小・最大待ち時間。
    sequence = _value(original, values, "SequenceNumber")
    minimum = _value(original, values, "MinLagAfterMin", 0)
    maximum = _value(original, values, "MaxLagAfterMin")
    _integer(sequence, "工程番号", 1)
    _integer(minimum, "最小待ち時間")
    if maximum is not None:
        _integer(maximum, "最大待ち時間")
        if maximum < minimum:
            raise HTTPException(422, "最大待ち時間は最小待ち時間以上にしてください。")
    # 部分更新では送信されなかった側の保存値も含め、出荷前後の重複指定を防ぐ。
    before = _value(original, values, "StandardOffsetDaysBefore")
    after = _value(original, values, "StandardOffsetDaysAfter")
    if before is not None and after is not None:
        raise HTTPException(422, "作業日目安は出荷前・出荷後のどちらか一方だけ入力してください。")
    if before is not None:
        _integer(before, "作業日目安（出荷何日前）")
    if after is not None:
        _integer(after, "作業日目安（出荷何日後）", 1)
    duration_days = _value(original, values, "DurationDays", 1)
    _integer(duration_days, "所要稼働日数", 1)
    min_lag_days = _value(original, values, "MinLagDays", 0)
    max_lag_days = _value(original, values, "MaxLagDays")
    _integer(min_lag_days, "次工程までの最小間隔(日)")
    if max_lag_days is not None:
        _integer(max_lag_days, "次工程までの最大間隔(稼働日)")
        if max_lag_days < min_lag_days:
            raise HTTPException(422, "次工程までの最大間隔(稼働日)は次工程までの最小間隔(日)以上にしてください。")
    # 終了直後の最大許容連休日数を検証する。NULLは制限なし。
    max_holidays_after = _value(original, values, "MaxHolidaysAfter")
    if max_holidays_after is not None:
        _integer(max_holidays_after, "次工程までの許容連休日数")
    # 検査成績書発行可能工程フラグは明示した真偽値だけを受け付ける。
    report_target = _value(original, values, "IsInspectionReportTargetFlag", False)
    if not isinstance(report_target, bool):
        raise HTTPException(422, "検査成績書発行可能工程はtrueまたはfalseで指定してください。")
    # 工程の夜間実行（1日上限除外）フラグは明示した真偽値だけを受け付ける。
    exclude_cap = _value(original, values, "ExcludeFromDailyCap", False)
    if not isinstance(exclude_cap, bool):
        raise HTTPException(422, "夜間実行はtrueまたはfalseで指定してください。")
    # 工程番号の重複は専用保存処理で交換する。範囲は製品の工程数に合わせて確認する。
    validate_weekday_settings(original, values)
    validate_process_time(original, values)


# 曜日一覧・有効状態・日本時間の適用期間を確認し、部分更新でも既存値を保持する。
def validate_weekday_settings(original: ProductProcess | None, values: dict[str, Any]) -> None:
    # 設定がない新規工程は、全曜日を許可して既存の計算動作を維持する。
    weekdays = _value(original, values, "AllowedWeekdaysJSON", list(range(7)))
    if (not isinstance(weekdays, list) or not weekdays
            or any(type(day) is not int or not 0 <= day <= 6 for day in weekdays)
            or len(set(weekdays)) != len(weekdays)):
        raise HTTPException(422, "許可曜日は0（日曜）～6（土曜）の重複しない整数を1つ以上指定してください。")
    # 画面以外からの登録も曜日番号順に揃え、取得時の表示と差分を安定させる。
    if "AllowedWeekdaysJSON" in values:
        values["AllowedWeekdaysJSON"] = sorted(weekdays)
    # nullを有効状態として保存せず、明示した真偽値だけを受け付ける。
    enabled = _value(original, values, "WeekdayRestrictionEnabled", True)
    if not isinstance(enabled, bool):
        raise HTTPException(422, "曜日制限の有効状態はtrueまたはfalseで指定してください。")
    # API側で日本時間へ変換された日時を、そのまま前後比較する。
    start = _value(original, values, "WeekdayRestrictionStartAt")
    end = _value(original, values, "WeekdayRestrictionEndAt")
    if start is not None and end is not None and start > end:
        raise HTTPException(422, "曜日制限の終了日時は開始日時以降にしてください。")


# 工程の実行候補を同じ拠点に限定し、設備かグループの片方を確認する。
def validate_product_process_resource_write(db: Session, original: Any, values: dict[str, Any]) -> None:
    # この候補が属する工程と製品。
    process_id = _value(original, values, "ProductProcessID")
    if original is not None and process_id != original.ProductProcessID:
        raise HTTPException(422, "登録済み実行候補の工程は変更できません。")
    process = db.get(ProductProcess, process_id) if process_id is not None else None
    product = db.get(Product, process.ProductID) if process is not None else None
    if product is None or product.DeleteFlag:
        raise HTTPException(422, "有効な製品工程を指定してください。")
    _validate_resource_scope(db, product, original, values)


# 工程・工程区分の両方で、同じ拠点の設備かグループを一方だけ指定する（工程区分指定時は対象区分の一致も確認）。
def _validate_resource_scope(
    db: Session, product: Product, original: Any, values: dict[str, Any], process_group_id: int | None = None
) -> None:
    resource_id = _value(original, values, "ResourceID")
    group_id = _value(original, values, "ResourceGroupID")
    if (resource_id is None) == (group_id is None):
        raise HTTPException(422, "リソースかグループのどちらか一方だけを指定してください。")
    target = db.get(Resource, resource_id) if resource_id is not None else db.get(ResourceGroup, group_id)
    if target is None or target.DeleteFlag or target.LocationID != product.LocationID:
        raise HTTPException(422, "製品と同じ拠点の有効なリソースかグループを指定してください。")
    # リソース・グループに対象工程区分が設定されている場合、別の工程区分には紐づけ不可（NULLは共通利用可）。
    if process_group_id is not None and target.ProcessGroupID is not None and target.ProcessGroupID != process_group_id:
        raise HTTPException(422, "選択したリソースまたはリソースグループは、この工程区分では使用できません。")


# 製品×工程区分の所属を固定し、同じ設備候補の重複登録を防ぐ。
def validate_product_process_group_resource_write(db: Session, original: Any, values: dict[str, Any]) -> None:
    product_id = _value(original, values, "ProductID")
    process_group_id = _value(original, values, "ProcessGroupID")
    if original is not None and (product_id, process_group_id) != (original.ProductID, original.ProcessGroupID):
        raise HTTPException(422, "登録済み実行候補の製品・工程区分は変更できません。")
    product = db.get(Product, product_id) if product_id is not None else None
    group = db.get(ProcessGroup, process_group_id) if process_group_id is not None else None
    if product is None or product.DeleteFlag or group is None or group.DeleteFlag:
        raise HTTPException(422, "有効な製品と工程区分を指定してください。")
    if group.LocationID != product.LocationID:
        raise HTTPException(422, "製品と同じ拠点の工程区分を指定してください。")
    used = db.scalar(select(ProductProcess.ProductProcessID).where(
        ProductProcess.ProductID == product_id, ProductProcess.ProcessGroupID == process_group_id,
    ).limit(1))
    if used is None:
        raise HTTPException(422, "この製品の工程で使用している工程区分を指定してください。")
    _validate_resource_scope(db, product, original, values, process_group_id=process_group_id)
    duplicate = db.scalar(select(ProductProcessGroupResource).where(
        ProductProcessGroupResource.ProductID == product_id,
        ProductProcessGroupResource.ProcessGroupID == process_group_id,
        ProductProcessGroupResource.ResourceID == _value(original, values, "ResourceID"),
        ProductProcessGroupResource.ResourceGroupID == _value(original, values, "ResourceGroupID"),
    ))
    if duplicate is not None and (original is None or duplicate.ProductProcessGroupResourceID != original.ProductProcessGroupResourceID):
        raise HTTPException(409, "この製品の工程区分には同じリソース・グループが登録済みです。")


# 設備候補の有無に関係なく、工程共通の作業時間の範囲と精度を確認する。
def validate_process_time(original: ProductProcess | None, values: dict[str, Any]) -> None:
    # 準備・固定・数量当たり作業時間は未指定ならNULL（日単位計算では不要）。指定時は範囲と桁数を確認する。
    setup = _value(original, values, "SetupMinutes")
    fixed = _value(original, values, "FixedMinutes")
    processing = _value(original, values, "ProcessingMinutes")
    if setup is not None:
        _integer(setup, "準備時間")
    if fixed is not None:
        _integer(fixed, "固定時間")
    if processing is not None:
        # 浮動小数の丸め誤差を避けてDBのNUMERIC(12,4)の範囲と桁数を確認する。
        decimal_processing = Decimal(str(processing))
        if (not decimal_processing.is_finite()
                or decimal_processing < 0 or decimal_processing > Decimal("99999999.9999")
                or decimal_processing != decimal_processing.quantize(Decimal("0.0001"))):
            raise HTTPException(422, "作業時間は0以上99999999.9999以下、小数点以下4桁以内で入力してください。")
