"""日単位計画とオーダー詳細で、同じ製品×工程区分の設備候補を参照する。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import chunks
from app.models.masters import ProductProcessGroupResource


# SQL Serverのパラメーター上限を避け、候補の登録順を保って製品・区分別に取得する。
def load_process_group_resources(
    db: Session, product_ids: set[int]
) -> dict[tuple[int, int], list[ProductProcessGroupResource]]:
    result: dict[tuple[int, int], list[ProductProcessGroupResource]] = {}
    for batch in chunks(product_ids):
        for candidate in db.scalars(select(ProductProcessGroupResource).where(
            ProductProcessGroupResource.ProductID.in_(batch),
        ).order_by(ProductProcessGroupResource.ProductProcessGroupResourceID)):
            result.setdefault((candidate.ProductID, candidate.ProcessGroupID), []).append(candidate)
    return result
