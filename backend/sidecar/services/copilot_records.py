"""
The assistant's CRM actions that are not in the Universal Toolkit: reading pasted bookings, splitting a shared room,
roster corrections, deletions, and the supplier, dining, review, partner and SMS lists.

Two rules hold throughout. Nothing is saved from a chat message: `detect_proposal` only describes a change, and it runs
once an operator approves it. And nothing is made up: a missing name, email, price or date is asked for.
"""

import re
import uuid
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import ActionDraft
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import (
    CalendarEvent,
    CRMClient,
    CRMTrip,
    CuratedDiningSpot,
    DestinationReview,
    StagedLead,
    VendorSupplierRecord,
)
from backend.sidecar.services import guest_email
from backend.sidecar.services.copilot_toolkit import (
    _audit_copilot,
    _cohort_row,
    _ensure_admin,
    _failure,
    _find_client_and_trip,
    _find_same_guest,
    _money,
    _pick_trip,
    _retreat_or_error,
    _strip_html,
    _tier_price,
    execute_universal_action,
    normalize_voice_transcript,
    resolve_cohort_slug,
)
from backend.sidecar.services.cohort_capacity import holds_place, lock_cohort, refresh_spots, require_place
from backend.sidecar.services.calendar_service import as_utc
from backend.sidecar.services.companions import unlink_companion
from backend.sidecar.services.crm_ledger import (
    FROZEN_TRIP_STATUSES,
    ledger_history,
    load_trip_for_update,
    serialized,
    CANCELLED_STATUSES,
    EXPECTED_COMMISSION_PCT,
    compute_trip_paid,
    refresh_client_totals,
    payment_entry_amount,
    refresh_trip_balance,
    set_trip_total,
)
from backend.sidecar.services.guest_profile import OFFICE_TIMEZONE
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES
from backend.sidecar.services.reviews_service import analyze_somatic_sentiment
from backend.sidecar.services.task_templates import remove_from_trip

EMAIL_PATTERN = r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
_FROZEN_OR_CLOSED = FROZEN_TRIP_STATUSES | {"COMPLETED"}

Fields = Dict[str, Any]
Result = Dict[str, Any]


def _done(entity_type: str, record_id: Any, title: str, summary: str, changes: Fields) -> Result:
    return {
        "success": True,
        "entity_type": entity_type,
        "record_id": record_id,
        "title": title,
        "summary": summary,
        "changes": changes,
    }


# =============================================================================
# 1. READING A PASTED BOOKING
# =============================================================================

_AIRLINES = {
    "UA": "United Airlines", "AA": "American Airlines", "DL": "Delta Air Lines", "B6": "JetBlue",
    "WN": "Southwest Airlines", "AS": "Alaska Airlines", "AC": "Air Canada", "BA": "British Airways",
    "AF": "Air France", "LH": "Lufthansa", "AM": "Aeromexico",
}
_FLIGHT = re.compile(rf"\b({'|'.join(_AIRLINES)})[-\s]?(\d{{2,4}})\b", re.IGNORECASE)
_USD = r"[\s:$USD]*\$?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
_DIETS = (
    ("Gluten-Free", r"gluten[-\s]?free|celiac"),
    ("Dairy-Free", r"dairy[-\s]?free|no dairy"),
    ("Vegan", r"vegan|plant[-\s]?based|plant[-\s]?forward"),
    ("Pescatarian", r"pescatarian"),
    ("Vegetarian", r"vegetarian"),
    ("Nut-Free", r"nut[-\s]?free|tree[-\s]?nut|peanut"),
    ("No Shellfish", r"shellfish"),
)


def _first_match(text: str, *patterns: str, flags: int = re.IGNORECASE) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match.group(1).strip()
    return None


def _first_amount(text: str, *patterns: str) -> Optional[float]:
    found = _first_match(text, *patterns)
    return float(found.replace(",", "")) if found else None


_GUEST_LABEL = re.compile(
    r"(?:\b([A-Za-z]+)[ \t]+)?\b(Passengers?|Travell?er|Guest|Client|Name)[:\s]+(?:Dr\.?\s+)?"
    r"([A-Z][a-zA-Z'\-]+(?:[ \t]+[A-Z][a-zA-Z'\-]+){1,2})"
)
# "Resort Name: Marival Armony" names a place or a supplier, not the guest.
_NOT_A_GUEST_LABEL = {"resort", "hotel", "property", "villa", "room", "suite", "package", "retreat", "tour", "supplier", "vendor", "agent", "agency", "advisor", "airline", "company"}
_PHONE = r"(?<![\d-])(\+\d[\d().\- \t]{7,18}\d|(?:1[-. ])?(?:\(\d{3}\)[ \t]*|\d{3}[-. ])\d{3}[-. ]\d{4})(?!\d)"
_PAID_IN_FULL = re.compile(r"paid in full|100% paid|zero balance")
_NOT_YET_PAID = re.compile(r"(?:\b(?:not|never|be|until|till|unless|once|when|if|after|must|yet)|n't)\b[^.\n;]{0,25}$")


def _labelled_guest(text: str) -> Optional[str]:
    for match in _GUEST_LABEL.finditer(text):
        if match[2] == "Name" and (match[1] or "").lower() in _NOT_A_GUEST_LABEL:
            continue
        return match[3].strip()
    return None


def _says_paid_in_full(lower: str) -> bool:
    """"Not paid in full" and "must be paid in full by May" both use the words without the money."""
    lower = lower.replace("\u2019", "'")
    return any(not _NOT_YET_PAID.search(lower[:m.start()]) for m in _PAID_IN_FULL.finditer(lower))


