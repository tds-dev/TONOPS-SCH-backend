"""計画比較・ボードのタスクを識別する表示用の情報を取得する。"""
from collections.abc import Iterable
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import chunks
from app.models.masters import Product
from app.models.transactions import Order, Task


class TaskDisplay(TypedDict):
    """タスクのWBS番号・工程名と、オーダーに設定された製品名。"""

    wbsNumber: str | None
    taskName: str
    productName: str | None


def load_task_display(db: Session, task_ids: Iterable[int | None]) -> dict[int, TaskDisplay]:
    """タスクの情報を一括取得し、製品が未設定のタスクも表示対象に含める。"""
    return {
        task_id: {"wbsNumber": wbs, "taskName": process_name, "productName": product_name}
        for ids in chunks({task_id for task_id in task_ids if task_id is not None})
        for task_id, wbs, process_name, product_name in db.execute(
            select(Task.TaskID, Order.WBSNumber, Task.TaskName, Product.ProductName)
            .select_from(Task)
            .join(Order, Order.OrderID == Task.OrderID)
            .outerjoin(Product, Product.ProductID == Order.ProductID)
            .where(Task.TaskID.in_(ids))
        )
    }
