"""
The routine work Kai does by itself once a day, each part with its own switch.

An automation only writes drafts and tasks, logs guests' emails, or ticks off a checklist task whose fact is already
on file. It never sends anything, never moves money and never changes a guest's details. Running one twice adds nothing the second time.
"""
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal, record_audit
from backend.sidecar.models import CRMAdvisorTask, CRMAutomationSetting, CRMClient, CRMTrip
from backend.sidecar.services import guest_email, task_templates
from backend.sidecar.services.crm_ledger import CANCELLED_STATUSES, balance_due, serialized
from backend.sidecar.services.guest_links import is_placeholder_email
from backend.sidecar.services.guest_profile import PASSPORT_OK_STATUSES, days_until, guest_history, next_birthday, office_today, passport_status
from backend.sidecar.services.milestone_scheduler import (
    INACTIVE_TRIP_STATUSES,
    NOT_YET_AGREED_STATUSES,
    REMINDER_LOCK,
    existing_reminder,
    letter_dates,
    run_milestone_sweep,
    takes_reminders,
)
from backend.sidecar.services.missing_items import SIGNED, long_day, trip_window
from backend.sidecar.services.trip_messages import SIGN_OFF, _greeting_name

logger = logging.getLogger("kai_automations")

BALANCE_NOTICE_DAYS = 14
BALANCE_LATE_DAYS = (7, 21)
INQUIRY_DAYS = (4, 30)
AFTER_RETREAT_DAYS = 14
CREATED_BY = "Kai"


@dataclass
class _Records:
    trips: List[CRMTrip]
    clients: Dict[str, CRMClient]
    cohorts: Dict[str, SanctuaryCohort]

    def cohort(self, trip: CRMTrip) -> Optional[SanctuaryCohort]:
        return self.cohorts.get((trip.sanctuary_slug or "").strip().lower())


def _load(db: Session) -> _Records:
    return _Records(
        db.query(CRMTrip).order_by(CRMTrip.created_at).all(),
        {c.id: c for c in db.query(CRMClient)},
        {(c.slug or "").strip().lower(): c for c in db.query(SanctuaryCohort)},
    )


def _can_write_to(email: Optional[str]) -> bool:
    return bool((email or "").strip()) and not is_placeholder_email(email)


def _count(number: int, one: str, many: str) -> str:
    """"3 letters written" from ("letter written", "letters written"), or "No new letters"."""
    return f"{number} {one if number == 1 else many}" if number else f"No new {many.rsplit(' ', 1)[0]}"


def _letter(draft_type: str, name: str, email: str, subject: str, body: str, target: Tuple[str, str], kept: str) -> ActionDraft:
    return ActionDraft(
        type=draft_type, guest_name=name, recipient_email=email.strip().lower(), content=f"Subject: {subject}\n\n{body}\n\n{SIGN_OFF}",
        target_entity_type=target[0], target_entity_id=target[1], staged_patch_json=kept, status="pending_review",
    )


# ──── What each one does ────

def _reminders(db: Session, today: date, admin: AdminPrincipal) -> str:
    return reminders_result(run_milestone_sweep(db, admin, today)["staged_count"])


