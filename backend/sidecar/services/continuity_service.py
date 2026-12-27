from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta, timezone

from backend.sidecar.models import StagingIntake


def generate_continuity_milestones(
    intake: StagingIntake,
    departure_date: Optional[datetime] = None
) -> List[Dict[str, Any]]:
    """
    The four follow-up emails after a trip. Each one waits for staff to review it before it is sent.
    They promise nothing: no perks, prices, recordings or health effects.
    """
    base_date = departure_date or datetime.now(timezone.utc)
    first_name = (intake.client_name or "").split()[0] if (intake.client_name or "").strip() else "there"
    place = (intake.sanctuary_slug or "retreat").replace("-", " ").title()
    sign_off = "Warm regards,\n\nKareena Islam\nKAI Wellness Retreats"

    letters = [
        (
            3,
            "Welcome home",
            "A short hello, and a check that nothing was left behind.",
            "We hope you had an easy trip home and are settling back in.\n\n"
            "Did you leave anything behind, or is anything about the trip still open? Reply to this email and we will sort it out.",
        ),
        (
            7,
            "How was your trip?",
            "Asks what the guest liked and what we should change.",
            "You have been home for a week, so we would love to hear how the trip was for you.\n\n"
            "What did you enjoy most? What should we do differently next time? "
            "A few lines are plenty, and we read every reply.",
        ),
        (
            14,
            "Keeping in touch",
            "Invites the guest to share photos or a short review.",
            "If you took photos you are happy to share, we would love to see them.\n\n"
            "If you have a minute, a short review also helps other travelers decide whether the trip is right for them. "
            "Reply with a few sentences and tell us whether we may publish them with your first name.",
        ),
        (
            28,
            "Thinking about your next trip?",
            "Offers help with a next trip, without any promise.",
            "It has been about a month since your trip, and we would be glad to travel with you again.\n\n"
            "If you have a place or a time of year in mind, tell us and we will let you know what we have planned.",
        ),
    ]

    return [
        {
            "day": day,
            "title": f"Day {day}: {theme} ({place})",
            "theme": theme,
            "scheduled_date": (base_date + timedelta(days=day)).strftime("%Y-%m-%d"),
            "delivery_channel": "email",
            "content": f"Dear {first_name},\n\n{body}\n\n{sign_off}",
            "content_preview": preview,
        }
        for day, theme, preview, body in letters
    ]