def read_pasted_booking(text: str) -> Fields:
    """What a forwarded confirmation or message states. Anything it does not state is left out."""
    lower = text.lower()
    email = _first_match(text, rf"({EMAIL_PATTERN})")
    # The words after a label are capitalised in a name, so these patterns stay case sensitive.
    name = _labelled_guest(text) or _first_match(
        text,
        r"(?:[Tt]his is|I'm|I am)\s+([A-Z][a-zA-Z'\-]+\s+[A-Z][a-zA-Z'\-]+)",
        r"^\s*([A-Z][a-zA-Z'\-]+\s+[A-Z][a-zA-Z'\-]+)\s*[(,<]",
        flags=0,
    )
    companion = _first_match(
        text,
        r"(?:[Cc]ompanion[:\s]+|[Rr]oommate[:\s]+|with my (?:sister|brother|husband|wife|partner|friend)\s+)"
        r"([A-Z][a-zA-Z'\-]+(?:[ \t]+[A-Z][a-zA-Z'\-]+)?)",
        flags=0,
    )
    total = _first_amount(
        text,
        rf"(?:package\s+total|total\s+(?:package|investment|price|cost|amount)|grand\s+total){_USD}",
        rf"(?m:^)\s*total{_USD}",
        r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:usd\s+)?(?:total|package)",
    )
    paid = _first_amount(
        text,
        rf"(?:deposit\s+paid|amount\s+paid|paid\s+to\s+date){_USD}",
        r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:usd\s+)?(?:deposit\s+paid|paid)",
    )
    balance = _first_amount(text, rf"(?:balance\s+due|remaining\s+balance|final\s+balance){_USD}")
    if total is not None:
        if _says_paid_in_full(lower):
            paid = total
        elif paid is None and balance is not None and balance <= total:
            paid = round(total - balance, 2)
    flights = [f"{airline.upper()}-{number}" for airline, number in _FLIGHT.findall(text)]
    read = {
        "client_name": name,
        "email": email.lower() if email else None,
        "phone": _first_match(text, _PHONE),
        "companion_name": companion,
        "room_tier": _first_match(text, r"\b(?:room|suite type|accommodation)\s*:\s*([^.\n|,;]{3,80})"),
        "total_investment": total,
        "amount_paid": paid,
        "dietary_requirements": ", ".join(label for label, pattern in _DIETS if re.search(pattern, lower)) or None,
        "flight_number": " / ".join(dict.fromkeys(flights)) or None,
        "flight_airline": _AIRLINES[flights[0].split("-")[0]] if flights else None,
        "vax_reservation_number": _first_match(text, r"\b(?:vax|reservation|confirmation)\b[^\d\n]{0,60}#?\s*(\d{8})\b"),
    }
    return {key: value for key, value in read.items() if value is not None}


def _missing_from_booking(read: Fields) -> List[str]:
    labels = {"client_name": "the guest's name", "email": "their email", "total_investment": "the total price"}
    return [label for key, label in labels.items() if not read.get(key)]