def _balance_letters(db: Session, today: date, admin: AdminPrincipal) -> str:
    written = 0
    with serialized(db, REMINDER_LOCK):
        records = _load(db)
        earlier = db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser").all()
        asked_already = {d.target_entity_id for d in earlier if d.status == "pending_review"}
        for trip in records.trips:
            owed = balance_due(trip)
            if owed <= 0 or not takes_reminders(trip) or trip.id in asked_already or not _can_write_to(trip.client_email):
                continue
            cohort = records.cohort(trip)
            due = task_templates.final_payment_date(trip_window(trip, cohort)[0], cohort)
            left = days_until(due, today)
            if left is not None and 0 <= left <= BALANCE_NOTICE_DAYS:
                milestone = "BALANCE-DUE"
                line = f"the remaining balance of ${owed:,.2f} for {trip.title} is due on {long_day(due)}."
            elif left is not None and BALANCE_LATE_DAYS[0] <= -left <= BALANCE_LATE_DAYS[1]:
                milestone = "BALANCE-LATE"
                line = f"we have not yet received the remaining balance of ${owed:,.2f} for {trip.title}, which was due on {long_day(due)}."
            else:
                continue
            if existing_reminder(earlier, trip, milestone, cohort.dates if cohort else None):
                continue
            db.add(_letter(
                "pre_departure_chaser", trip.client_name, trip.client_email, f"Your balance for {trip.title}",
                f"Dear {_greeting_name(trip.client_name)},\n\nA friendly note that {line}\n\n"
                "Reply to this email if you would like the payment details again, or if you have a question. "
                "If you have already paid, thank you, and please ignore this note.",
                ("crm_trips", trip.id), letter_dates(trip.dates, "booking", milestone),
            ))
            written += 1
        db.commit()
    return _count(written, "letter written", "letters written")


def _inquiry_follow_ups(db: Session, today: date, admin: AdminPrincipal) -> str:
    records = _load(db)
    done = {t for (t,) in db.query(ActionDraft.target_entity_id).filter(ActionDraft.type == "inquiry_follow_up")}
    written = 0
    for trip in records.trips:
        if (trip.status or "").upper() not in NOT_YET_AGREED_STATUSES or trip.id in done or not _can_write_to(trip.client_email):
            continue
        age = days_until(today, trip.created_at.date()) if trip.created_at else None
        client = records.clients.get(trip.client_id)
        if age is None or not INQUIRY_DAYS[0] <= age <= INQUIRY_DAYS[1] or not client or guest_history(client, [trip], today)["last_contacted_at"]:
            continue
        db.add(_letter(
            "inquiry_follow_up", trip.client_name, trip.client_email, f"Your question about {trip.title}",
            f"Dear {_greeting_name(trip.client_name)},\n\nThank you for your interest in {trip.title}. "
            "Is there anything you would like to know about the days, the rooms or the price? "
            "Just reply to this message, or tell us a good time to call.",
            ("crm_trips", trip.id), "{}",
        ))
        written += 1
    db.commit()
    return _count(written, "follow-up written", "follow-ups written")


def _birthdays(db: Session, today: date, admin: AdminPrincipal) -> str:
    done = {
        d.target_entity_id for d in db.query(ActionDraft).filter(ActionDraft.type == "birthday_letter")
        if json.loads(d.staged_patch_json or "{}").get("birthday") == today.isoformat()
    }
    written = 0
    for client in db.query(CRMClient):
        if next_birthday(client.date_of_birth, today) != today or client.id in done or not _can_write_to(client.email):
            continue
        db.add(_letter(
            "birthday_letter", client.full_name, client.email, "Happy birthday from KAI",
            f"Dear {_greeting_name(client.full_name)},\n\nHappy birthday! We are thinking of you today and wish you a wonderful year ahead.",
            ("crm_clients", client.id), json.dumps({"birthday": today.isoformat()}),
        ))
        written += 1
    db.commit()
    return _count(written, "birthday note written", "birthday notes written")


def _add_checklists(db: Session, trips: Iterable[CRMTrip], template_id: str, today: date) -> str:
    """Only for a booking with none of this checklist yet, so a task staff removed does not come back."""
    template = task_templates.get_template(template_id)
    titles = {task.title for task in template.tasks}
    has_some = {trip_id for (trip_id,) in db.query(CRMAdvisorTask.trip_id).filter(CRMAdvisorTask.title.in_(titles))}
    added = 0
    for trip in trips:
        if trip.id in has_some or trip.crm_trip_id in has_some:
            continue
        # A late booking does not start with a pile of overdue work: what it still needs is under "Start here".
        rows = next(t for t in task_templates.preview(db, trip, today) if t["id"] == template_id)["tasks"]
        keys = [row["key"] for row in rows if row["due_date"] and not row["late"]]
        added += len(task_templates.apply(db, trip, template, CREATED_BY, keys, today)) if keys else 0
    db.commit()
    return _count(added, "task added", "tasks added")


