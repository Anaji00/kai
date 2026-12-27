"""
Checklists the team repeats for every booking. Each task's due date is counted from the booking's own dates.

A task is recognised by its booking and title, so applying a checklist twice adds nothing, and moving the
booking moves the open tasks whose date nobody has changed by hand.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMTrip
from backend.sidecar.services.crm_ledger import slug_equals
from backend.sidecar.services.guest_profile import office_today, parse_date, parse_trip_window

# What guests are told on their proposal page. Used until a retreat gets its own payment deadline.
FINAL_PAYMENT_DAYS_BEFORE_START = 60

KAREENA = "Kareena Islam"
ARMAAN = "Armaan Islam"
_ANCHOR_WORDS = {"start": "arrival", "end": "departure", "payment": "the final payment date"}


@dataclass(frozen=True)
class TemplateTask:
    key: str
    title: str
    anchor: str  # "start", "end" or "payment"
    offset_days: int
    assigned_to: str = KAREENA
    priority: str = "NORMAL"
    notes: Optional[str] = None

    @property
    def timing(self) -> str:
        if self.offset_days == 0:
            return f"on {_ANCHOR_WORDS[self.anchor]}"
        days = abs(self.offset_days)
        side = "before" if self.offset_days < 0 else "after"
        return f"{days} {'day' if days == 1 else 'days'} {side} {_ANCHOR_WORDS[self.anchor]}"


@dataclass(frozen=True)
class TaskTemplate:
    id: str
    name: str
    tasks: Tuple[TemplateTask, ...]


TASK_TEMPLATES: Tuple[TaskTemplate, ...] = (
    TaskTemplate("before_retreat", "Before the retreat", (
        TemplateTask("passport", "Check the passport is valid for the trip", "start", -120, ARMAAN),
        TemplateTask("health", "Review the health form and medical clearance", "start", -90, KAREENA, "HIGH"),
        TemplateTask("waiver", "Get the waiver signed", "start", -75),
        TemplateTask("balance_reminder", "Remind the guest that the balance is due", "payment", -14, ARMAAN),
        TemplateTask("balance_check", "Check the balance has been paid", "payment", 0, ARMAAN, "HIGH"),
        TemplateTask("flights", "Get flight details and confirm the airport transfer", "start", -30, ARMAAN),
        TemplateTask("diet", "Send diets and allergies to the kitchen", "start", -21, KAREENA, "HIGH"),
        TemplateTask("welcome_call", "Call the guest before they travel", "start", -7),
        TemplateTask("handover", "Send the final guest details to the retreat host", "start", -3, ARMAAN),
    )),
    TaskTemplate("after_retreat", "After the retreat", (
        TemplateTask("thanks", "Send a thank-you note", "end", 2),
        TemplateTask("review", "Ask for a review", "end", 10),
        TemplateTask("commission", "Check the commission has been paid", "end", 30, ARMAAN),
        TemplateTask("next_trip", "Ask about their next retreat", "end", 90),
    )),
)

CHECKLIST_TITLES = frozenset(task.title for template in TASK_TEMPLATES for task in template.tasks)


def get_template(template_id: str) -> Optional[TaskTemplate]:
    return next((t for t in TASK_TEMPLATES if t.id == template_id), None)


def final_payment_date(start: Optional[date], cohort: Optional[SanctuaryCohort]) -> Optional[date]:
    own_deadline = parse_date(cohort.final_payment_due_date) if cohort else None
    if own_deadline or not start:
        return own_deadline
    return start - timedelta(days=FINAL_PAYMENT_DAYS_BEFORE_START)


def _cohort_of(db: Session, slug: Optional[str]) -> Optional[SanctuaryCohort]:
    return db.query(SanctuaryCohort).filter(slug_equals(SanctuaryCohort.slug, slug)).first() if slug else None


def anchors(dates_text: Optional[str], cohort: Optional[SanctuaryCohort]) -> Dict[str, Optional[date]]:
    start, end = parse_trip_window(dates_text)
    return {"start": start, "end": end, "payment": final_payment_date(start, cohort)}


def has_dates(trip: CRMTrip) -> bool:
    return parse_trip_window(trip.dates)[0] is not None


def _due(task: TemplateTask, anchors: Dict[str, Optional[date]], today: date) -> Optional[date]:
    """None when the task no longer makes sense. A task that should already be done is due today."""
    anchor = anchors[task.anchor]
    if anchor is None:
        return None
    due = anchor + timedelta(days=task.offset_days)
    if due >= today:
        return due
    still_useful = anchors["start"] and today < anchors["start"] if task.anchor != "end" else True
    return today if still_useful else None


def _existing_titles(db: Session, trip_id: str) -> set:
    return {title for (title,) in db.query(CRMAdvisorTask.title).filter(CRMAdvisorTask.trip_id == trip_id)}


def preview(db: Session, trip: CRMTrip, today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Every checklist with this booking's own due dates, before anything is added."""
    today = today or office_today()
    dates = anchors(trip.dates, _cohort_of(db, trip.sanctuary_slug))
    existing = _existing_titles(db, trip.id)
    result = []
    for template in TASK_TEMPLATES:
        rows = []
        for task in template.tasks:
            due = _due(task, dates, today)
            rows.append({
                "key": task.key,
                "title": task.title,
                "timing": task.timing,
                "due_date": due.isoformat() if due else None,
                "late": bool(due) and dates[task.anchor] + timedelta(days=task.offset_days) < today,
                "assigned_to": task.assigned_to,
                "priority": task.priority,
                "already_added": task.title in existing,
            })
        result.append({"id": template.id, "name": template.name, "tasks": rows})
    return result


