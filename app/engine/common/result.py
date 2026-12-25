"""分単位・日単位の計算エンジンで共用する結果型（純粋 Python）。"""
from dataclasses import dataclass


@dataclass
class SAssignment:
    """1タスクの割付結果（分単位では設備・分、日単位では作業者・設備・稼働日番号を保持）。"""

    task_id: int
    resource_id: int | None
    start: int  # 計画期間開始からの分（分モード）または稼働日番号（日モード）
    end: int
    setup: int = 0  # `start` の直前に置く順序依存の段取り時間
    locked: bool = False
    # 同じ日時・設備を共有する全担当者。分単位の設備割付では空。
    worker_ids: tuple[int, ...] = ()


@dataclass
class Violation:
    """制約違反（HARD: 必須違反、SOFT: 納期遅れ等の推奨違反、INFO: 通知）。"""

    severity: str  # HARD / SOFT / INFO
    code: str
    message: str
    task_id: int | None = None
    penalty: float | None = None
