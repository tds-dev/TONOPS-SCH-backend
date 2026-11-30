"""旧パス互換モジュール（実体は app.engine.common.compare へ移動済み）。"""
from app.engine.common.compare import KPI_META, KpiDelta, Slot, SlotChange, assignment_diff, kpi_deltas

__all__ = ["KPI_META", "KpiDelta", "Slot", "SlotChange", "assignment_diff", "kpi_deltas"]
