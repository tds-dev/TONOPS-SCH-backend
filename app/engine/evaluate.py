"""旧パス互換モジュール（実体は app.engine.minute.evaluate へ移動済み）。"""
from app.engine.minute.evaluate import SAssignment, Violation, check_schedule, compute_kpis, order_finishes

__all__ = ["SAssignment", "Violation", "check_schedule", "compute_kpis", "order_finishes"]
