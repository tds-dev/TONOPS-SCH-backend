"""旧パス互換モジュール（実体は app.engine.day.snapshot へ移動済み）。"""
from app.engine.day.snapshot import CALENDAR_BUFFER_DAYS, build_day_problem

__all__ = ["CALENDAR_BUFFER_DAYS", "build_day_problem"]
