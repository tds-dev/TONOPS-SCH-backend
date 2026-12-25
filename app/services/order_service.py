"""オーダーをスケジュール可能なタスクに変換する。

`generate_tasks` はオーダーの製品に直接登録された工程をT_Tasksへ展開する。
設備候補・所要時間・工程間の待ち時間は、保存せず利用時に製品マスタから組み立てる。
タスクは作業名・表示順・生成元工程・必要な役割と担当者数を保存し、段取り替えは工程IDで判定する。
"""
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.orm import Session

from app.engine.solve import refresh_day_plan_evaluation
from app.models.masters import Product, ProductProcess
from app.models.transactions import (
    RUN_STATUS_RUNNING, Order, Plan, PlanAssignment, PlanKpi, PlanViolation, SolverRun, Task, WorkActual,
)
from app.services.plan_validation import affected_day_draft_plans, lock_plan_location
from app.services.product_validation import _integer, validate_worker_role


# オーダーと同じ拠点の有効な製品から、工程を実行順で取得する。
def resolve_product_processes(db: Session, order: Order, *, required: bool) -> list[ProductProcess]:
    """保存時は製品・工程の未設定を許可し、手動生成時は不足項目を案内する。"""
    # タスク生成の対象製品。未指定や削除済みでは新しいタスクを作らない。
    product = db.get(Product, order.ProductID) if order.ProductID is not None else None
    if product is None or product.DeleteFlag or product.LocationID != order.LocationID:
        if not required:
            return []
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "タスク生成には同じ拠点の有効な製品を指定してください。")
    # 工程番号で並べた製品固有の工程。製品に工程がない場合は登録を案内する。
    processes = db.scalars(select(ProductProcess).where(
        ProductProcess.ProductID == product.ProductID,
    ).order_by(ProductProcess.SequenceNumber)).all()
    if required and not processes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "この製品には工程が登録されていません。製品・工程画面で工程を登録してください。")
    return list(processes)


# 製品工程の一覧から、オーダー固有のタスクを順番通りに作成する。
def _create_tasks_for_processes(
    db: Session, order: Order, processes: list[ProductProcess], user: str, reserved: set[int]
) -> list[Task]:
    tasks: list[Task] = []
    # 製品を変更しても、オーダーに直接追加したタスクの表示順を維持する。
    seq = 0
    for process in processes:
        seq += 1
        while seq in reserved:
            seq += 1
        # この工程に対応するオーダー固有のタスク。
        task = Task(
            OrderID=order.OrderID,
            ProductProcessID=process.ProductProcessID,
            # 工程の役割と人数は生成時点で複写し、後日のマスタ変更を既存タスクへ波及させない。
            RequiredWorkerRoleID=process.DefaultWorkerRoleID,
            RequiredWorkerCount=process.DefaultWorkerCount,
            TaskName=process.ProcessName,
            Sequence=seq,
            CreatedBy=user,
        )
        db.add(task)
        tasks.append(task)
    db.flush()
    return tasks


def _add_process_tasks(db: Session, order: Order, user: str, *, on_save: bool) -> list[Task]:
    """製品変更時だけ旧工程を外す。どの経路でも工程に属さない手動タスクは残す。"""
    reserved: set[int] = set()
    existing = db.scalars(select(Task).where(Task.OrderID == order.OrderID)).all()
    for task in existing:
        if task.ProductProcessID is None:
            reserved.add(task.Sequence)
        elif on_save:
            # 呼出し元が割付・実績のあるオーダーの製品変更を拒否した後に実行する。
            db.delete(task)
        else:
            raise HTTPException(status.HTTP_409_CONFLICT, "このオーダーには既に工程から生成したタスクがあります。")
    db.flush()
    processes = resolve_product_processes(db, order, required=not on_save)
    return _create_tasks_for_processes(db, order, processes, user, reserved)


def sync_order_tasks(db: Session, order: Order, user: str) -> list[Task]:
    """新規登録・製品変更時はオーダーと同時に確定する。"""
    return _add_process_tasks(db, order, user, on_save=True)


def generate_tasks(db: Session, order: Order, user: str) -> list[Task]:
    """手動操作とデモ登録は工程からの初回生成だけを許可する。"""
    tasks = _add_process_tasks(db, order, user, on_save=False)
    db.commit()
    for task in tasks:
        db.refresh(task)
    return tasks


