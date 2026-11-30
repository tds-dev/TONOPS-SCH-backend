"""旧パス互換モジュール（実体は app.engine.minute.edit へ移動済み）。"""
from app.engine.minute.edit import Change, apply_changes, new_violations, option_duration, recompute_setups

__all__ = ["Change", "apply_changes", "new_violations", "option_duration", "recompute_setups"]
