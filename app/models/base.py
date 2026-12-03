"""全テーブル共通の列（監査列、論理削除）。"""
from sqlalchemy import Boolean, Column
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement

from app.core.timeutil import jst_now
from app.models.types import DateTime, String


class AuditMixin:
    """CreatedAt / CreatedBy / UpdatedAt / UpdatedBy（工程くんと同じ）。"""

    CreatedAt = Column(DateTime, nullable=False, default=jst_now)
    CreatedBy = Column(String(254), nullable=True)
    UpdatedAt = Column(DateTime, nullable=True, onupdate=jst_now)
    UpdatedBy = Column(String(254), nullable=True)


# 行を物理削除せず、一覧や計算の対象外にする削除フラグ。
class SoftDeleteMixin:
    DeleteFlag = Column(Boolean, nullable=False, default=False)


# APIの登録・更新入力から除外する、アプリが管理する履歴列。
AUDIT_COLUMNS = {"CreatedAt", "CreatedBy", "UpdatedAt", "UpdatedBy"}


# CHECK (col IN (...)) 制約を方言別（SQL Serverの日本語N'...'対応）に出力する要素。
class _InCheck(ColumnElement[bool]):
    type = Boolean()

    def __init__(self, column: str, values: list[str], nullable: bool = False) -> None:
        self.column = column
        self.values = values
        self.nullable = nullable


# SQLite等の標準方言向けにCHECK制約を組み立てる。
@compiles(_InCheck)
def _compile_in_check(element: _InCheck, compiler, **kw) -> str:
    quoted = ",".join(f"'{v}'" for v in element.values)
    expr = f"{element.column} IN ({quoted})"
    return f"{element.column} IS NULL OR {expr}" if element.nullable else expr


# SQL Server向けに日本語リテラルへNプレフィックスを付けてCHECK制約を組み立てる。
@compiles(_InCheck, "mssql")
def _compile_in_check_mssql(element: _InCheck, compiler, **kw) -> str:
    prefix = "N" if any(not v.isascii() for v in element.values) else ""
    quoted = ",".join(f"{prefix}'{v}'" for v in element.values)
    expr = f"{element.column} IN ({quoted})"
    return f"{element.column} IS NULL OR {expr}" if element.nullable else expr


def in_check(column: str, values: list[str], *, nullable: bool = False) -> ColumnElement[bool]:
    """CHECK (col IN (...)) 制約式。日本語値を含む場合はSQL Server向けにN'...'を付ける。"""
    return _InCheck(column, values, nullable=nullable)