def _task_order(db: Session, order_id: int, original: Task | None) -> Order:
    """同じオーダーへの同時操作を直列化し、順番を決める前に対象の存在を確認する。"""
    order = db.scalar(select(Order).where(Order.OrderID == order_id)
                      .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql"))
    if order is None or order.DeleteFlag:
        raise HTTPException(404, "登録先のオーダーが見つかりません。")
    if original is not None:
        current = db.scalar(select(Task).where(Task.TaskID == original.TaskID, Task.OrderID == order_id)
                            .execution_options(populate_existing=True))
        if current is None:
            raise HTTPException(404, "対象のタスクは削除されています。再読み込みしてください。")
    return order


def _shift_task_numbers(
    db: Session, order_id: int, user: str, *, before: int | None = None, after: int | None = None,
) -> None:
    """追加・移動・削除で影響する連続部分だけをずらす。工程マスタの順番は変更しない。"""
    if before == after:
        return
    # 削除時は直後の行から詰める。移動時は移動先から元の空き位置に向かってずらす。
    if after is None:
        # INT型の最大値には後続のタスクが存在しない。
        if before is None or before == 2147483647:
            return
        position, step = before + 1, -1
    else:
        position = after
        step = 1 if before is None or after < before else -1
    ascending = step == 1 or after is None
    seq = Task.Sequence
    stmt = select(Task).where(Task.OrderID == order_id, seq >= position if ascending else seq <= position)
    if before is not None and after is not None:
        stmt = stmt.where(seq < before if ascending else seq > before)
    rows = db.scalars(stmt.order_by(seq if ascending else seq.desc(), Task.TaskID)
                      .execution_options(populate_existing=True)).all()
    for other in rows:
        if other.Sequence != position:
            break
        _integer(position + step, "順番", 1)
        other.Sequence = position + step
        other.UpdatedBy = user
        position += 1 if ascending else -1


def task_delete_blocks(db: Session, order_id: int) -> dict[int, str]:
    """一覧表示と削除直前で同じ参照条件を使い、タスクごとの問い合わせを避ける。"""
    assigned = select(PlanAssignment.AssignmentID).where(PlanAssignment.TaskID == Task.TaskID).exists()
    actual = select(WorkActual.WorkActualID).where(WorkActual.TaskID == Task.TaskID).exists()
    historical = select(PlanViolation.ViolationID).join(Plan, Plan.PlanID == PlanViolation.PlanID).where(
        PlanViolation.TaskID == Task.TaskID, Plan.Status != "DRAFT",
    ).exists()
    reason = case(
        (actual, "作業実績が登録されているため削除できません。"),
        (assigned, "計画に割付済みのため削除できません。"),
        (historical, "下書き以外の計画の課題に残っているため削除できません。"),
    )
    rows = db.execute(select(Task.TaskID, reason).where(Task.OrderID == order_id, Task.ProductProcessID.is_(None)))
    return {task_id: message for task_id, message in rows if message}


def delete_manual_task(db: Session, original: Task, user: str) -> None:
    """対象の手動タスクと下書きの未割付課題を、表示順・件数の調整と一緒に削除する。"""
    location_id = db.scalar(select(Order.LocationID).where(Order.OrderID == original.OrderID))
    if location_id is None:
        raise HTTPException(404, "オーダーが見つかりません。")
    lock_plan_location(db, location_id)
    order = _task_order(db, original.OrderID, original)
    if original.ProductProcessID is not None:
        raise HTTPException(409, "工程から生成したタスクは個別に削除できません。")
    reason = task_delete_blocks(db, order.OrderID).get(original.TaskID)
    if reason:
        raise HTTPException(409, reason)
    running = db.scalar(select(SolverRun.RunID).join(Plan, Plan.PlanID == SolverRun.PlanID).where(
        Plan.LocationID == location_id, SolverRun.Status == RUN_STATUS_RUNNING,
    ).limit(1))
    if running is not None:
        raise HTTPException(409, "この拠点の計画を計算中です。計算後に再度削除してください。")

    # 割付のないタスクに紐づく下書きの課題だけを対象とし、計画ごとに未割付件数を1件減らす。
    drafts = select(Plan.PlanID).where(Plan.Status == "DRAFT", Plan.LocationID == location_id)
    issues = (PlanViolation.TaskID == original.TaskID, PlanViolation.PlanID.in_(drafts))
    db.execute(update(PlanKpi).where(
        PlanKpi.PlanID.in_(select(PlanViolation.PlanID).where(*issues)),
        PlanKpi.KpiKey.in_(("未割付タスク", "unscheduled_tasks")), PlanKpi.KpiValue > 0,
    ).values(KpiValue=PlanKpi.KpiValue - 1).execution_options(synchronize_session=False))
    db.execute(delete(PlanViolation).where(*issues).execution_options(synchronize_session=False))
    _shift_task_numbers(db, order.OrderID, user, before=original.Sequence)
    db.delete(original)


def write_task(db: Session, original: Task | None, values: dict[str, Any], user: str) -> Task:
    """手動追加と部分更新を共通の保存処理で扱い、役割の未送信と明示的な解除を区別する。"""
    order_id = values.get("OrderID", original.OrderID if original is not None else None)
    if original is not None and order_id != original.OrderID:
        raise HTTPException(422, "タスクの所属オーダーは変更できません。")
    # 既存タスクの人数更新は、計画の保存と同様に拠点→オーダーの順でロックする。
    if original is not None and "RequiredWorkerCount" in values:
        location_id = db.scalar(select(Order.LocationID).where(Order.OrderID == order_id))
        if location_id is not None:
            lock_plan_location(db, location_id)
    order = _task_order(db, order_id, original)
    if original is not None:
        # 工程との紐付けを後から外して手動タスクに変更する操作を防ぐ。
        if values.get("ProductProcessID", original.ProductProcessID) != original.ProductProcessID:
            raise HTTPException(422, "タスクの生成元工程は変更できません。")
        if original.ProductProcessID is not None and any(
            key not in {"RequiredWorkerRoleID", "RequiredWorkerCount"} and value != getattr(original, key)
            for key, value in values.items()
        ):
            raise HTTPException(409, "工程から生成したタスクは役割と必要担当者数のみ変更できます。")

    if original is None or "TaskName" in values:
        name = (values.get("TaskName") or "").strip()
        if not name or len(name) > 200:
            raise HTTPException(422, "タスク名は1～200文字で入力してください。")
        values["TaskName"] = name

    # 工程付きの新規登録だけ初期値を補い、既存タスクの未指定はそのまま保持する。
    process_id = values.get("ProductProcessID")
    if process_id is not None:
        process = db.get(ProductProcess, process_id)
        if process is None or process.ProductID != order.ProductID:
            raise HTTPException(422, "オーダーの製品に属する工程を指定してください。")
        if original is None:
            values.setdefault("RequiredWorkerRoleID", process.DefaultWorkerRoleID)
            values.setdefault("RequiredWorkerCount", process.DefaultWorkerCount)
    if "RequiredWorkerCount" in values:
        _integer(values["RequiredWorkerCount"], "必要担当者数", 1)
    validate_worker_role(db, order.LocationID, values.get("RequiredWorkerRoleID"))

    # 従来のAPIから順番を省略して登録する場合も、表示順が重ならないよう末尾に追加する。
    if original is None and "Sequence" not in values:
        last = db.scalar(select(func.max(Task.Sequence)).where(Task.OrderID == order_id))
        values["Sequence"] = (last or 0) + 1
    if original is None or "Sequence" in values:
        _integer(values.get("Sequence"), "順番", 1)
        _shift_task_numbers(
            db, order_id, user, before=original.Sequence if original is not None else None, after=values["Sequence"],
        )
    if original is None:
        task = Task(**values, CreatedBy=user)
        db.add(task)
        return task

    # 人数だけ変更した後も、該当する下書きの課題一覧に古い不足人数を残さない。
    plans = []
    if values.get("RequiredWorkerCount", original.RequiredWorkerCount) != original.RequiredWorkerCount:
        plans = affected_day_draft_plans(db, order.LocationID, task_id=original.TaskID)
    for key, value in values.items():
        setattr(original, key, value)
    original.UpdatedBy = user
    if plans:
        db.flush()
        for plan in plans:
            refresh_day_plan_evaluation(db, plan, user)
    return original
