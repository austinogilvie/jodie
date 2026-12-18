"""Evaluation set and runner for the contact parser (spec #15, section 10).

``python3 -m tests.evaluation`` prints the report for the current parser.
"""

from .contacts import CONTACTS, FIELDS, EvalContact
from .runner import Report, adapt, evaluate, format_report, parse_current, select_orders

__all__ = [
    "CONTACTS", "FIELDS", "EvalContact", "Report", "adapt", "evaluate",
    "format_report", "parse_current", "select_orders",
]