def apply(
    db: Session,
    trip: CRMTrip,
    template: TaskTemplate,
    created_by: str,
    keys: Optional[Iterable[str]] = None,
    today: Optional[date] = None,
) -> List[CRMAdvisorTask]:
    """Adds the chosen tasks that this booking does not have yet. The caller holds the lock and commits."""
    today = today or office_today()
    dates = anchors(trip.dates, _cohort_of(db, trip.sanctuary_slug))
    existing = _existing_titles(db, trip.id)
    wanted = None if keys is None else set(keys)
    added = []
    for task in template.tasks:
        due = _due(task, dates, today)
        if due is None or task.title in existing or (wanted is not None and task.key not in wanted):
            continue
        row = CRMAdvisorTask(
            client_id=trip.client_id,
            client_name=trip.client_name,
            trip_id=trip.id,
            title=task.title,
            notes=task.notes,
            due_date=due.isoformat(),
            priority=task.priority,
            assigned_to=task.assigned_to,
            status="OPEN",
            created_by=created_by,
        )
        db.add(row)
        added.append(row)
    return added


def remove_from_trip(db: Session, trip: CRMTrip) -> None:
    """For a booking being deleted: its checklist goes with it. A task someone wrote by hand stays, without the link."""
    for row in db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id.in_([trip.id, trip.crm_trip_id])):
        if row.title in CHECKLIST_TITLES:
            db.delete(row)
        else:
            row.trip_id = None


def move_with_trip(db: Session, trip: CRMTrip, old_dates: Optional[str], old_slug: Optional[str]) -> int:
    """
    Moves open checklist tasks after the booking's dates changed. A date someone set by hand is left alone,
    and so is a task that was already due when it was added, because its date never followed the trip.
    While the new dates are not known ("Fall 2027") the tasks have no due date; they get one when the dates are set.
    """
    if (old_dates, old_slug) == (trip.dates, trip.sanctuary_slug):
        return 0
    return move_open_tasks(
        db, trip, anchors(old_dates, _cohort_of(db, old_slug)), anchors(trip.dates, _cohort_of(db, trip.sanctuary_slug))
    )


def move_open_tasks(db: Session, trip: CRMTrip, before: Dict[str, Optional[date]], after: Dict[str, Optional[date]]) -> int:
    """Moves the open checklist tasks that still sit on the date the checklist gave them. Returns how many moved."""
    today = office_today()
    by_title = {task.title: task for template in TASK_TEMPLATES for task in template.tasks}
    moved = 0
    open_tasks = db.query(CRMAdvisorTask).filter(
        CRMAdvisorTask.trip_id.in_([trip.id, trip.crm_trip_id]), CRMAdvisorTask.status.in_(["OPEN", "SNOOZED"])
    )
    for row in open_tasks:
        task = by_title.get(row.title)
        if not task:
            continue
        old_anchor = before[task.anchor]
        old_due = (old_anchor + timedelta(days=task.offset_days)).isoformat() if old_anchor else None
        if (row.due_date or None) != old_due:
            continue
        if after[task.anchor] is None:
            new_due = None
        else:
            due = _due(task, after, today)
            if due is None:
                continue
            new_due = due.isoformat()
        if new_due != old_due:
            row.due_date = new_due
            moved += 1
    return moved