def _before_checklists(db: Session, today: date, admin: AdminPrincipal) -> str:
    coming = [t for t in _load(db).trips if takes_reminders(t) and (start := task_templates.parse_trip_window(t.dates)[0]) and start > today]
    return _add_checklists(db, coming, "before_retreat", today)


def _after_checklists(db: Session, today: date, admin: AdminPrincipal) -> str:
    ended = []
    for trip in _load(db).trips:
        status = (trip.status or "").upper()
        if status in (INACTIVE_TRIP_STATUSES - {"COMPLETED"}) | NOT_YET_AGREED_STATUSES | CANCELLED_STATUSES:
            continue
        end = task_templates.parse_trip_window(trip.dates)[1]
        if end and 0 < days_until(today, end) <= AFTER_RETREAT_DAYS:
            ended.append(trip)
    return _add_checklists(db, ended, "after_retreat", today)


def _tick_off(db: Session, today: date, admin: AdminPrincipal) -> str:
    records = _load(db)
    trips = {ref: t for t in records.trips for ref in (t.id, t.crm_trip_id)}
    titles = {task.key: task.title for template in task_templates.TASK_TEMPLATES for task in template.tasks}

    def passport_ok(trip: CRMTrip, client: CRMClient) -> bool:
        return passport_status(client, [trip], today, trip_window(trip, records.cohort(trip))[0]) in PASSPORT_OK_STATUSES

    settled: Dict[str, Tuple[Callable[[CRMTrip, CRMClient], bool], str]] = {
        titles["passport"]: (passport_ok, "the passport on file is valid for the trip"),
        titles["health"]: (lambda _, c: (c.medical_clearance_status or "").upper() == "CLEARED", "the guest has been cleared"),
        titles["waiver"]: (lambda _, c: (c.waiver_status or "").upper() in SIGNED, "the waiver is signed"),
        titles["balance_reminder"]: (lambda t, _: balance_due(t) <= 0, "the balance is paid"),
        titles["balance_check"]: (lambda t, _: balance_due(t) <= 0, "the balance is paid"),
    }
    ticked = 0
    open_tasks = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.status.in_(["OPEN", "SNOOZED"]), CRMAdvisorTask.title.in_(settled))
    for task in open_tasks:
        trip = trips.get(task.trip_id)
        client = records.clients.get(trip.client_id) if trip else None
        is_done, reason = settled[task.title]
        if not client or not is_done(trip, client):
            continue
        task.status, task.completed_at = "DONE", datetime.now(timezone.utc)
        task.notes = "\n".join(filter(None, [task.notes, f"Ticked off by Kai: {reason}."]))
        ticked += 1
    db.commit()
    return f"{ticked} {'task' if ticked == 1 else 'tasks'} ticked off" if ticked else "Nothing to tick off"


# ──── The list, the switches and the daily run ────

@dataclass(frozen=True)
class Automation:
    key: str
    name: str
    what: str
    makes: str  # "drafts", "tasks" or "notes"
    run: Callable[[Session, date, AdminPrincipal], str]


def _guest_emails(db: Session, today: date, admin: AdminPrincipal) -> str:
    return guest_email.check_mailbox(db, force=True)


