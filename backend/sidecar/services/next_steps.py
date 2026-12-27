"""
The "Start here" list on Today: one line for each guest or job, the most pressing first, each with one thing to press.

It only reads. Everything a guest still owes is one line, because it is one email.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy.orm import Session

from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip, StagingIntake
from backend.sidecar.services.guest_links import is_placeholder_email
from backend.sidecar.services.guest_profile import days_until, guest_history
from backend.sidecar.services.milestone_scheduler import NOT_YET_AGREED_STATUSES
from backend.sidecar.services.missing_items import listed, missing_items, trip_window

ASK_DAYS_BEFORE = 60
# After a reminder went out, the guest gets a few days to answer before they come back on the list.
ANSWER_DAYS = 4
INQUIRY_DAYS = 30


def _arrives(days: int) -> str:
    return "Arrives today" if days == 0 else "Arrives tomorrow" if days == 1 else f"Arrives in {days} days"


def _step(kind: str, title: str, why: str, level: int, order: float, **extra: Any) -> Dict[str, Any]:
    return {"kind": kind, "title": title, "why": why, "urgent": level == 0, "_sort": (level, order), **extra}


def _reminders(db: Session, now: datetime) -> Dict[str, str]:
    """Bookings whose reminder is waiting for approval, or went out in the last few days."""
    found: Dict[str, str] = {}
    since = now - timedelta(days=ANSWER_DAYS)
    for draft in db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser", ActionDraft.target_entity_type == "crm_trips"):
        sent = draft.dispatched_at.replace(tzinfo=timezone.utc) if draft.dispatched_at else None
        if draft.status == "pending_review":
            found[draft.target_entity_id] = "waiting"
        elif draft.status in ("approved", "sent") and sent and sent >= since:
            found.setdefault(draft.target_entity_id, "sent")
    return found


def next_steps(
    db: Session,
    trips: Iterable[CRMTrip],
    clients: Dict[str, CRMClient],
    cohort_of: Dict[str, Optional[SanctuaryCohort]],
    payments: List[Dict[str, Any]],
    tasks: Dict[str, List[Dict[str, Any]]],
    drafts_waiting: int,
    today: date,
) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    reminded = _reminders(db, now)
    due_soon = {p["trip_id"]: p for p in payments}

    if drafts_waiting:
        steps.append(_step(
            "approve", f"Read and approve {drafts_waiting} {'message' if drafts_waiting == 1 else 'messages'}",
            "Nothing goes out until you do", 1, 0,
        ))

    for intake in db.query(StagingIntake).filter(StagingIntake.status == "PENDING_APPROVAL"):
        waited = days_until(today, intake.created_at.date()) if intake.created_at else 0
        steps.append(_step(
            "inquiry", f"Answer {intake.client_name}'s booking request",
            "New" if not waited or waited < 1 else f"Waiting {waited} {'day' if waited == 1 else 'days'}", 1, 1 - (waited or 0) / 100,
        ))

    for trip in trips:
        client = clients.get(trip.client_id)
        who = {"client_id": trip.client_id, "trip_id": trip.id, "client_name": trip.client_name}
        status = (trip.status or "").upper()
        if status in NOT_YET_AGREED_STATUSES:
            age = days_until(today, trip.created_at.date()) if trip.created_at else None
            spoke = client and guest_history(client, [trip], today)["last_contacted_at"]
            if age is not None and 1 <= age <= INQUIRY_DAYS and not spoke:
                steps.append(_step("open_guest", f"Follow up with {trip.client_name}", f"Asked about {trip.title} {age} {'day' if age == 1 else 'days'} ago, no contact logged", 2, -age, **who))
            continue

        start, _ = trip_window(trip, cohort_of.get(trip.id))
        days = days_until(start, today)
        payment = due_soon.get(trip.id)
        near = days is not None and 0 <= days <= ASK_DAYS_BEFORE and status != "COMPLETED"
        if not near and not payment:
            continue
        items = missing_items(trip, client, cohort_of.get(trip.id), today)
        # A balance that is not due yet is no reason to write, but it is mentioned when there is another one.
        ask = [i for i in items if i.guest and (near or i.key == "balance")]
        if not payment and all(i.key == "balance" for i in ask):
            ask = []
        late = bool(payment and payment["days_until"] < 0)
        why = f"Payment {-payment['days_until']} {'day' if payment['days_until'] == -1 else 'days'} late" if late else _arrives(days) if near else "Payment due soon"
        level = 0 if late or (near and days <= 7) else 2 if near and days <= 30 else 3
        order = days if days is not None else 999

        if ask and trip.id not in reminded:
            wanted = listed([i.staff for i in ask])
            if is_placeholder_email(trip.client_email):
                steps.append(_step("open_guest", f"Add an email address for {trip.client_name}", f"{why}. Still needed: {wanted}", level, order, **who))
            else:
                steps.append(_step(
                    "ask", f"Ask {trip.client_name} for: {wanted}", why, level, order, **who,
                    sanctuary_slug=trip.sanctuary_slug, ask_for=[i.key for i in ask],
                ))
        if near and any(i.key == "medical" for i in items):
            steps.append(_step("open_guest", f"Review {trip.client_name}'s health form", _arrives(days), level, order + 0.5, **who))

    for bucket in ("overdue", "today"):
        for task in tasks[bucket]:
            late_days = -(days_until(date.fromisoformat(task["due_date"][:10]), today) or 0)
            steps.append(_step(
                "task", task["title"],
                f"{late_days} {'day' if late_days == 1 else 'days'} overdue" if late_days > 0 else "Due today",
                0 if late_days > 0 and task["priority"] == "HIGH" else 2, -late_days,
                task_id=task["id"], client_id=task["client_id"], client_name=task["client_name"],
            ))

    steps.sort(key=lambda step: step.pop("_sort"))
    return steps
