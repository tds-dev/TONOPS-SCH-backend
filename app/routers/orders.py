"""オーダー・タスクの管理と、製品マスタから組み立てる設備候補・前後関係の参照API。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.models.transactions import Order, Task
from app.routers.crud import crud_router
from app.routers.deps import current_user
from app.schemas.base import ApiModel, schemas_for
from app.schemas.orders import OrderCreate, OrderRead, OrderUpdate
from app.services.order_service import delete_manual_task, generate_tasks, task_delete_blocks, write_task
from app.services.order_worker_service import write_order
from app.services.task_conditions import build_task_conditions

# 保存済みタスクをAPIへ返す型。
TaskRead, _, _ = schemas_for(Task)


# 製品工程の候補を、オーダー数量で計算して返す読取専用の項目。
class OptionRead(ApiModel):
    # 表示用の候補IDは、参照した工程または工程区分の設備候補の識別番号。
    option_id: int
    resource_id: int | None
    resource_group_id: int | None
    # 所要時間は固定準備を含み、準備時間はその内訳として返す。
    duration_min: int
    setup_minutes: int


# 製品工程の順序と待ち時間から組み立てる、保存しない前後関係。
class DependencyRead(ApiModel):
    # 表示用の識別値として後続タスクIDを返す。DBの行IDではない。
    dependency_id: int
    predecessor_task_id: int
    successor_task_id: int
    # 工程マスタからは「前工程の終了後に次工程を開始する」関係だけを作る。最大待ち時間の未指定は上限なし。
    dependency_type: str
    lag_min: int
    max_lag_min: int | None


# タスクに実行できる設備候補を含めて返す。
class TaskWithOptions(TaskRead):  # type: ignore[misc, valid-type]
    # 手動タスクの削除が制限される場合だけ理由を編集画面へ返す。
    delete_block_reason: str | None = None
    # 手動タスクは工程の所要時間を持たない。
    duration_min: int | None = None
    setup_minutes: int | None = None
    # 保存列に加え、現在のマスタから得た設備候補を返す。
    options: list[OptionRead] = []  # type: ignore[valid-type]


# 生成直後と詳細取得で、同じ計算方法・応答形式を使う。
def tasks_with_options(db: Session, tasks: list[Task]) -> list[TaskWithOptions]:
    # タスク本体の保存情報と、保存しない設備候補を結合する。
    conditions = build_task_conditions(db, tasks)
    # 設備未登録の工程も、候補とは独立した作業時間を返す。
    # この詳細APIは常に1オーダー分のタスクを扱う。
    blocked = task_delete_blocks(db, tasks[0].OrderID) if any(t.ProductProcessID is None for t in tasks) else {}
    result: list[TaskWithOptions] = []
    for task in tasks:
        timing = conditions.timings.get(task.TaskID)
        result.append(TaskWithOptions(
            **TaskRead.model_validate(task).model_dump(),
            duration_min=timing.duration_min if timing is not None else None,
            setup_minutes=timing.setup_minutes if timing is not None else None,
            options=conditions.options[task.TaskID],
            delete_block_reason=blocked.get(task.TaskID),
        ))
    return result


# タスク生成と詳細取得をまとめる追加API。
order_extra = APIRouter(prefix="/orders", tags=["Orders"])


@order_extra.post("/{order_id}/generate-tasks", response_model=list[TaskWithOptions])
def post_generate_tasks(
    order_id: int,
    db: Session = Depends(get_db),
    user: str = Depends(current_user),
):
    """初回のみタスクを保存し、設備候補は現在の製品マスタから計算して返す。"""
    # 削除済みのオーダーから新たなタスクを作らない。
    order = db.get(Order, order_id)
    if order is None or order.DeleteFlag:
        raise HTTPException(404, f"Order {order_id} not found")
    return tasks_with_options(db, generate_tasks(db, order, user))


@order_extra.get("/{order_id}/tasks", response_model=list[TaskWithOptions])
def get_order_tasks(order_id: int, db: Session = Depends(get_db)):
    """タスク本体と、製品マスタから求めた現在の設備候補を返す。"""
    # 手動タスクの挿入や移動を反映した表示順で返す。
    tasks = db.scalars(select(Task).where(Task.OrderID == order_id).order_by(Task.Sequence, Task.TaskID)).all()
    return tasks_with_options(db, tasks)


@order_extra.get("/{order_id}/dependencies", response_model=list[DependencyRead])
def get_order_dependencies(order_id: int, db: Session = Depends(get_db)):
    """指定オーダーの前後関係を現在の製品工程順と待ち時間から組み立てる。"""
    # タスクIDを維持し、マスタの並べ替え・待ち時間の編集をそのまま反映する。
    tasks = db.scalars(select(Task).where(Task.OrderID == order_id)).all()
    return build_task_conditions(db, tasks).dependencies


# オーダー本体と複数の担当者を一括保存し、タスクの登録と部分更新にも専用の検証を適用する。
routers = [
    order_extra,  # /orders/{id}/tasks が隠れないよう先に登録する
    crud_router(
        Order, "/orders", "Orders", order_by="DeadLine", write_handler=write_order,
        schema_types=(OrderRead, OrderCreate, OrderUpdate),
    ),
    crud_router(
        Task, "/tasks", "Orders", order_by="Sequence",
        write_handler=write_task, delete_handler=delete_manual_task,
    ),
]
