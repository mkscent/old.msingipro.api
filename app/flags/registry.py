"""Flags the code knows about, with the values from PRD section 5.

The database is the source of truth; this list seeds it (via a migration that
froze a copy) and is the last-resort fallback when both Redis and Postgres
are unavailable.
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FlagDef:
    key: str
    type: str
    value_type: str
    default: Any
    description: str
    plans: dict[str, Any] = field(default_factory=dict)


ALL_ON = {"free": True, "standard": True, "premium": True}

FLAGS: tuple[FlagDef, ...] = (
    FlagDef("module.students", "entitlement", "bool", False, "Learner and staff records", ALL_ON),
    FlagDef("module.exams", "entitlement", "bool", False, "Exams, mark entry, grading", ALL_ON),
    FlagDef("module.report_cards", "entitlement", "bool", False, "Report cards", ALL_ON),
    FlagDef("module.analysis", "entitlement", "bool", False, "Merit lists and analysis", {"free": False, "standard": True, "premium": True}),
    FlagDef("module.sms", "entitlement", "bool", False, "SMS and notifications", ALL_ON),
    FlagDef("module.fees", "entitlement", "bool", False, "Fees", {"free": False, "standard": False, "premium": True}),
    FlagDef("module.mpesa", "entitlement", "bool", False, "M-Pesa C2B and STK Push", {"free": False, "standard": False, "premium": True}),
    FlagDef("module.kemis_export", "entitlement", "bool", False, "KEMIS and KNEC SBA exports", {"free": False, "standard": True, "premium": True}),
    FlagDef("module.parent_portal", "entitlement", "bool", False, "Parent portal", {"free": False, "standard": True, "premium": True}),
    FlagDef("report_cards.watermark", "config", "bool", False, "Watermark report cards", {"free": True, "standard": False, "premium": False}),
    FlagDef("channel.whatsapp", "release", "bool", False, "WhatsApp utility templates (beta)"),
    FlagDef("limits.max_learners", "config", "int", 100, "Learner limit; null = unlimited", {"free": 100, "standard": 2000, "premium": None}),
    FlagDef("sms.provider.primary", "ops", "string", "africastalking", "Primary SMS aggregator"),
    FlagDef("kill.sms", "ops", "bool", False, "Pause all SMS sending (incident switch); sends resume when off"),
    FlagDef("kill.mpesa_callbacks", "ops", "bool", False, "Reject M-Pesa callbacks (incident switch)"),
)

BY_KEY = {f.key: f for f in FLAGS}


def coded_defaults(plan: str) -> dict[str, Any]:
    return {f.key: f.plans.get(plan, f.default) for f in FLAGS}
