"""旧パス互換モジュール（実体は app.engine.day.solver へ移動済み）。"""
from app.engine.day.solver import DAY_DEFAULT_WEIGHTS, build_day_model, solve_day_problem

__all__ = ["DAY_DEFAULT_WEIGHTS", "build_day_model", "solve_day_problem"]