AUTOMATIONS: Tuple[Automation, ...] = (
    Automation(guest_email.SETTING_KEY, "Log guest emails", "Puts each guest's answer on the guest's page. Runs when someone opens Today, and every morning.", "notes", _guest_emails),
    Automation("reminders", "Remind guests what is missing", "60, 30, 14 and 7 days before a retreat, writes each guest one email that asks for everything still missing.", "drafts", _reminders),
    Automation("balance_letters", "Ask for the balance", "Writes to a guest two weeks before the balance is due, and again when it is a week late.", "drafts", _balance_letters),
    Automation("inquiry_follow_ups", "Follow up on inquiries", "Writes to someone who asked about a retreat and has not heard from you for 4 days. Once for each inquiry.", "drafts", _inquiry_follow_ups),
    Automation("birthdays", "Wish guests a happy birthday", "Writes a short birthday note on the day.", "drafts", _birthdays),
    Automation("before_checklist", "Plan the work before a retreat", "Gives every confirmed booking its checklist, with due dates counted from the arrival day.", "tasks", _before_checklists),
    Automation("after_checklist", "Plan the work after a retreat", "Adds the thank-you, the review and the next-retreat call once a guest is home.", "tasks", _after_checklists),
    Automation("tick_off", "Tick off what is already done", "Finishes a checklist task when the waiver is signed, the balance is paid, the passport is valid or the guest is cleared.", "tasks", _tick_off),
)
_BY_KEY = {a.key: a for a in AUTOMATIONS}


def get_automation(key: str) -> Optional[Automation]:
    return _BY_KEY.get(key)


def reminders_result(count: int) -> str:
    return _count(count, "reminder written", "reminders written")


def is_on(db: Session, key: str) -> bool:
    setting = db.get(CRMAutomationSetting, key)
    return setting is None or bool(setting.enabled)


def switch(db: Session, key: str, enabled: bool, admin: AdminPrincipal) -> None:
    setting = db.get(CRMAutomationSetting, key) or CRMAutomationSetting(key=key)
    setting.enabled, setting.changed_by = enabled, admin.full_name or admin.email
    db.add(setting)
    record_audit(db, admin, "SWITCH_AUTOMATION", "crm_automation_settings", key, {"enabled": enabled}, commit=False)
    db.commit()


def overview(db: Session) -> List[Dict[str, Any]]:
    saved = {s.key: s for s in db.query(CRMAutomationSetting)}
    rows = []
    for a in AUTOMATIONS:
        s = saved.get(a.key)
        rows.append({
            "key": a.key, "name": a.name, "what": a.what, "makes": a.makes,
            "enabled": s is None or bool(s.enabled),
            "changed_by": s.changed_by if s else None,
            "last_run_at": s.last_run_at.replace(tzinfo=timezone.utc).isoformat() if s and s.last_run_at else None,
            "last_result": s.last_result if s else None,
        })
    return rows


def note_run(db: Session, key: str, result: str) -> None:
    setting = db.get(CRMAutomationSetting, key) or CRMAutomationSetting(key=key, enabled=True)
    setting.last_run_at, setting.last_result = datetime.now(timezone.utc), result[:256]
    db.add(setting)
    db.commit()


def run_automations(db: Session, admin: AdminPrincipal, today: Optional[date] = None, skip: Iterable[str] = ()) -> List[Dict[str, str]]:
    """Runs everything that is switched on. One that fails is reported and does not stop the others."""
    today = today or office_today()
    results = []
    for automation in AUTOMATIONS:
        if automation.key in skip or not is_on(db, automation.key):
            continue
        try:
            # One run at a time, so the daily run and a person pressing the button cannot both write the same letter.
            if automation.key in ("reminders", "balance_letters", guest_email.SETTING_KEY):
                result = automation.run(db, today, admin)  # these take their own lock
            else:
                with serialized(db, f"automation:{automation.key}"):
                    result = automation.run(db, today, admin)
        except Exception:
            db.rollback()
            logger.exception("Automation %s failed", automation.key)
            result = "Did not finish. It will try again tomorrow."
        note_run(db, automation.key, result)
        results.append({"key": automation.key, "name": automation.name, "result": result})
    record_audit(db, admin, "RUN_AUTOMATIONS", "crm_automation_settings", today.isoformat(), {r["key"]: r["result"] for r in results})
    return results
