"""分単位・日単位の CP-SAT ソルバーで共用する結果・進捗・中止監視・優先度計算。"""
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event

from ortools.sat.python import cp_model

from app.engine.common.result import SAssignment


@dataclass
class SolveResult:
    """ソルバー実行の終了状態・評価値・計算時間・割付一覧を保持する。"""

    status: str  # OPTIMAL / FEASIBLE / INFEASIBLE / MODEL_INVALID / UNKNOWN
    objective: float | None
    bound: float | None
    wall_time: float
    assignments: list[SAssignment]
    notes: list[str]
    # 実行時に確定した基礎重みと探索設定を、レビュー用ログへ引き渡す。
    objective_weights: dict[str, int] = field(default_factory=dict)
    search_workers: int | None = None
    max_changeover_candidates: int | None = None


# オーダー優先度（1〜100、1が最優先）を納期遅れ重みの倍率（×10）へ変換する。
def priority_factor(priority: int) -> int:
    """納期遅れの倍率×10: 優先度 1 → 49（4.9倍）、50 → 30、100 → 10。"""
    p = max(1, min(int(priority or 50), 100))
    return 10 + (100 - p) * 10 // 25


# 新しい解が見つかったときだけ、件数・評価値・経過時間を通知する。
class _Progress(cp_model.CpSolverSolutionCallback):
    # 通知先と、これまでに見つかった解の件数を保持する。
    def __init__(self, on_progress: Callable[[dict], None] | None):
        super().__init__()
        self.on_progress, self.count = on_progress, 0

    # 解の更新内容を保存する。中止の確認は別の監視処理で行う。
    def on_solution_callback(self) -> None:
        self.count += 1
        if self.on_progress:
            try:
                self.on_progress({
                    "solutions": self.count,
                    "objective": self.ObjectiveValue(),
                    "bound": self.BestObjectiveBound(),
                    "wallTime": round(self.WallTime(), 2),
                })
            except Exception:  # 進捗報告の失敗で計算を止めてはならない
                pass


# 計算が終わるまで中止要求を確認し、要求を受けたら停止処理を呼ぶ。
def watch_cancellation(stop_search: Callable[[], None], finished: Event, should_stop: Callable[[], bool]) -> None:
    while not finished.wait(0.2):
        try:
            if should_stop():
                stop_search()
        except Exception:
            # 一時的な読込失敗を記録し、次の監視で中止確認を再試行する。
            logging.getLogger(__name__).exception("計算の中止要求を確認できませんでした。再試行します。")
