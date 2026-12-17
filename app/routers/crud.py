"""マスタテーブル用の汎用 CRUD ルーター生成。

    router = crud_router(Resource, "/resources", "Resources")

で次のエンドポイントができる:
    GET    /resources?locationId=1&resourceGroupId=2&includeDeleted=false
    GET    /resources/{id}
    POST   /resources
    PATCH  /resources/{id}
    DELETE /resources/{id}      （DeleteFlag 列があれば論理削除）

列名（camelCase）と一致するクエリパラメータは、等価条件の絞り込みに使う。
"""
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import false, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.db import get_db
from app.routers.deps import current_user
from app.schemas.base import ApiModel, python_type, schemas_for, to_camel


# レコードを識別する主キーが一つであることを確認して取得する。
def _pk_column(model: type):
    pks = list(model.__table__.primary_key.columns)
    if len(pks) != 1:
        raise ValueError(f"{model.__name__} needs a single-column primary key for CRUD")
    return pks[0]


# 検索条件の文字列を、対応する列の型へ変換する。
def _parse(value: str, py: Any) -> Any:
    if py is bool:
        return value.lower() in ("1", "true", "yes")
    if py in (int, float):
        # 数値に変換できない検索条件は、処理の異常終了ではなく入力エラーとして返す。
        try:
            return py(value)
        except ValueError:
            raise HTTPException(422, "検索条件の数値が不正です。") from None
    return value


# モデルの項目名から、一覧・取得・追加・更新・削除のAPIを生成する。
def crud_router(
    model: type, prefix: str, tag: str, order_by: str | None = None,
    validate_write: Callable[[Session, Any, dict[str, Any]], None] | None = None,
    write_handler: Callable[[Session, Any, dict[str, Any], str], Any] | None = None,
    delete_handler: Callable[[Session, Any, str], None] | None = None,
    filter_list: Callable[[Any, Request], Any] | None = None,
    schema_types: tuple[type[ApiModel], type[ApiModel], type[ApiModel]] | None = None,
    # 特定拠点専用のマスタで一覧とID指定の参照範囲を揃える。
    scope_condition: ColumnElement[bool] | None = None,
) -> APIRouter:
    # 関連テーブルも一括保存する場合だけ、専用の入出力型を使う。
    Read, Create, Update = schema_types if schema_types is not None else schemas_for(model)
    pk = _pk_column(model)
    # APIのorderId等を、対応するDBの列へ結び付けて検索する。
    columns = {to_camel(attribute.key): attribute.columns[0] for attribute in inspect(model).column_attrs}
    has_delete_flag = "DeleteFlag" in model.__table__.columns
    router = APIRouter(prefix=prefix, tags=[tag])

    # 対象レコードが存在し、論理削除されていないことを確認する。
    def get_or_404(db: Session, obj_id: int):
        if scope_condition is None:
            obj = db.get(model, obj_id)
        else:
            obj = db.scalar(select(model).where(pk == obj_id, scope_condition))
        if obj is None or (has_delete_flag and obj.DeleteFlag):
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} {obj_id} not found")
        return obj

    # 変更を保存し、DB制約違反の場合は保存を取り消して理由を返す。
    def commit(db: Session, action: Callable[[], Any]):
        try:
            # 複数行の入れ替えも含め、途中の保存と最終確定を一つのトランザクションで扱う。
            result = action()
            db.commit()
            return result
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, f"Constraint violation: {exc.orig}") from exc
        except Exception:
            # 検証失敗や途中の例外でも、番号の一時退避を含めて保存前の状態へ戻す。
            db.rollback()
            raise

    # モデルの項目名に一致する検索条件と削除状態で一覧を絞り込む。
    @router.get("", response_model=list[Read])
    def list_records(request: Request, db: Session = Depends(get_db)):
        stmt = select(model)
        if scope_condition is not None:
            stmt = stmt.where(scope_condition)
        params = request.query_params
        for key, value in params.items():
            col = columns.get(key)
            if col is not None:
                stmt = stmt.where(col == _parse(value, python_type(col.type)))
        if has_delete_flag and params.get("includeDeleted", "false").lower() != "true":
            stmt = stmt.where(model.DeleteFlag == false())
        # 直接の列を持たない検索条件は、対象マスタ専用の関連検索へ委ねる。
        if filter_list is not None:
            stmt = filter_list(stmt, request)
        sort_col = model.__table__.columns.get(order_by) if order_by else None
        stmt = stmt.order_by(sort_col if sort_col is not None else pk)
        return db.scalars(stmt).all()

    # 指定したIDのレコードを取得する。
    @router.get("/{obj_id}", response_model=Read)
    def get_record(obj_id: int, db: Session = Depends(get_db)):
        return get_or_404(db, obj_id)

    # 受け取った項目と登録者を使い、新しいレコードを保存する。
    @router.post("", response_model=Read, status_code=status.HTTP_201_CREATED)
    def create_record(body: Create, db: Session = Depends(get_db), user: str = Depends(current_user)):
        # 個別の確認処理があるモデルだけ、保存前に入力を検証する。
        values = body.model_dump(exclude_unset=True)
        # 個別の保存方法が必要なマスタだけ専用処理へ委ねる。
        def create():
            if write_handler is not None:
                return write_handler(db, None, values, user)
            if validate_write is not None:
                validate_write(db, None, values)
            obj = model(**values, CreatedBy=user)
            db.add(obj)
            return obj
        obj = commit(db, create)
        db.refresh(obj)
        return obj

    # 送信された項目だけを更新し、更新者とともに保存する。
    @router.patch("/{obj_id}", response_model=Read)
    def update_record(
        obj_id: int, body: Update, db: Session = Depends(get_db), user: str = Depends(current_user)
    ):
        obj = get_or_404(db, obj_id)
        # 元データを書き換える前に、変更後の値の組合せを確認する。
        values = body.model_dump(exclude_unset=True)
        # 標準の部分更新か、同じ製品の複数工程を更新する処理を選ぶ。
        def update():
            if write_handler is not None:
                return write_handler(db, obj, values, user)
            if validate_write is not None:
                validate_write(db, obj, values)
            for key, value in values.items():
                setattr(obj, key, value)
            obj.UpdatedBy = user
            return obj
        obj = commit(db, update)
        db.refresh(obj)
        return obj

    # 対応モデルに合わせて論理削除またはレコード削除を行う。
    @router.delete("/{obj_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_record(obj_id: int, db: Session = Depends(get_db), user: str = Depends(current_user)):
        obj = get_or_404(db, obj_id)
        # 工程削除後の番号詰めなど、関連行の更新もまとめて確定する。
        def remove():
            if delete_handler is not None:
                delete_handler(db, obj, user)
            elif has_delete_flag:
                obj.DeleteFlag = True
                obj.UpdatedBy = user
            else:
                db.delete(obj)
        commit(db, remove)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
