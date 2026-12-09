"""分単位・日単位の CP-SAT ソルバーで共用する結果・進捗・中止監視・優先度計算。"""
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event, Thread
from time import time

from ortools.sat.python import cp_model

from app.core.config import get_settings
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
    # 打ち切り理由・許容差・段階別の時間を、画面と計算ログに引き渡す。
    stop_reason: str = "SEARCH_ENDED"
    relative_gap: float | None = None
    model_seconds: float = 0.0
    solutions: int = 0
    first_solution_seconds: float | None = None


# オーダー優先度（1〜100、1が最優先）を納期遅れ重みの倍率（×10）へ変換する。
def priority_factor(priority: int) -> int:
    """納期遅れの倍率×10: 優先度 1 → 49（4.9倍）、50 → 30、100 → 10。"""
    p = max(1, min(int(priority or 50), 100))
    return 10 + (100 - p) * 10 // 25


# 探索開始と、候補が見つかった時点の件数・評価値・経過時間を通知する。
class _Progress(cp_model.CpSolverSolutionCallback):
    # 通知先と、これまでに見つかった解の件数を保持する。
    def __init__(self, on_progress: Callable[[dict], None] | None):
        super().__init__()
        self.on_progress, self.count = on_progress, 0
        self.first_solution_seconds: float | None = None

    # 解の更新内容を保存する。中止の確認は別の監視処理で行う。
    def on_solution_callback(self) -> None:
        self.count += 1
        elapsed = self.WallTime()
        if self.first_solution_seconds is None:
            self.first_solution_seconds = elapsed
        self.report({
            "solutions": self.count,
            "objective": self.ObjectiveValue(),
            "bound": self.BestObjectiveBound(),
            "wallTime": round(elapsed, 2),
            "firstSolutionSeconds": round(self.first_solution_seconds, 3),
        })

    def report(self, values: dict) -> None:
        """進捗を通知する。通知に失敗しても探索を続ける。"""
        if self.on_progress:
            try:
                self.on_progress(values)
            except Exception:
                logging.getLogger(__name__).exception("計算進捗を通知できませんでした。")


# 計算が終わるまで中止要求を確認し、要求を受けたら停止処理を呼ぶ。
def watch_cancellation(stop_search: Callable[[], None], finished: Event, should_stop: Callable[[], bool]) -> None:
    while not finished.wait(0.2):
        try:
            if should_stop():
                stop_search()
        except Exception:
            # 一時的な読込失敗を記録し、次の監視で中止確認を再試行する。
            logging.getLogger(__name__).exception("計算の中止要求を確認できませんでした。再試行します。")


def solve_model(
    model: cp_model.CpModel,
    workers: int,
    on_progress: Callable[[dict], None] | None,
    should_stop: Callable[[], bool] | None,
    max_time_seconds: float | None = None,
) -> tuple[cp_model.CpSolver, SolveResult]:
    """共通の探索上限・許容差を適用し、割付を取り出す前に終了理由と探索情報をまとめる。"""
    settings = get_settings()
    # 計算設定マスタの探索時間上限（秒）が指定されていれば優先し、未指定時のみ環境設定の既定値を使う。
    time_limit = (
        float(max_time_seconds)
        if max_time_seconds is not None and max_time_seconds > 0
        else settings.solver_max_time_seconds
    )
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = workers
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.relative_gap_limit = settings.solver_relative_gap_limit
    result = SolveResult("UNKNOWN", None, None, 0.0, [], [], search_workers=workers)
    if should_stop and should_stop():
        result.stop_reason = "CANCELLED"
        return solver, result

    finished = Event()
    cancelled = Event()

    # ユーザーの中止を記録してから探索を止め、時間上限による終了と区別する。
    def stop_search() -> None:
        cancelled.set()
        solver.StopSearch()

    watcher = (
        Thread(target=watch_cancellation, args=(stop_search, finished, should_stop), daemon=True)
        if should_stop else None
    )
    if watcher:
        watcher.start()
    progress = _Progress(on_progress)
    progress.report({"phase": "SEARCHING", "searchStartedAtEpochSeconds": time()})
    try:
        status = solver.Solve(model, progress)
    finally:
        finished.set()
        if watcher:
            watcher.join()

    result.status = solver.StatusName(status)
    result.wall_time = solver.WallTime()
    result.solutions = progress.count
    result.first_solution_seconds = progress.first_solution_seconds
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        result.objective = solver.ObjectiveValue()
        result.bound = solver.BestObjectiveBound()
        result.relative_gap = abs(result.objective - result.bound) / max(1.0, abs(result.objective))

    if cancelled.is_set():
        result.stop_reason = "CANCELLED"
    elif status == cp_model.OPTIMAL:
        # CP-SATは許容差に達した場合もOPTIMALを返す。整数の評価式では下限を切り上げて厳密な最適性を判定する。
        result.stop_reason = (
            "GAP_LIMIT"
            if result.objective is not None and result.bound is not None and result.objective - result.bound >= 1.0
            else "OPTIMAL"
        )
    elif status in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID):
        result.stop_reason = result.status
    else:
        # CP-SATの上限判定と報告時間には小さな計測差が生じるため、上限付近の終了を時間切れとして扱う。
        tolerance = min(0.05, time_limit * 0.02)
        if result.wall_time >= time_limit - tolerance:
            result.stop_reason = "TIME_LIMIT"
    return solver, result
