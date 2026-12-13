"""Public entry points of the AI engine (kept for backwards-compatible imports)."""

from .classifier import LABELS, ComplaintClassifier
from .triage import CATEGORY_DEPARTMENT, record_staff_decision, rule_priority, run_triage

__all__ = [
    "CATEGORY_DEPARTMENT",
    "LABELS",
    "ComplaintClassifier",
    "record_staff_decision",
    "rule_priority",
    "run_triage",
]
