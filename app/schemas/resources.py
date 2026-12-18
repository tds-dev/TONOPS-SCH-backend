"""リソース本体の自動生成スキーマに、複数担当作業者の入出力を追加する。"""
from typing import Annotated

from pydantic import ConfigDict, Field

from app.models.masters import Resource
from app.schemas.base import schemas_for

# DB列の型・必須項目を共通処理から引き継ぎ、担当作業者ID一覧だけを追加する。
BaseRead, BaseCreate, BaseUpdate = schemas_for(Resource)
# boolや小数・文字列を作業者IDとして受け付けず、正の整数だけを許可する。
WorkerId = Annotated[int, Field(strict=True, gt=0)]


class ResourceRead(BaseRead):  # type: ignore[misc, valid-type]
    """中間テーブルの担当作業者IDを、リソース本体とまとめて返す。"""

    worker_ids: list[int] = Field(default_factory=list)


class ResourceCreate(BaseCreate):  # type: ignore[misc, valid-type]
    """未指定は空配列（作業者制限なし）。未対応項目は入力エラーにする。"""

    model_config = ConfigDict(extra="forbid")
    worker_ids: list[WorkerId] = Field(default_factory=list)


class ResourceUpdate(BaseUpdate):  # type: ignore[misc, valid-type]
    """未送信なら既存紐づけを維持し、空配列を送信したときだけ全解除する。"""

    model_config = ConfigDict(extra="forbid")
    worker_ids: list[WorkerId] = Field(default_factory=list)
