"""
The first reader of everything typed to the assistant: everyday questions, then everyday notes.
What neither understands goes on to the command planner and, when it is connected, the AI service.
"""
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.sidecar.services import plain_answers, plain_notes
from backend.sidecar.services.copilot_toolkit import ToolTier
from backend.sidecar.services.guest_profile import office_today


def read_plainly(
    message: str,
    db: Session,
    guest_context: Optional[Dict[str, Any]] = None,
    sanctuary_slug: Optional[str] = None,
    auto_run_low_risk: bool = False,
    admin: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """The same shape of reply as plan_universal_actions, or None."""
    today = office_today()
    answered = plain_answers.answer(message, db, guest_context, sanctuary_slug, today)
    if answered:
        return {
            "handled": True,
            "safety_tier": ToolTier.TIER_A_READ_NAV.value,
            "executed": True,
            "steps": [],
            "response_text": answered.text,
            "followups": answered.followups,
            "form_fill_proposal": None,
        }
    return plain_notes.read_note(message, db, guest_context, sanctuary_slug, admin, today, auto_run_low_risk)
