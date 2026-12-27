"""
Takes back a change staff made through the assistant.

While an approved change runs, every record it touches is noted as it was before and after. Undo puts the old
values back, but only when nobody has changed them since. Money, bookings that gain or lose a place, and anything
that would lift a health hold are never undone this way: those have their own steps, with their own checks.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import DateTime, event, inspect
from sqlalchemy.orm import Session

from backend.models import ActionDraft
from backend.services.auth_service import AdminPrincipal, record_audit
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip, CRMUndoEntry

UNDO_HOURS = 24

_TRACKED = {cls.__tablename__: cls for cls in (CRMClient, CRMTrip, CRMAdvisorTask, ActionDraft)}
# Logs only grow. Undo removes the lines the change added and leaves everyone else's.
_LOGS = {"activity_log", "activity_timeline"}
_IGNORED = {"updated_at"}
# A change that touched one of these is not offered for undo.
_NEVER = {
    "crm_trips": {
        "status", "sanctuary_slug", "total_investment", "payment_history", "deposit_amount", "deposit_status",
        "final_balance", "final_balance_status", "cancellation_record", "companion_trip_id",
    },
    "crm_clients": {"health_notes", "companion_id", "uploaded_documents"},
    "action_drafts": {"status", "dispatched_at"},
}


def _plain(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _values(row: Any) -> Dict[str, Any]:
    return {column.key: _plain(getattr(row, column.key)) for column in inspect(type(row)).columns if column.key not in _IGNORED}


class _Recorder:
    def __init__(self) -> None:
        self.before: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}
        self.rows: Dict[Tuple[str, str], Any] = {}
        self.deleted = False

    def note(self, session: Session, *_: Any) -> None:
        for row in session.deleted:
            self.deleted = self.deleted or getattr(row, "__tablename__", None) in _TRACKED
        for row in session.dirty:
            table = getattr(row, "__tablename__", None)
            if table not in _TRACKED or not session.is_modified(row):
                continue
            key = (table, str(row.id))
            if key in self.before:
                continue
            # Read from the database, which still has the old values at this point. The object may not know them.
            stored = session.execute(type(row).__table__.select().where(type(row).__table__.c.id == row.id)).mappings().first()
            old = {name: _plain(stored[name]) for name in _values(row)}
            self.before[key], self.rows[key] = old, row

    def note_new(self, session: Session, *_: Any) -> None:
        for row in session.new:
            table = getattr(row, "__tablename__", None)
            if table in _TRACKED:
                key = (table, str(row.id))
                self.before[key], self.rows[key] = None, row

    def changes(self) -> List[Dict[str, Any]]:
        """The changed values of each record, or nothing when the change must not be undone."""
        if self.deleted:
            return []
        found = []
        for (table, row_id), old in self.before.items():
            now = _values(self.rows[(table, row_id)])
            if old is None:
                if table == "crm_trips":
                    return []  # a booking takes a place; it is cancelled or deleted, not undone
                found.append({"table": table, "id": row_id, "before": None, "after": now})
                continue
            changed = [name for name in now if now[name] != old[name]]
            if not changed:
                continue
            if _NEVER.get(table, set()) & set(changed):
                return []
            if "medical_clearance_status" in changed and old["medical_clearance_status"] == "CLEARED":
                return []
            found.append({
                "table": table, "id": row_id,
                "before": {name: old[name] for name in changed}, "after": {name: now[name] for name in changed},
            })
        return found


@contextmanager
def recording(db: Session) -> Iterator[_Recorder]:
    recorder = _Recorder()
    event.listen(db, "before_flush", recorder.note)
    event.listen(db, "after_flush", recorder.note_new)
    try:
        yield recorder
    finally:
        event.remove(db, "before_flush", recorder.note)
        event.remove(db, "after_flush", recorder.note_new)


def keep(db: Session, recorder: _Recorder, title: str, admin: AdminPrincipal) -> Optional[str]:
    """Saves what is needed to undo the change, and returns its id. None when it cannot be undone."""
    rows = recorder.changes()
    db.query(CRMUndoEntry).filter(CRMUndoEntry.created_at < _cutoff()).delete()
    entry = CRMUndoEntry(operator_id=str(admin.id), title=" ".join(title.replace("*", "").split())[:256], rows=rows) if rows else None
    if entry:
        db.add(entry)
    db.commit()
    return entry.id if entry else None


def _cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=UNDO_HOURS)


def last_change(db: Session, admin: AdminPrincipal) -> Optional[CRMUndoEntry]:
    """This person's newest change that can still be undone."""
    return (
        db.query(CRMUndoEntry)
        .filter(CRMUndoEntry.operator_id == str(admin.id), CRMUndoEntry.undone_at.is_(None), CRMUndoEntry.created_at >= _cutoff())
        .order_by(CRMUndoEntry.created_at.desc())
        .first()
    )


def _stored(cls: Any, name: str, value: Any) -> Any:
    if isinstance(value, str) and isinstance(inspect(cls).columns[name].type, DateTime):
        return datetime.fromisoformat(value)
    return value


def _same(name: str, now: Any, then: Any) -> bool:
    if isinstance(now, str) and isinstance(then, str) and name.endswith("_at"):
        # A database may hand the same moment back without its time zone.
        return now[:19] == then[:19]
    return now == then


def undo(db: Session, entry_id: str, admin: AdminPrincipal) -> str:
    """Puts the old values back and returns the title of what was undone. Raises 404 or 409 with a reason for staff."""
    entry = (
        db.query(CRMUndoEntry)
        .filter(CRMUndoEntry.id == entry_id, CRMUndoEntry.operator_id == str(admin.id))
        .with_for_update()
        .first()
    )
    if not entry or entry.created_at.replace(tzinfo=timezone.utc) < _cutoff():
        raise HTTPException(status_code=404, detail="That change is too old to undo. Change it on the guest's page instead.")
    if entry.undone_at:
        raise HTTPException(status_code=409, detail="That change was already undone.")

    found = []
    for item in entry.rows:
        cls = _TRACKED[item["table"]]
        key = int(item["id"]) if item["table"] == "action_drafts" else item["id"]
        row = db.query(cls).filter(cls.id == key).with_for_update().populate_existing().first()
        now = _values(row) if row else {}
        touched = [name for name in item["after"] if name not in _LOGS and not _same(name, now.get(name), item["after"][name])]
        if not row or touched:
            raise HTTPException(status_code=409, detail="Someone has changed this since, so it was not undone. Nothing was changed.")
        found.append((cls, row, item))

    new_guests = [row.id for cls, row, item in found if cls is CRMClient and item["before"] is None]
    if new_guests:
        for cls, label in ((CRMTrip, "a booking"), (CRMAdvisorTask, "a task")):
            made_here = [row.id for kind, row, item in found if kind is cls and item["before"] is None]
            if db.query(cls.id).filter(cls.client_id.in_(new_guests), cls.id.notin_(made_here)).first():
                raise HTTPException(status_code=409, detail=f"This guest has {label} now, so adding them was not undone. Nothing was changed.")

    for cls, row, item in found:
        if item["before"] is None:
            db.delete(row)
            continue
        for name, old in item["before"].items():
            if name in _LOGS:
                added = [line for line in item["after"][name] or [] if line not in (old or [])]
                setattr(row, name, [line for line in getattr(row, name) or [] if line not in added])
            else:
                setattr(row, name, _stored(cls, name, old))
    entry.undone_at = datetime.now(timezone.utc)
    record_audit(db, admin, "UNDO_CHANGE", "crm_undo_entries", entry.id, {"title": entry.title}, commit=False)
    db.commit()
    return entry.title
