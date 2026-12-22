"""
Shared CRM money rules: what a guest has paid, what they still owe, and what they are worth over time.

Every number is derived from `CRMTrip.payment_history`, the ledger, so two code paths can never disagree.
"""
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Optional
import hashlib
import math
import threading

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from backend.sidecar.models import CRMClient, CRMTrip

CANCELLED_STATUSES = frozenset({"CANCELLED", "CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED"})
SETTLED_BALANCE_STATUSES = frozenset({"PAID", "PAID_IN_FULL", "SETTLED_IN_FULL"})
PAID_DEPOSIT_STATUSES = frozenset({"PAID", "DEPOSIT_PAID", "PARTIALLY_PAID"})
PRE_DEPOSIT_TRIP_STATUSES = frozenset({"INQUIRY", "PROPOSED_ITINERARY", "PROPOSAL_SIGNED"})


# ──── Amounts ────

def payment_entry_amount(entry: Any) -> float:
    """Amount of one payment_history entry; accepts legacy `amount_usd`, ignores unreadable values."""
    if not isinstance(entry, dict):
        return 0.0
    raw = entry.get("amount")
    if raw is None:
        raw = entry.get("amount_usd")
    try:
        value = float(raw or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def sum_payment_history(history: Any) -> float:
    if not isinstance(history, list):
        return 0.0
    return round(sum(payment_entry_amount(p) for p in history), 2)


def compute_trip_paid(trip: CRMTrip) -> float:
    """Money collected for a trip. Rows from before the ledger existed fall back to their status fields."""
    if isinstance(trip.payment_history, list) and trip.payment_history:
        return sum_payment_history(trip.payment_history)
    total = float(trip.total_investment or 0.0)
    if (trip.final_balance_status or "").upper() in SETTLED_BALANCE_STATUSES:
        return round(total, 2)
    if (trip.deposit_status or "").upper() in PAID_DEPOSIT_STATUSES:
        return round(max(0.0, total - float(trip.final_balance or 0.0)), 2)
    return 0.0


def refunded_to_date(trip: CRMTrip) -> float:
    record = trip.cancellation_record if isinstance(trip.cancellation_record, dict) else {}
    raw = record.get("refunded_to_date")
    if raw is None:
        raw = record.get("cash_refund")
    return round(payment_entry_amount({"amount": raw}), 2)


def compute_trip_net_paid(trip: CRMTrip) -> float:
    """Money collected and kept: payments less cash refunds."""
    return round(max(0.0, compute_trip_paid(trip) - refunded_to_date(trip)), 2)


def client_lifetime_spend(client: CRMClient, trips: Iterable[CRMTrip]) -> float:
    """Sum of net payments across all trips. A guest with no trips keeps the stored (imported) figure."""
    trips = list(trips)
    if not trips:
        return round(float(client.total_lifetime_spend or 0.0), 2)
    return round(sum(compute_trip_net_paid(t) for t in trips), 2)


def refresh_client_totals(db: Session, client: Optional[CRMClient]) -> None:
    """Recomputes the stored spend and trip count after any change to a guest's trips."""
    if client is None:
        return
    db.flush()
    trips = db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all()
    client.total_lifetime_spend = client_lifetime_spend(client, trips)
    if trips:
        client.total_trips_count = len(trips)


def refresh_trip_balance(trip: CRMTrip) -> float:
    """
    Sets the deposit, balance and trip status from the ledger, and returns the amount still owed.
    Full payment confirms a trip. A confirmed trip drops back only when a settled balance reopens.
    """
    total = round(float(trip.total_investment or 0.0), 2)
    deposit = round(float(trip.deposit_amount or 0.0), 2)
    paid = compute_trip_paid(trip)
    remaining = round(max(0.0, total - paid), 2)
    status = (trip.status or "").upper()
    was_settled = (trip.final_balance_status or "").upper() in SETTLED_BALANCE_STATUSES

    trip.final_balance = remaining
    if paid <= 0:
        if (trip.deposit_status or "").upper() in PAID_DEPOSIT_STATUSES:
            trip.deposit_status = "PENDING_CLIENT_AUTHORIZATION"
        trip.final_balance_status = "SCHEDULED"
        return remaining

    trip.deposit_status = "PAID" if paid >= deposit - 0.005 else "PARTIALLY_PAID"
    if remaining == 0.0:
        trip.final_balance_status = "SETTLED_IN_FULL"
        if status in PRE_DEPOSIT_TRIP_STATUSES or status == "DEPOSIT_PAID":
            trip.status = "CONFIRMED"
    else:
        trip.final_balance_status = "PARTIALLY_PAID"
        if (status == "CONFIRMED" and was_settled) or (status in PRE_DEPOSIT_TRIP_STATUSES and trip.deposit_status == "PAID"):
            trip.status = "DEPOSIT_PAID"
    return remaining


def set_trip_total(trip: CRMTrip, total: float) -> float:
    """
    Changes a trip's price and keeps what was already paid. Returns the amount still owed.
    The 30% deposit follows the new price only while the guest has paid nothing.
    """
    paid = compute_trip_paid(trip)
    trip.total_investment = round(total, 2)
    if paid <= 0:
        trip.deposit_amount = round(trip.total_investment * 0.30, 2)
    elif not trip.payment_history:
        # Rows from before the ledger derive "paid" from the total and balance, so both move together.
        trip.deposit_status = "PAID"
        trip.final_balance = round(max(0.0, trip.total_investment - paid), 2)
        trip.final_balance_status = "PARTIALLY_PAID" if trip.final_balance else "SETTLED_IN_FULL"
    return refresh_trip_balance(trip)


# ──── Matching ────

def slug_equals(column, slug: Optional[str]):
    """Exact, case-insensitive cohort match. Substring matching let one cohort's action hit another's guests."""
    return func.lower(func.trim(column)) == (slug or "").strip().lower()


# ──── Concurrency ────

_process_lock = threading.RLock()


@contextmanager
def serialized(db: Session, key: str) -> Iterator[None]:
    """
    Runs a read-then-write section one caller at a time, across server instances and not just threads.

    PostgreSQL takes a transaction-level advisory lock on `key`; SQLite takes its single write lock.
    Both are released by commit or rollback, so the block must commit before it ends. Re-read rows inside
    the block: whatever was loaded earlier may be stale by the time the lock is granted.
    """
    with _process_lock:
        try:
            if db.get_bind().dialect.name == "postgresql":
                lock_id = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big", signed=True)
                db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
            else:
                db.execute(text("UPDATE crm_trips SET id = id WHERE 1 = 0"))
            yield
        except Exception:
            db.rollback()
            raise


def load_trip_for_update(db: Session, trip_ref: str) -> Optional[CRMTrip]:
    """Loads a trip by id or CRM reference with a row lock, replacing any stale copy in the session."""
    return (
        db.query(CRMTrip)
        .filter(or_(CRMTrip.id == trip_ref, CRMTrip.crm_trip_id == trip_ref))
        .populate_existing()
        .with_for_update()
        .first()
    )
