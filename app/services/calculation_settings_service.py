"""計算設定の入力を検証し、拠点ごとの設定を保存する。"""
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.masters import (
    CalculationSetting,
    DEADLINE_CONSTRAINT_TYPES,
    Location,
    MAX_CALCULATION_TIME_MINUTES,
    MIN_CALCULATION_TIME_MINUTES,
    TIME_UNITS,
)


# 計算設定マスタで検証対象とする評価の重みカラム一覧。
WEIGHT_COLUMNS = (
    "Unscheduled",
    "DeadLine",
    "IsInspectionReportDeadline",
    "LateShift",
    "EarlyShift",
    "WorkerPriority",
    "Stability",
    "Grouping",
)


# 部分更新を既存値と合わせて検証し、計算設定を登録・更新する。
def save_calculation_setting(
    db: Session, original: CalculationSetting | None, values: dict[str, Any], user: str,
) -> CalculationSetting:
    # 未送信の項目は既存値またはモデルと同じ初期値で補う。
    defaults: dict[str, Any] = {
        "LocationID": None,
        "CalculationSettingName": None,
        "TimeUnit": "DAY",
        "DeadLineConstraintType": "SOFT",
        "CalculationTime": MIN_CALCULATION_TIME_MINUTES,
        "GroupingRangeDays": 0,
        **{col: None for col in WEIGHT_COLUMNS},
    }
    current = {
        key: getattr(original, key) if original is not None else default
        for key, default in defaults.items()
    }
    current.update(values)
    if original is not None and current["LocationID"] != original.LocationID:
        raise HTTPException(422, "登録済み計算設定の拠点は変更できません。")
    # SQL Serverでは同じ拠点の保存を直列化し、重複名チェックの競合を防ぐ。
    location = db.scalar(
        select(Location).where(Location.LocationID == current["LocationID"])
        .with_hint(Location, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if location is None or location.DeleteFlag:
        raise HTTPException(422, "有効な拠点を指定してください。")
    # 時間単位は拠点設定に固定する。新規の未指定だけ補い、異なる指定は受け付けない。
    if original is None and "TimeUnit" not in values:
        current["TimeUnit"] = location.LocationTimeUnit
        values["TimeUnit"] = location.LocationTimeUnit
    if current["TimeUnit"] != location.LocationTimeUnit:
        raise HTTPException(422, "時間単位はロケーションの計算時間の単位と一致させてください。")
    name = current["CalculationSettingName"]
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise HTTPException(422, "設定名は1～100文字で入力してください。")
    if current["TimeUnit"] not in TIME_UNITS:
        raise HTTPException(422, "時間単位はMINUTEまたはDAYを指定してください。")
    if original is None and "DeadLineConstraintType" not in values:
        values["DeadLineConstraintType"] = "SOFT"
    if current["DeadLineConstraintType"] not in DEADLINE_CONSTRAINT_TYPES:
        raise HTTPException(422, "納期遅れの制約区分はHARDまたはSOFTを指定してください。")
    # 計算時間上限（分）はNULL不可（未送信の新規登録時は既定の1分で補完する）。
    if original is None and "CalculationTime" not in values:
        values["CalculationTime"] = MIN_CALCULATION_TIME_MINUTES
    calculation_time = current["CalculationTime"]
    if (
        type(calculation_time) is not int
        or not MIN_CALCULATION_TIME_MINUTES <= calculation_time <= MAX_CALCULATION_TIME_MINUTES
    ):
        raise HTTPException(
            422,
            f"計算時間上限は{MIN_CALCULATION_TIME_MINUTES}～{MAX_CALCULATION_TIME_MINUTES}分の整数で指定してください。",
        )
    # 工程を固める対象範囲はNULL不可（未送信の新規登録時は0で補完する）。
    if original is None and "GroupingRangeDays" not in values:
        values["GroupingRangeDays"] = 0
    grouping_range_days = current["GroupingRangeDays"]
    if type(grouping_range_days) is not int or not 0 <= grouping_range_days <= 2147483647:
        raise HTTPException(422, "まとめ対象範囲（稼働日）は0～2147483647の整数で指定してください。")
    # 分単位計算ではまとめ機能を使用しないため、常に0へ揃える。
    if current["TimeUnit"] != "DAY":
        values["GroupingRangeDays"] = 0
    # 各重みカラムはNULL（未指定）または0～2147483647の整数のみ許可する。
    for col in WEIGHT_COLUMNS:
        weight = current[col]
        if weight is not None and (type(weight) is not int or not 0 <= weight <= 2147483647):
            raise HTTPException(422, "評価の重みは空欄または0～2147483647の整数で指定してください。")
    # 同じ名称の選択肢を作らず、計画作成時に設定を識別できるようにする。
    duplicate = db.scalar(select(CalculationSetting.CalculationSettingID).where(
        CalculationSetting.LocationID == location.LocationID,
        CalculationSetting.CalculationSettingName == name.strip(),
    ))
    if duplicate is not None and (original is None or duplicate != original.CalculationSettingID):
        raise HTTPException(409, "同じ拠点で設定名が登録済みです。別の名称を入力してください。")
    # APIの既存形式を維持し、送られた項目だけを更新する。
    values["CalculationSettingName"] = name.strip()
    if original is None:
        original = CalculationSetting(**values, CreatedBy=user)
        db.add(original)
    else:
        for key, value in values.items():
            setattr(original, key, value)
        original.UpdatedBy = user
    return original
