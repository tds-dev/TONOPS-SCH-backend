"""旧パス互換モジュール（実体は app.engine.day.evaluate へ移動済み）。"""
from app.engine.day.evaluate import check_day_schedule, compute_day_kpis

__all__ = ["check_day_schedule", "compute_day_kpis"]
