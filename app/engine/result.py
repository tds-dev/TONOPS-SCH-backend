"""旧パス互換モジュール（実体は app.engine.common.result と app.engine.minute.format へ移動済み）。"""
from app.engine.common.result import SAssignment, Violation
from app.engine.minute.format import fmt, fmt_duration

__all__ = ["SAssignment", "Violation", "fmt", "fmt_duration"]