def import_pasted_booking(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    text = str(fields.get("raw_text") or fields.get("text") or "")
    read = {**read_pasted_booking(text), **{k: v for k, v in fields.items() if v not in (None, "") and k not in ("raw_text", "text")}}
    read["client_name"] = _strip_html(read.get("client_name") or read.get("name"))
    missing = _missing_from_booking(read)
    if missing:
        return _failure(f"The text does not say {' or '.join(missing)}, so nothing was saved. Add it in Paste VAX on the Guests page.")
    slug, error = _retreat_or_error({"sanctuary_slug": resolve_cohort_slug(text, db=db) or fields.get("sanctuary_slug")}, db)
    if error:
        return error
    total, error = _money(read["total_investment"], "total price")
    paid, paid_error = _money(read.get("amount_paid"), "amount paid", allow_zero=True)
    if error or paid_error:
        return error or paid_error
    if (paid or 0) > total:
        return _failure(f"The text says ${paid:,.2f} was paid, more than the ${total:,.2f} total. Nothing was saved.")

    email = str(read["email"]).strip().lower()
    client = _find_same_guest(read["client_name"], email, db)
    trip = _pick_trip(db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all(), slug) if client else None
    if trip and (trip.status or "").upper() in _FROZEN_OR_CLOSED:
        return _failure(f"{client.full_name}'s booking for this retreat is {trip.status.replace('_', ' ').lower()}. Open it to change it. Nothing was saved.")
    if trip and compute_trip_paid(trip) > total:
        return _failure(f"{client.full_name} has already paid ${compute_trip_paid(trip):,.2f}, more than the ${total:,.2f} in this text. Nothing was saved.")

    if not trip:
        created = execute_universal_action(
            "create_trip",
            {
                **{k: read.get(k) for k in ("client_name", "room_tier")},
                "email": email,
                "client_id": client.id if client else None,
                "sanctuary_slug": slug,
                "total_investment": total,
                "amount_paid": paid,
                "payment_method": "VAX_NATIVE" if read.get("vax_reservation_number") else "NOT_SPECIFIED",
            },
            db=db,
            admin=admin,
        )
        if not created.get("success"):
            return created
        trip = db.query(CRMTrip).filter(CRMTrip.id == created["record_id"]).first()
        client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()
    else:
        set_trip_total(trip, total)
        if read.get("room_tier"):
            trip.room_tier = str(read["room_tier"])
        db.commit()
        owed_by_ledger = round((paid or 0) - compute_trip_paid(trip), 2)
        if owed_by_ledger > 0:
            payment = execute_universal_action(
                "record_payment",
                {"trip_id": trip.id, "amount": owed_by_ledger, "note": "Brought up to the paid amount in a pasted confirmation"},
                db=db,
                admin=admin,
            )
            if not payment.get("success"):
                return payment
            db.refresh(trip)

    if read.get("phone") and not client.phone:
        client.phone = str(read["phone"])
    diet = str(read.get("dietary_requirements") or "").strip()
    if diet and diet.lower() not in (client.dietary_requirements or "").lower():
        # Added to what is on file: replacing it could drop an allergy the text does not repeat.
        client.dietary_requirements = f"{client.dietary_requirements}; {diet}" if client.dietary_requirements else diet
    if read.get("companion_name"):
        client.companion_name = str(read["companion_name"])
    vax_number = read.get("vax_reservation_number")
    client.tags = list(dict.fromkeys([*(client.tags if isinstance(client.tags, list) else []), "SMART_PASTE", *([f"VAX_{vax_number}"] if vax_number else [])]))
    flight = {
        "airline": read.get("flight_airline"),
        "flight_number": read.get("flight_number"),
        "vax_reservation_number": vax_number,
    }
    trip.smart_flight = {**(trip.smart_flight if isinstance(trip.smart_flight, dict) else {}), **{k: v for k, v in flight.items() if v}}
    _audit_copilot(db, admin, "COPILOT_IMPORT_PASTED_BOOKING", "crm_trips", trip.id, {"retreat": slug, "total": total})
    db.commit()
    return _done(
        "CRMClient & CRMTrip",
        trip.id,
        f"Pasted Booking Saved: {client.full_name}",
        f"Saved {client.full_name} ({trip.room_tier}, {read.get('flight_number') or 'no flight given'}): "
        f"${total:,.2f} total, ${trip.final_balance:,.2f} due."
        + (f" {read['companion_name']} is noted as their companion and needs their own profile." if read.get("companion_name") else ""),
        {
            "guest": client.full_name,
            "companion": read.get("companion_name") or "None",
            "room_tier": trip.room_tier,
            "flight": read.get("flight_number") or "Not given",
            "total_investment": f"${total:,.2f}",
            "remaining_balance": f"${trip.final_balance:,.2f}",
        },
    )


# =============================================================================
# 2. GUESTS AND BOOKINGS
# =============================================================================

def add_guest(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    """A guest profile, and a booking too when the retreat and a price are known."""
    name = _strip_html(fields.get("name") or fields.get("client_name") or fields.get("full_name"))
    email = str(fields.get("email") or "").strip().lower()
    if not name or not email:
        return _failure(f"What is {'their email' if name else 'the guest’s name'}? Nothing was saved.")
    total = fields.get("total_investment") or fields.get("total_amount")
    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db)
    listed = _tier_price(_cohort_row(slug, db), str(fields.get("room_tier") or "")) if slug else None
    profile = {k: fields.get(k) for k in ("phone", "dietary_requirements", "health_notes", "notes") if fields.get(k)}
    saved = execute_universal_action("upsert_client", {"full_name": name, "email": email, **profile}, db=db, admin=admin)
    if not saved.get("success") or not slug or not (total or listed):
        return saved
    return execute_universal_action(
        "create_trip",
        {
            "client_id": saved["record_id"],
            "sanctuary_slug": slug,
            "total_investment": total,
            **{k: fields.get(k) for k in ("room_tier", "dates", "deposit_amount")},
        },
        db=db,
        admin=admin,
    )


def _locate(fields: Fields, db: Session) -> Tuple[Optional[Any], Optional[Any]]:
    ref = str(fields.get("target_id") or fields.get("record_id") or "").strip()
    if ref:
        client, trip = _find_client_and_trip({"trip_id": ref}, db)
        return (client, trip) if trip else _find_client_and_trip({"client_id": ref}, db)
    name = fields.get("target_name") or fields.get("client_name") or fields.get("full_name") or fields.get("name")
    return _find_client_and_trip({"client_name": name}, db) if name else (None, None)


def correct_paid_total(trip: Any, client: Any, raw: Any, db: Session, admin: AdminPrincipal) -> Result:
    """Sets the total paid by adding one adjustment line, so the ledger still shows how it got there."""
    paid, error = _money(raw, "total paid", allow_zero=True)
    if error or paid is None:
        return error or _failure("Enter the total paid.")
    if (trip.status or "").upper() in FROZEN_TRIP_STATUSES:
        return _failure(f"{client.full_name}'s trip is {trip.status.replace('_', ' ').lower()}, so its payments cannot change here.")
    total = round(float(trip.total_investment or 0), 2)
    if paid > total:
        return _failure(f"${paid:,.2f} is more than the ${total:,.2f} price. Change the price first, or record the extra as a credit.")
    recorded = compute_trip_paid(trip)
    change = round(paid - recorded, 2)
    if change:
        history = ledger_history(trip)
        history.append(ledger_line(change, "Balance adjustment", admin.full_name))
        trip.payment_history = history
        refresh_trip_balance(trip)
        refresh_client_totals(db, client)
    return _done("crm_trips", trip.id, f"Total Paid Corrected: {client.full_name}",
                 f"{client.full_name} has now paid ${paid:,.2f}, with ${trip.final_balance:,.2f} due.",
                 {"amount_paid": f"${paid:,.2f}", "remaining_balance": f"${trip.final_balance:,.2f}"})


def ledger_line(amount: float, method: str, operator: str) -> Fields:
    return {
        "payment_id": str(uuid.uuid4()),
        "amount": amount,
        "currency": "USD",
        "payment_method": method,
        "processed_by": operator,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def update_record(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    """Applies the named changes to one guest found by id or full name. It never creates a guest."""
    if fields.get("action_subtype") == "approve_records":
        waiting = db.query(ActionDraft).filter(ActionDraft.status == "pending_review").count()
        return {
            **_failure(
                f"Approving a letter sends it to the guest, so nothing was approved here. {waiting} waiting: "
                "open the Action Review Queue to read and send each one."
            ),
            "target_url": "/portal/drafts",
        }
    client, trip = _locate(fields, db)
    if not client:
        return _failure("No guest matches that request. Nothing was changed.")

    results: List[Result] = []

    def run(tool: str, values: Fields) -> None:
        given = {k: v for k, v in values.items() if v not in (None, "")}
        if given:
            target = {"trip_id": trip.id} if trip else {"client_id": client.id}
            results.append(execute_universal_action(tool, {**target, **given}, db=db, admin=admin))

    run("update_trip", {k: fields.get(k) for k in ("status", "room_tier", "dates", "flight_number", "flight_airline")})
    run("toggle_client_compliance", {k: fields.get(k) for k in ("waiver_signed", "medical_cleared")})
    profile = {k: fields.get(k) for k in ("email", "phone", "dietary_requirements", "health_notes", "notes") if fields.get(k)}
    if profile:
        results.append(execute_universal_action("upsert_client", {"client_id": client.id, **profile}, db=db, admin=admin))
    if any(fields.get(k) is not None for k in ("total_investment", "amount_paid", "payment_amount")):
        if not trip:
            results.append(_failure(f"{client.full_name} has no booking to change."))
        else:
            with serialized(db, "crm-ledger"):  # read again under the lock, so a payment made meanwhile is not lost
                trip = load_trip_for_update(db, trip.id)
                if trip is None:
                    return _failure(f"{client.full_name}'s booking was just removed. Nothing was changed.")
                if fields.get("total_investment") is not None:
                    results.append(_change_price(trip, client, fields["total_investment"]))
                if fields.get("amount_paid") is not None:
                    results.append(correct_paid_total(trip, client, fields["amount_paid"], db, admin))
                db.commit()
            if fields.get("payment_amount") is not None:
                run("record_payment", {"amount": fields["payment_amount"], "payment_method": fields.get("payment_method")})
    if not results:
        return _failure(f"There was nothing to change for {client.full_name}.")

    changes: Fields = {"guest": client.full_name}
    for result in results:
        changes.update(result.get("changes") or {})
    ok = all(r.get("success") for r in results)
    if any(r.get("success") for r in results):
        _audit_copilot(db, admin, "COPILOT_UPDATE_RECORD", "crm_trips" if trip else "crm_clients", trip.id if trip else client.id,
                       {k: v for k, v in changes.items() if k in ("status", "room_tier", "amount_paid", "total_investment")})
        db.commit()
    summary = " ".join(str(r.get("summary") or r.get("error") or "") for r in results)
    return {
        "success": ok,
        **({} if ok else {"error": " ".join(str(r["error"]) for r in results if r.get("error"))}),
        "entity_type": "CRMClient & CRMTrip",
        "record_id": trip.id if trip else client.id,
        "title": f"CRM Updated: {client.full_name}",
        "summary": summary,
        "changes": changes,
    }


def _change_price(trip: Any, client: Any, raw: Any) -> Result:
    total, error = _money(raw, "total price")
    if error or total is None:
        return error or _failure("Enter the total price.")
    if (trip.status or "").upper() in _FROZEN_OR_CLOSED:
        return _failure(f"{client.full_name}'s trip is {trip.status.replace('_', ' ').lower()}, so its price cannot change here.")
    if compute_trip_paid(trip) > total:
        return _failure(f"{client.full_name} has already paid ${compute_trip_paid(trip):,.2f}, more than ${total:,.2f}.")
    set_trip_total(trip, total)
    return _done("crm_trips", trip.id, "Price Changed", f"{client.full_name}'s price is now ${total:,.2f}, with ${trip.final_balance:,.2f} due.",
                 {"total_investment": f"${total:,.2f}", "remaining_balance": f"${trip.final_balance:,.2f}"})


def booking_delete_block(trip: Any) -> Optional[Tuple[str, str]]:
    """Why this booking must be cancelled instead of deleted: (reason code, sentence). None when it can go."""
    paid = compute_trip_paid(trip)
    if paid > 0:
        return "SETTLED_PAYMENTS_ON_LEDGER", (
            f"{trip.client_name}'s booking has ${paid:,.2f} in payments, so it cannot be deleted. "
            "Cancel it from Billing instead, which keeps the accounting record."
        )
    if trip.cancellation_record or any(payment_entry_amount(p) for p in (trip.payment_history if isinstance(trip.payment_history, list) else [])):
        # The payments add up to nothing, but the lines still say who paid what and why it was reversed.
        return "PAYMENT_RECORDS_ON_LEDGER", (
            f"{trip.client_name}'s booking has payment or refund records, so it cannot be deleted. Cancel it instead, which keeps them."
        )
    return None


def remove_booking(db: Session, trip: Any, client: Any) -> None:
    """Deletes a booking that has no money on it, and frees its place, roommate and checklist. The guest's profile stays."""
    unlink_companion(db, trip)
    remove_from_trip(db, trip)
    slug = trip.sanctuary_slug
    db.delete(trip)
    db.flush()
    refresh_spots(db, slug)
    if client:
        refresh_client_totals(db, client)
        if not db.query(CRMTrip.id).filter(CRMTrip.client_id == client.id).first():
            client.total_trips_count, client.total_lifetime_spend = 0, 0.0


def delete_record(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    client, trip = _locate(fields, db)
    if not client and not trip:
        return _failure("No guest or booking matches that request. Nothing was deleted.")
    blocked = booking_delete_block(trip) if trip else None
    if blocked:
        return {
            **_failure(blocked[1]),
            "record_id": trip.crm_trip_id,
            "changes": {"blocked_reason": blocked[0], "paid_amount": compute_trip_paid(trip)},
        }
    label = client.full_name if client else trip.client_name
    record_id = trip.crm_trip_id if trip else client.crm_contact_id
    if trip:
        remove_booking(db, trip, client)
    elif client and not db.query(CRMTrip).filter(CRMTrip.client_id == client.id).count():
        guest_email.forget(db, client.id)
        db.delete(client)
    _audit_copilot(db, admin, "COPILOT_DELETE_RECORD", "crm_trips" if trip else "crm_clients", record_id, {"guest": label})
    db.commit()
    done = f"Removed {label}'s booking ({record_id}). Their guest profile is kept." if trip else f"Removed {label} ({record_id}) from the CRM."
    return _done("CRMRecordDeleted", record_id, f"Removed: {label}", done,
                 {"deleted_guest": label, "record_id": record_id, "status": "REMOVED"})


def split_booking(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    """Divides a shared room into two bookings, each with its own balance."""
    companion_name = _strip_html(fields.get("companion_name"))
    companion_email = str(fields.get("companion_email") or "").strip().lower()
    if not companion_name:
        return _failure("Who is sharing the room? Nothing was split.")
    _, trip = _locate({**fields, "client_name": fields.get("primary_name") or fields.get("client_name")}, db)
    if not trip:
        return _failure(f"No booking was found for '{fields.get('primary_name') or fields.get('client_name') or 'that guest'}'.")
    if (trip.status or "").upper() in _FROZEN_OR_CLOSED:
        return _failure(f"A booking that is {trip.status.replace('_', ' ').lower()} cannot be split.")
    if trip.client_name.strip().lower() == companion_name.lower():
        return _failure("The companion must be someone other than the primary guest.")

    partner = db.query(CRMTrip).filter(CRMTrip.id == trip.companion_trip_id).first() if trip.companion_trip_id else None
    if partner and (partner.status or "").upper() in CANCELLED_STATUSES:
        partner = None
    companion = _find_same_guest(companion_name, companion_email, db)
    same_partner = bool(partner) and (
        partner.client_id == companion.id if companion and companion_email else (partner.client_name or "").strip().lower() == companion_name.lower()
    )
    was_split = "(50% Split" in (trip.title or "")
    if partner and not same_partner:
        return _failure(f"{trip.client_name} already shares with {partner.client_name}. Cancel or delete {partner.client_name}'s booking first. Nothing was split.")
    if same_partner:
        companion = db.query(CRMClient).filter(CRMClient.id == partner.client_id).first()
    if companion and companion.id == trip.client_id:
        return _failure("The companion must be someone other than the primary guest.")
    theirs = partner
    if companion and not theirs:
        theirs = _pick_trip(db.query(CRMTrip).filter(CRMTrip.client_id == companion.id).all(), trip.sanctuary_slug)
        if theirs and (theirs.status or "").upper() in CANCELLED_STATUSES | {"COMPLETED"}:
            theirs = None
    split_together = same_partner and was_split and "(50% Split" in (theirs.title or "")
    if theirs and not split_together and float(theirs.total_investment or 0) > 0:
        # Each has a price of their own. Halving one and copying it to the other would drop what the other owes.
        return _failure(
            f"{theirs.client_name} already has a ${float(theirs.total_investment):,.2f} booking on this retreat, so there is no shared price to divide. "
            "To share a room, pair them as roommates on the Retreats tab. Nothing was split."
        )

    total = round(float(trip.total_investment or 0), 2)
    if split_together:
        total = round(total + float(theirs.total_investment or 0), 2)  # Divide the same package again, not its half.
    elif was_split:
        total = round(total * 2, 2)  # The other half's booking is gone, so this one stands for the whole package again.
    if total <= 0:
        return _failure(f"{trip.client_name}'s booking has no price to split yet.")
    cents = int(round(total * 100))
    share_a, share_b = cents // 2 / 100.0, (cents - cents // 2) / 100.0
    if compute_trip_paid(trip) > share_a + 0.005:
        return _failure(
            f"{trip.client_name} has already paid ${compute_trip_paid(trip):,.2f}, more than a half share of "
            f"${share_a:,.2f}. Refund or reassign that payment before splitting."
        )

    if theirs and compute_trip_paid(theirs) > share_b + 0.005:
        return _failure(f"{theirs.client_name} has already paid more than a half share. Nothing was split.")
    if not theirs and holds_place(trip.status):
        # The roommate becomes a guest of their own, and takes a place of their own.
        lock_cohort(db, trip.sanctuary_slug)
        try:
            require_place(db, trip.sanctuary_slug, companion_email or None, guest=companion_name)
        except HTTPException as refusal:
            return _failure(f"{refusal.detail} Nothing was split.")
    if not companion:
        # Saved together with both bookings below, so a failed split leaves no half-made guest behind.
        companion = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{uuid.uuid4().hex[:8]}",
            full_name=companion_name,
            email=companion_email or f"{re.sub(r'[^a-z0-9]+', '.', companion_name.lower()).strip('.')}.{uuid.uuid4().hex[:4]}@kai-guest.com",
            tags=["KAI_GUEST", "SPLIT_FOLIO_50_50"],
            companion_id=trip.client_id,
            companion_name=trip.client_name,
        )
        db.add(companion)
        db.flush()

    title = re.sub(r"\s*\(50%\s*Split[^)]*\)", "", trip.title or "Retreat Package", flags=re.IGNORECASE).strip()
    trip.title = f"{title} (50% Split, first guest)"
    set_trip_total(trip, share_a)
    if not theirs:
        theirs = CRMTrip(
            id=str(uuid.uuid4()),
            crm_trip_id=f"kai_split_{uuid.uuid4().hex[:6]}",
            client_id=companion.id,
            client_name=companion.full_name,
            client_email=companion.email,
            sanctuary_slug=trip.sanctuary_slug,
            title=f"{title} (50% Split, second guest)",
            dates=trip.dates,
            status="CONFIRMED" if trip.status in ("DEPOSIT_PAID", "CONFIRMED", "IN_PROGRESS") else "PROPOSED_ITINERARY",
            room_tier=trip.room_tier,
            total_investment=share_b,
            deposit_amount=round(share_b * 0.3, 2),
            final_balance=share_b,
            deposit_status="PENDING_CLIENT_AUTHORIZATION",
            final_balance_status="SCHEDULED",
        )
        db.add(theirs)
        db.flush()
    else:
        set_trip_total(theirs, share_b)
    theirs.companion_trip_id, trip.companion_trip_id = trip.id, theirs.id
    refresh_client_totals(db, companion)
    refresh_client_totals(db, db.get(CRMClient, trip.client_id))
    refresh_spots(db, trip.sanctuary_slug)
    _audit_copilot(db, admin, "COPILOT_SPLIT_BOOKING", "crm_trips", trip.id, {"with": theirs.id, "total": total})
    db.commit()
    return _done(
        "CompanionFolioSplit",
        f"{trip.crm_trip_id} / {theirs.crm_trip_id}",
        f"Booking Split: {trip.client_name} & {companion.full_name}",
        f"Split ${total:,.2f} into two bookings: {trip.client_name} (${share_a:,.2f}) and {companion.full_name} (${share_b:,.2f}).",
        {
            "primary_guest": f"{trip.client_name} (${share_a:,.2f} USD)",
            "companion_guest": f"{companion.full_name} (${share_b:,.2f} USD)",
            "combined_package": f"${total:,.2f} USD",
        },
    )


def batch_update(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    operation = str(fields.get("batch_operation") or "").lower()
    settles, signs, confirms = (any(word in operation for word in words) for words in (("settle", "balance"), ("waiver",), ("confirm",)))
    if not (settles or signs or confirms):
        return _failure("That batch action is not available. Nothing was changed.")
    trips = [t for t in db.query(CRMTrip) if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES]
    wanted = {str(i) for i in fields.get("trip_ids") or []}
    slug = str(fields.get("sanctuary_slug") or "").strip().lower()
    if wanted:
        trips = [t for t in trips if t.id in wanted or t.crm_trip_id in wanted]
    elif slug and confirms and not (settles or signs):
        trips = [t for t in trips if (t.sanctuary_slug or "").strip().lower() == slug]
    else:
        return {
            **_failure(
                "Nothing was changed. Payments and signed waivers are recorded only for guests you select: "
                "tick them in the guest list, then run the action."
            ),
            "changes": {"updated_records": 0},
        }
    updated = 0
    if settles:
        for trip in trips:
            client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()
            due = round(float(trip.total_investment or 0) - compute_trip_paid(trip), 2)
            if due > 0 and client:
                correct_paid_total(trip, client, trip.total_investment, db, admin)
                updated += 1
    elif signs:
        for client in db.query(CRMClient).filter(CRMClient.id.in_({t.client_id for t in trips})):
            if client.waiver_status not in ("SIGNED", "EXEMPT"):
                client.waiver_status, client.waiver_signed_at = "SIGNED", datetime.now(timezone.utc)
                updated += 1
    else:
        for trip in trips:
            if trip.status in ("DEPOSIT_PAID", "PROPOSED_ITINERARY"):
                trip.status = "CONFIRMED"
                updated += 1
    _audit_copilot(db, admin, "COPILOT_BATCH_UPDATE", "crm_trips", f"{updated}_records",
                   {"operation": operation[:120], "trip_ids": [t.id for t in trips], "updated": updated})
    db.commit()
    return _done("BatchCrmUpdate", f"batch_{updated}", f"Updated {updated} Guest(s)",
                 f"Updated {updated} of the {len(trips)} guests selected.", {"updated_records": updated})


def expected_commissions(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    trips = [t for t in db.query(CRMTrip) if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES]
    gross = round(sum(float(t.total_investment or 0) for t in trips), 2)
    expected = round(gross * EXPECTED_COMMISSION_PCT / 100, 2)
    return _done(
        "CommissionReconciliation", None, "Expected Commission",
        f"{len(trips)} live bookings worth ${gross:,.2f} would earn about ${expected:,.2f} at {EXPECTED_COMMISSION_PCT}%. "
        "The Billing tab holds the amounts actually invoiced and paid.",
        {"gross_package_sales": f"${gross:,.2f} USD", "expected_commission": f"${expected:,.2f} USD"},
    )


# =============================================================================
# 3. SUPPLIERS, DINING, REVIEWS, PARTNERS, MESSAGES AND CALLS
# =============================================================================

def _required(fields: Fields, **labels: str) -> Optional[Result]:
    missing = [label for key, label in labels.items() if not str(fields.get(key) or "").strip()]
    return _failure(f"Add {' and '.join(missing)} first. Nothing was saved.") if missing else None


def save_supplier(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    error = _required(fields, name="the supplier's name")
    if error:
        return error
    name = _strip_html(fields["name"])
    commission, error = _money(fields.get("commission_rate"), "commission", allow_zero=True)
    if error:
        return error
    values = {
        k: fields.get(k)
        for k in ("category", "contact_name", "email", "phone", "commission_type", "payment_terms", "preferred_tier", "service_description")
        if fields.get(k)
    }
    supplier = db.query(VendorSupplierRecord).filter(
        func.lower(VendorSupplierRecord.name) == name.lower(), VendorSupplierRecord.status != "SAMPLE"
    ).first()
    created = supplier is None
    if created:
        supplier = VendorSupplierRecord(
            id=str(uuid.uuid4()),
            supplier_code=f"kai_sup_{uuid.uuid4().hex[:10]}",
            name=name,
            sanctuary_slug=resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db) or "all",
            commission_rate=0.0,
            payment_terms="Not agreed yet",
            service_description="No description yet.",
            category="UNCATEGORIZED",
            preferred_tier="VETTED_BACKUP",
        )
        db.add(supplier)
    for key, value in values.items():
        setattr(supplier, key, str(value))
    if commission is not None:
        supplier.commission_rate = commission
    _audit_copilot(db, admin, "COPILOT_SAVE_SUPPLIER", "vendor_suppliers", supplier.id, {"name": name})
    db.commit()
    return _done("VendorSupplierRecord", supplier.supplier_code or supplier.id, f"Supplier Saved: {supplier.name}",
                 f"{'Added' if created else 'Updated'} {supplier.name} in the supplier list.", {"name": supplier.name, "category": supplier.category})


def add_dining_spot(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    error = _required(fields, name="the restaurant's name", cuisine_type="its cuisine", distance_from_villa_km="its distance from the villa in km")
    if error:
        return error
    distance, error = _money(fields["distance_from_villa_km"], "distance", allow_zero=True)
    slug, slug_error = _retreat_or_error(fields, db)
    if error or slug_error:
        return error or slug_error
    spot = CuratedDiningSpot(
        id=str(uuid.uuid4()),
        sanctuary_slug=slug,
        name=_strip_html(fields["name"]),
        cuisine_type=str(fields["cuisine_type"]),
        dietary_tags=[str(tag) for tag in fields.get("dietary_tags") or []],
        distance_from_villa_km=distance,
        description=str(fields.get("description") or ""),
        nurse_notes=str(fields.get("nurse_notes") or ""),
    )
    db.add(spot)
    _audit_copilot(db, admin, "COPILOT_ADD_DINING", "curated_dining_spots", spot.id, {"name": spot.name, "sanctuary": slug})
    db.commit()
    return _done("CuratedDiningSpot", spot.id, f"Dining Added: {spot.name}", f"Added {spot.name} to the dining list.", {"name": spot.name, "sanctuary": slug})


def add_review(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    error = _required(fields, guest_name="the guest's name", reflection_text="their own words", rating="their rating", stay_dates="the dates they stayed")
    if error:
        return error
    rating, error = _money(fields["rating"], "rating")
    slug, slug_error = _retreat_or_error(fields, db)
    if error or slug_error:
        return error or slug_error
    if rating > 5:
        return _failure("A rating is between 1 and 5.")
    text = _strip_html(fields["reflection_text"])
    sleep, quiet, care, label = analyze_somatic_sentiment(text, rating)
    review = DestinationReview(
        id=str(uuid.uuid4()),
        sanctuary_slug=slug,
        guest_name=_strip_html(fields["guest_name"]),
        stay_dates=str(fields["stay_dates"]),
        overall_rating=rating,
        deep_sleep_score=sleep,
        quietude_score=quiet,
        clinical_attentiveness_score=care,
        sentiment_label=label,
        review_text=text,
        source="OPERATOR_ENTRY",
        status="PENDING_REVIEW",  # shown on the public site only once its draft is approved
    )
    db.add(review)
    db.add(ActionDraft(
        type="guest_reflection",
        guest_name=review.guest_name,
        content=(
            f"Guest review entered by {admin.full_name}\n"
            f"Guest: {review.guest_name} ({review.stay_dates}) | Rating: {rating:g} of 5\n"
            f"Review: \"{text}\"\n\n"
            "Approving this publishes the review on the public website. Check that these are the guest's own words and that they agreed."
        ),
        status="pending_review",
        target_entity_type="destination_reviews",
        target_entity_id=review.id,
    ))
    _audit_copilot(db, admin, "COPILOT_ADD_REVIEW", "destination_reviews", review.id, {"guest_name": review.guest_name})
    db.commit()
    return _done(
        "DestinationReview", review.id, f"Review Ready to Approve: {review.guest_name}",
        f"Saved {review.guest_name}'s {rating:g}-star review. It goes on the website once you approve it in Drafts.", {"guest_name": review.guest_name},
    )


def add_partner_lead(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    error = _required(fields, business_name="the studio's name")
    if error:
        return error
    lead = StagedLead(
        id=str(uuid.uuid4()),
        business_name=_strip_html(fields["business_name"]),
        **{k: str(fields[k]) if fields.get(k) else None for k in ("category", "contact_name", "email", "location")},
        status="PENDING_APPROVAL",
    )
    db.add(lead)
    _audit_copilot(db, admin, "COPILOT_ADD_PARTNER_LEAD", "staged_leads", lead.id, {"business_name": lead.business_name})
    db.commit()
    return _done("StagedLead", lead.id, f"Partner Lead Added: {lead.business_name}", f"Added {lead.business_name} to the partner leads for review.", {"business_name": lead.business_name})


def stage_group_text(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    from backend.sidecar.services.messaging import stage_campaign_broadcast

    error = _required(fields, message_body="the message")
    if error:
        return error
    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    staged = stage_campaign_broadcast(db, target_segment=str(fields.get("target_segment") or "ALL"), message_template=str(fields["message_body"]), sanctuary_slug=slug)
    if not staged:
        return _failure("No guest booked on that retreat has a phone number on file, so there is nobody to text.")
    _audit_copilot(db, admin, "COPILOT_PREPARE_GROUP_TEXT", "sms_dispatches", staged[0].id, {"sanctuary": slug, "prepared": len(staged)})
    db.commit()
    return _done("SmsDispatch", staged[0].id, f"{len(staged)} Texts Prepared", f"Prepared {len(staged)} texts for your approval. Nothing was sent.", {"prepared": len(staged)})


def schedule_call(fields: Fields, db: Session, admin: AdminPrincipal) -> Result:
    error = _required(fields, start_time="a date and time")
    if error:
        return error
    try:
        start = datetime.fromisoformat(str(fields["start_time"]).replace("Z", "+00:00"))
        office = ZoneInfo(OFFICE_TIMEZONE)
        start = start.astimezone(office) if start.tzinfo else start.replace(tzinfo=office)  # typed in Houston
        minutes = int(fields.get("duration_minutes") or 20)
    except ValueError:
        return _failure("That date and time could not be read. Nothing was added.")
    if not 5 <= minutes <= 600:
        return _failure("A calendar entry lasts between 5 minutes and 10 hours.")
    guest = _strip_html(fields.get("target_name")) or None
    title = _strip_html(fields.get("title")) or f"Call with {guest}" if guest or fields.get("title") else "Call"
    event = CalendarEvent(
        id=str(uuid.uuid4()),
        title=title,
        sanctuary_slug=resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db),
        category=str(fields.get("category") or "CONSULTATION"),
        start_time=as_utc(start),
        end_time=as_utc(start) + timedelta(minutes=minutes),
        guest_name=guest,
        location=str(fields.get("location") or "") or None,
        notes=str(fields.get("notes") or "") or None,
    )
    db.add(event)
    _audit_copilot(db, admin, "COPILOT_SCHEDULE_EVENT", "calendar_events", event.id, {"title": title, "start_time": start.isoformat()})
    db.commit()
    return _done("CalendarEvent", event.id, f"Scheduled: {title}", f"Added “{title}” on {start:%B %d, %Y at %I:%M %p} Houston time.", {"event": title, "start_time": start.isoformat()})


_ACTIONS: Dict[str, Callable[[Fields, Session, AdminPrincipal], Result]] = {
    "smart_paste_extract": import_pasted_booking,
    "attendee_row": add_guest,
    "guest_intake": add_guest,
    "client_form": add_guest,
    "trip_builder": add_guest,
    "split_companion_folio": split_booking,
    "batch_crm_update": batch_update,
    "reconcile_commissions": expected_commissions,
    "delete_crm_record": delete_record,
    "vendor_supplier": save_supplier,
    "curated_dining": add_dining_spot,
    "somatic_review": add_review,
    "partner_lead": add_partner_lead,
    "broadcast_sms": stage_group_text,
    "calendar_event": schedule_call,
    "crm_mutation": update_record,
    "update_crm_record": update_record,
}


def run_record_action(proposal: Fields, db: Session, admin: Optional[Any] = None) -> Result:
    """Runs one approved action. The more specific of its two names wins, so a deletion is never read as an update."""
    fields = {**(proposal.get("payload") or {}), **(proposal.get("fields") or {})}
    if proposal.get("target_id") and not fields.get("target_id"):
        fields["target_id"] = proposal["target_id"]
    names = [str(n or "").strip().lower() for n in (fields.get("action_subtype"), proposal.get("action_type"), proposal.get("form_type"))]
    generic = ("crm_mutation", "update_crm_record")
    known = [n for n in names if n in _ACTIONS and n not in generic] or [n for n in names if n in generic]
    if not known:
        if "vax_import" in names:
            return _failure("Paste the confirmation text into Paste VAX on the Guests page. A reservation number alone does not say who is travelling.")
        return _failure("The assistant cannot do that yet. Nothing was changed.")
    return _ACTIONS[known[0]](fields, db, _ensure_admin(admin))


# =============================================================================
# 4. RECOGNISING A REQUEST
# =============================================================================

def _proposal(form_type: str, title: str, summary: str, fields: Fields, *, tab: str, url: str, action_type: Optional[str] = None) -> Fields:
    return {
        "form_type": form_type,
        "action_type": action_type or form_type,
        "form_title": title,
        "action_title": title,
        "target_tab": tab,
        "target_url": url,
        "fields": fields,
        "payload": fields,
        "summary": summary,
        "requires_approval": True,
        "approval_required": True,
        "executed": False,
    }


def _screen(title: str, command: Fields) -> Fields:
    """Opens a screen. It changes no record, so it needs no approval."""
    return {
        **_proposal("crm_ui_command", title, title, command, tab=str(command.get("crm_tab") or "crm"), url="/portal/crm"),
        "requires_approval": False,
        "approval_required": False,
        "executed": True,
    }


def _name_after(message: str, words: str) -> Optional[str]:
    match = re.search(rf"\b(?:{words})\b(?:\s+(?:row|lead|studio|partner))*(?:\s+(?:for|called|named))?\s*[:\"']?\s*([^,'\".\n]+)", message, re.IGNORECASE)
    return match.group(1).strip() or None if match else None


_SUPPLIER_CATEGORIES = (
    ("TRANSPORTATION_CHAUFFEUR", ("chauffeur", "driver", "transport", "van", "suburban")),
    ("AIR_CHARTER", ("flight", "charter", "helicopter")),
    ("ORGANIC_CATERING", ("food", "catering", "caterer", "kitchen", "farm", "chef")),
    ("WELLNESS_SOMATIC", ("sound", "bowl", "breath", "yoga", "wellness", "massage", "acupuncture")),
    ("MEDICAL_EMERGENCY", ("clinic", "doctor", "medical", "hospital")),
    ("TOUR_EXCURSION", ("cenote", "tour", "excursion", "hike", "dive")),
    ("LODGING_VILLA", ("villa", "hotel", "resort", "lodging")),
)


def detect_proposal(message: str, sanctuary_slug: Optional[str], db: Optional[Session], active_guest: Optional[str] = None) -> Optional[Fields]:
    """
    Describes the change a message asks for, for the operator to approve. It covers what the toolkit's planner does not,
    fills in only what the message says, and saves nothing.
    """
    text = message.strip()
    lower = text.lower()

    def said(*phrases: str) -> bool:
        return any(phrase in lower for phrase in phrases)

    paste = re.match(r"^/(?:paste|vax)\b\s*", text, re.IGNORECASE)
    body = text[paste.end():] if paste else text
    looks_forwarded = len(body) > 85 and bool(_FLIGHT.search(body)) and bool(re.search(EMAIL_PATTERN, body))
    if looks_forwarded or (paste and len(body.split()) > 3):
        read = read_pasted_booking(body)
        missing = _missing_from_booking(read)
        if not missing:
            price = f"${read['total_investment']:,.2f} total" + (f", ${read['amount_paid']:,.2f} paid" if read.get("amount_paid") else ", no payment stated")
            details = ", ".join(str(v) for v in (price, read.get("flight_number"), read.get("dietary_requirements")) if v)
            return _proposal(
                "smart_paste_extract", f"Save Pasted Booking: {read['client_name']}",
                f"{read['client_name']} ({read['email']}): {details}.",
                {"raw_text": body, "sanctuary_slug": sanctuary_slug}, tab="crm", url="/portal/crm",
            )
        return _screen(f"Open Paste VAX. The text does not say {' or '.join(missing)}, so add it there", {"open_modal": "vax"})
    if paste or said("import vax", "pull vax", "vax reservation", "vax booking", "vax package", "vax importer", "vax modal", "launch vax"):
        return _screen("Open Paste VAX", {"open_modal": "vax"})

    if lower.endswith("?"):
        return None

    if lower.startswith("/split") or ("split" in lower and said("folio", "roommate", "companion", "50/50", "booking")):
        pair = re.search(r"([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+)+)(?:'s)?.*?\b(?:with|and)\s+([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+)*)", text)
        companion = pair.group(2) if pair else (re.search(r"\bwith\s+([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+)*)", text) or [None, None])[1]
        primary = pair.group(1) if pair else active_guest
        if not primary or not companion:
            return None if not lower.startswith("/split") else _screen("Open Retreats to split a shared room", {"crm_tab": "cohorts"})
        email = re.search(EMAIL_PATTERN, text)
        return _proposal(
            "split_companion_folio", f"Split Booking: {primary} & {companion}",
            f"Divide {primary}'s booking in half with {companion}. Each then has their own balance.",
            {"primary_name": primary, "companion_name": companion, **({"companion_email": email.group(0).lower()} if email else {})},
            tab="billing", url="/portal/crm",
        )

    if re.search(r"^(?:please\s+)?(?:delete|remove|erase)\b", lower) and not said("tag", "note", "diet", "task", "draft"):
        named = re.sub(r"^(?:please\s+)?(?:delete|remove|erase)\s+|\s+from\b.*$|\b(?:guest|client|booking|trip|record|reservation)\b|'s\b", "", text, flags=re.IGNORECASE).strip(" .!")
        client, trip = _find_client_and_trip({"client_name": named}, db) if db is not None and named else (None, None)
        if not client:
            return None
        return _proposal(
            "crm_mutation", f"Delete {client.full_name}",
            f"Delete {client.full_name}'s {'booking for ' + str(trip.title) if trip else 'profile'}. This cannot be undone. A booking with payments is never deleted.",
            {"action_subtype": "delete_crm_record", "target_id": trip.id if trip else client.id, "client_name": client.full_name},
            action_type="delete_crm_record", tab="crm", url="/portal/crm",
        )

    if said("/vendor", "add vendor", "new vendor", "add supplier", "new supplier", "register vendor", "register supplier", "create supplier", "create vendor"):
        name = _name_after(text, r"vendor(?:\s+add)?|supplier(?:\s+add)?")
        if not name:
            return None
        name = re.sub(r"^add\s+|\s+(?:in|for|at)\s+.*$|\s+\d+(?:\.\d+)?\s*%.*$", "", name, flags=re.IGNORECASE).strip()
        rate = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
        fields = {
            "name": name,
            "category": next((c for c, words in _SUPPLIER_CATEGORIES if any(re.search(rf"\b{w}", lower) for w in words)), None),
            "sanctuary_slug": sanctuary_slug,
            "commission_rate": float(rate.group(1)) if rate else None,
        }
        fields = {k: v for k, v in fields.items() if v is not None}
        return _proposal("vendor_supplier", f"Add Supplier: {name}", f"Add {name} to the supplier list{f' at {rate.group(1)}% commission' if rate else ''}. Contact details can be added there.", fields, tab="vendors", url="/portal/vendors")

    if said("/attendee", "attendee row", "add row"):
        name = re.sub(r"^/?attendee\b\s*|\b(?:add|create|new)\s+(?:a\s+)?(?:new\s+)?(?:attendee\s+)?row\b\s*|^\s*(?:for|called|named)\s+", "", text, flags=re.IGNORECASE)
        name = re.sub(rf"^(?:for|called|named)\s+|[,(<]?\s*{EMAIL_PATTERN}.*$|[,.].*$", "", name, flags=re.IGNORECASE).strip() or active_guest
        email = re.search(EMAIL_PATTERN, text)
        fields = {"name": name, "email": email.group(0).lower() if email else None, "sanctuary_slug": sanctuary_slug}
        fields = {k: v for k, v in fields.items() if v}
        return _proposal("attendee_row", f"Add Guest: {name or 'name needed'}", f"Add {name or 'a guest'} to the CRM.{'' if email else ' Their email is needed first.'}", fields, tab="attendees", url="/portal/crm")

    if said("add partner lead", "new partner lead", "register partner studio", "create partner lead"):
        name = _name_after(text, r"lead|studio")
        if name:
            return _proposal("partner_lead", f"Add Partner Lead: {name}", f"Add {name} to the partner leads for review.", {"business_name": name}, tab="leads", url="/portal/leads")

    if said("/broadcast", "/sms", "broadcast sms", "send cohort sms", "send group sms", "sms cohort", "sms group"):
        body_match = re.search(r":\s*(.+)$|\b(?:saying|that says)\s+(.+)$", text, re.IGNORECASE | re.DOTALL)
        if body_match:
            words = (body_match.group(1) or body_match.group(2)).strip()
            return _proposal("broadcast_sms", "Prepare Group Text", f"Prepare this text for every guest on the retreat with a phone number, for your approval: “{words}”", {"message_body": words, "sanctuary_slug": sanctuary_slug}, tab="messaging", url="/portal/campaigns")

    if re.search(r"\b(?:schedule|book)\b.*\b(?:call|consultation|massage|bodywork|spa)\b", lower):
        dated = normalize_voice_transcript(text)
        day = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", dated)
        clock = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lower) or re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)()\b", lower)
        if day and clock:
            hour = int(clock.group(1)) % 12 + (12 if clock.group(3) == "pm" else 0) if clock.group(3) else int(clock.group(1))
            guest = re.search(r"\b(?:with|for)\s+([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+)*)", text)
            spa = said("massage", "bodywork", "spa")
            name = guest.group(1) if guest else active_guest
            start = f"{day.group(1)}T{hour:02d}:{int(clock.group(2) or 0):02d}:00"
            fields = {
                "title": f"{'Spa session' if spa else 'Call'}{f' with {name}' if name and not spa else f' for {name}' if name else ''}",
                "target_name": name, "start_time": start, "duration_minutes": 60 if spa else 20,
                "category": "SPA_BODYWORK" if spa else "CONSULTATION", "sanctuary_slug": sanctuary_slug,
            }
            return _proposal("calendar_event", f"Schedule: {fields['title']}", f"Add “{fields['title']}” to the calendar on {start.replace('T', ' at ')[:-3]}.", {k: v for k, v in fields.items() if v}, tab="calendar", url="/portal")

    for words, tab, url, title in (
        (("/route", "calculate route", "plan route", "route calculator"), "routes", "/portal/travel-logistics?tab=routes", "Open the Route Calculator"),
        (("/dining", "add dining", "new dining", "add restaurant", "new restaurant"), "dining", "/portal/travel-logistics?tab=dining", "Open the Dining List"),
        (("add review", "new review", "guest reflection", "record review"), "reviews", "/portal/travel-logistics?tab=reviews", "Open Guest Reviews"),
        (("open billing folio", "view billing folio", "open folio", "/folio"), "billing", "/portal/crm", "Open Billing"),
    ):
        if said(*words):
            command = {"crm_tab": "billing"} if tab == "billing" else {"route": url}
            return {**_screen(title, command), "target_tab": tab, "target_url": url}
    return None
