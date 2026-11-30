"""製品工程・作業者の追加時に、同じ拠点の未登録担当リンクだけを作成する共通処理。"""
from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.models.masters import Product, ProductProcess, Worker, WorkerProcessGroupSkillMap, WorkerSkillMap


# 双方向の追加処理で、重複確認・担当不可の初期値・一括保存を共用する。
def _add_missing_skill_maps(db: Session, worker_ids: list[int], process_ids: list[int]) -> list[WorkerSkillMap]:
    if not worker_ids or not process_ids:
        return []
    # 登録済みの組合せを把握し、担当可否・日上限・備考を上書きしない。
    existing = set(db.execute(select(WorkerSkillMap.WorkerID, WorkerSkillMap.ProductProcessID).where(
        WorkerSkillMap.WorkerID.in_(worker_ids), WorkerSkillMap.ProductProcessID.in_(process_ids),
    )))
    # 呼出し元の仮データ登録では、この戻り値へ初期の担当値を設定する。
    added = [WorkerSkillMap(WorkerID=worker_id, ProductProcessID=process_id,
                           CanExecute=False, IsPriority=False, MaxDailyProcessQuantity=None)
             for worker_id in worker_ids for process_id in process_ids if (worker_id, process_id) not in existing]
    db.add_all(added)
    # 次の呼出しでも今回分を検出できるよう、確定せず保存内容を反映する。
    db.flush()
    return added


# 日単位計画向けの製品×工程区分スキルマップで、未登録の組合せだけを担当不可で追加する。
def _add_missing_group_skill_maps(
    db: Session, worker_ids: list[int], product_groups: list[tuple[int, int]]
) -> list[WorkerProcessGroupSkillMap]:
    if not worker_ids or not product_groups:
        return []
    unique_pairs = sorted(set(product_groups))
    product_ids = sorted({pid for pid, _ in unique_pairs})
    group_ids = sorted({gid for _, gid in unique_pairs})
    existing = set(db.execute(
        select(
            WorkerProcessGroupSkillMap.WorkerID,
            WorkerProcessGroupSkillMap.ProductID,
            WorkerProcessGroupSkillMap.ProcessGroupID,
        ).where(
            WorkerProcessGroupSkillMap.WorkerID.in_(worker_ids),
            WorkerProcessGroupSkillMap.ProductID.in_(product_ids),
            WorkerProcessGroupSkillMap.ProcessGroupID.in_(group_ids),
        )
    ))
    added = [
        WorkerProcessGroupSkillMap(
            WorkerID=worker_id, ProductID=product_id, ProcessGroupID=group_id, CanExecute=False, IsPriority=False,
        )
        for worker_id in worker_ids
        for product_id, group_id in unique_pairs
        if (worker_id, product_id, group_id) not in existing
    ]
    db.add_all(added)
    db.flush()
    return added


# 工程に工程区分がある場合、同じ拠点の作業者との製品×工程区分スキルマップを補完する。
def add_worker_group_skill_maps(db: Session, process: ProductProcess) -> list[WorkerProcessGroupSkillMap]:
    if process.ProcessGroupID is None:
        return []
    db.flush()
    product = db.get(Product, process.ProductID)
    if product is None or product.DeleteFlag:
        return []
    worker_ids = list(db.scalars(
        select(Worker.WorkerID).where(Worker.LocationID == product.LocationID, Worker.DeleteFlag == false())
        .order_by(Worker.WorkerID)
    ))
    return _add_missing_group_skill_maps(db, worker_ids, [(process.ProductID, process.ProcessGroupID)])


# 工程の追加時に、同じ拠点の作業者との不足する担当関係を作る。
def add_worker_skill_maps(db: Session, process: ProductProcess) -> list[WorkerSkillMap]:
    # 自動採番された工程IDを、リンクの参照先として確定する。
    db.flush()
    # 工程の製品から、作業者を抽出する所属拠点を取得する。
    product = db.get(Product, process.ProductID)
    if product is None or product.DeleteFlag:
        raise HTTPException(422, "作業者工程リンクには有効な製品の工程を指定してください。")
    # 同じ拠点で削除されていない作業者だけを、新しい工程の候補として登録する。
    worker_ids = list(db.scalars(
        select(Worker.WorkerID).where(Worker.LocationID == product.LocationID, Worker.DeleteFlag == false())
        .order_by(Worker.WorkerID)
    ))
    # 日単位用の製品×工程区分スキルマップも同時に補完する。
    if process.ProcessGroupID is not None:
        _add_missing_group_skill_maps(db, worker_ids, [(process.ProductID, process.ProcessGroupID)])
    return _add_missing_skill_maps(db, worker_ids, [process.ProductProcessID])


# 作業者の追加時に、同じ拠点の全製品工程および製品×工程区分との担当関係を担当不可で作る。
def add_process_skill_maps(db: Session, worker: Worker) -> list[WorkerSkillMap]:
    # 新規作業者の自動採番IDを担当関係から参照できるようにする。
    db.flush()
    # 削除済み作業者には新しい担当関係を作らない。
    if worker.DeleteFlag:
        return []
    # 削除されていない同じ拠点の製品に属する工程だけを対象とする。
    rows = list(db.execute(select(
        ProductProcess.ProductProcessID, ProductProcess.ProductID, ProductProcess.ProcessGroupID,
    ).join(
        Product, Product.ProductID == ProductProcess.ProductID,
    ).where(Product.LocationID == worker.LocationID, Product.DeleteFlag == false())
      .order_by(ProductProcess.ProductProcessID)))
    process_ids = [row[0] for row in rows]
    product_groups = [(row[1], row[2]) for row in rows if row[2] is not None]
    _add_missing_group_skill_maps(db, [worker.WorkerID], product_groups)
    return _add_missing_skill_maps(db, [worker.WorkerID], process_ids)
