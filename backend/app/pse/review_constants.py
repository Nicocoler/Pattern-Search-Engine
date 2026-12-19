# -*- coding: utf-8 -*-
"""PSE M2 每日快速反馈常量与状态语义。"""

from __future__ import annotations

VALID_TASK_STATES = frozenset({"pending", "rated", "skipped", "withdrawn"})
VALID_GRADES = frozenset({"perfect", "good", "near", "reject"})
APPROVED_GRADES = frozenset({"perfect", "good"})
VALID_SAMPLE_STATES = frozenset({"active", "inactive", "draft"})
VALID_SAMPLE_ORIGINS = frozenset({"daily", "followup", "manual_history"})
VALID_CLIENTS = frozenset({"web", "desktop"})
VALID_FOLLOWUP_KINDS = frozenset({"once", "continuous"})
VALID_FOLLOWUP_STATES = frozenset({"active", "done", "cancelled"})
VALID_ACTIONS = frozenset({
    "rate",
    "skip",
    "reopen",
    "undo",
    "annotate",
    "schedule",
    "cancel_schedule",
})
