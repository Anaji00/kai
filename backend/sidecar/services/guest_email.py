"""
Keeps each guest's emails on the guest's page, so nobody has to copy them over.

Letters from Kai ask for answers to two addresses: the staff mailbox, as before, and `GUEST_REPLIES_EMAIL`, which the
email service (Resend) receives. Kai reads that second mailbox when someone opens Today, and once a day.
Staff can add the address to Bcc, or forward an email to it, to put any other email on file.

An email only adds a line to the guest's timeline. Facts found in it (a flight, a passport date) are suggested, and
staff save them. Anyone can write to this address, so nothing in an email is ever acted on by itself.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import formataddr, getaddresses, parseaddr
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import requests
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import OperatorUser
from backend.sidecar.models import CRMAutomationSetting, CRMClient, CRMTrip, GuestEmail
from backend.sidecar.services.crm_ledger import serialized
from backend.sidecar.services.email_agent import _strip_html_email
from backend.sidecar.services.guest_profile import trim_activity_log

logger = logging.getLogger("kai_guest_email")

SETTING_KEY = "guest_email"
API = "https://api.resend.com/emails/receiving"
CHECK_EVERY = timedelta(minutes=1)
MOST_PER_CHECK = 20  # the live server stops a request after a minute
BODY_LIMIT = 8000
SHOWN_DAYS = 30
KEEP_UNKNOWN_DAYS = 60

CONNECTED = "connected"
NO_KEY = "The email service is not set up on this server, so Kai cannot read guest emails."
SEND_ONLY = "The email key on this server may only send. To log guest emails, replace RESEND_API_KEY with a key that has full access."
UNREACHABLE = "The mailbox could not be read just now. Kai tries again by itself."


class MailboxError(Exception):
    """`str()` of it is shown to staff."""


# ──── Reading the mailbox ────

def _get(path: str = "", **params: Any) -> Dict[str, Any]:
    try:
        res = requests.get(f"{API}{path}", params=params, headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"}, timeout=10)
        if res.status_code in (401, 403):
            raise MailboxError(SEND_ONLY)
        if res.status_code == 404:
            return {}
        res.raise_for_status()
        return res.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Guest mailbox could not be read: %s", type(exc).__name__)
        raise MailboxError(UNREACHABLE) from exc


def _new_ids(db: Session) -> List[str]:
    """Everything received since the last check, oldest first."""
    found: List[str] = []
    after: Dict[str, str] = {}
    for _ in range(5):
        page = _get(limit=100, **after)
        ids = [row["id"] for row in page.get("data") or []]
        known = {i for (i,) in db.query(GuestEmail.provider_id).filter(GuestEmail.provider_id.in_(ids))} if ids else set()
        found += [i for i in ids if i not in known]
        if known or not ids or not page.get("has_more"):
            break
        after = {"after": ids[-1]}
    return found[::-1]


def _headers(mail: Dict[str, Any]) -> Dict[str, str]:
    raw = mail.get("headers") or {}
    return {str(k).lower(): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _addresses(*values: Any) -> List[str]:
    flat = [str(v) for value in values for v in (value if isinstance(value, list) else [value]) if v]
    return list(dict.fromkeys(address.lower() for _, address in getaddresses(flat) if "@" in address))


_QUOTE_START = re.compile(
    r"^\s*(?:>.*|on\b.{5,200}\bwrote:\s*|-{2,}\s*original message\s*-{2,}.*|_{10,}\s*|from:\s.+)$", re.IGNORECASE
)
_FORWARDED = re.compile(r"^[\s>*]*from:[\s*]*(.+)$", re.IGNORECASE | re.MULTILINE)


def _text(mail: Dict[str, Any]) -> str:
    return (str(mail.get("text") or "").strip() or _strip_html_email(str(mail.get("html") or ""))).replace("\r\n", "\n").replace("\x00", "")


def without_quotes(text: str) -> str:
    """What the person wrote, without the earlier emails underneath."""
    # Some programs break "On <date>, <name> <address>\nwrote:" over two lines.
    joined = re.sub(r"(?im)^(on\b[^\n]{5,200})\n([^\n]{0,80}\bwrote:)[ \t]*$", r"\1 \2", text)
    kept: List[str] = []
    for line in joined.split("\n"):
        if _QUOTE_START.match(line):
            break
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip() or text.strip()


def _is_automatic(headers: Dict[str, str]) -> bool:
    """Out-of-office notes, bounces and newsletters are not a guest writing."""
    return (
        headers.get("auto-submitted", "no").strip().lower() != "no"
        or headers.get("precedence", "").strip().lower() in ("bulk", "list", "junk", "auto_reply")
        or "x-autoreply" in headers or "x-autorespond" in headers or "list-unsubscribe" in headers
    )


def _staff_addresses(db: Session) -> Set[str]:
    written = [settings.KAREENA_ROUTING_EMAIL, settings.ARMAAN_ROUTING_EMAIL, settings.RESEND_REPLY_TO_EMAIL]
    return set(_addresses(written)) | {(email or "").lower() for (email,) in db.query(OperatorUser.email)}


def _guests_with(db: Session, addresses: Iterable[str]) -> List[CRMClient]:
    wanted = [a for a in addresses if a]
    return db.query(CRMClient).filter(func.lower(CRMClient.email).in_(wanted)).all() if wanted else []


def _received_at(mail: Dict[str, Any]) -> datetime:
    try:
        moment = datetime.fromisoformat(str(mail.get("created_at")).replace("Z", "+00:00"))
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _sender_confirmed(mail: Dict[str, Any]) -> Optional[bool]:
    checks = mail.get("authentication")
    if not isinstance(checks, dict):
        return None
    results = {name: str(checks.get(name) if not isinstance(checks.get(name), dict) else checks[name].get("result") or "").lower() for name in ("spf", "dkim", "dmarc")}
    if results["dmarc"] in ("pass", "fail"):
        return results["dmarc"] == "pass"
    return True if "pass" in (results["dkim"], results["spf"]) else False if "fail" in results.values() else None


def _file(db: Session, provider_id: str, mail: Dict[str, Any], staff: Set[str]) -> GuestEmail:
    """Decides whose email it is and puts it on that guest's timeline."""
    headers = _headers(mail)
    sender_name, sender = parseaddr(str(mail.get("from") or headers.get("from") or ""))
    sender = sender.lower()
    recipients = _addresses(mail.get("to"), mail.get("cc"), headers.get("to"), headers.get("cc"))
    text = _text(mail)
    message_id = str(mail.get("message_id") or "").strip()[:255] or None
    row = GuestEmail(
        provider_id=provider_id, message_id=message_id, direction="IN", from_name=sender_name[:128], from_address=sender[:255],
        subject=" ".join(str(mail.get("subject") or "").split())[:255] or "No subject",
        received_at=_received_at(mail), sender_confirmed=_sender_confirmed(mail), status="IGNORED", client_ids=[],
    )
    own_domain = settings.GUEST_REPLIES_EMAIL.rpartition("@")[2].lower()
    copy = message_id and db.query(GuestEmail.id).filter(GuestEmail.message_id == message_id, GuestEmail.status != "IGNORED").first()
    if not sender or copy or _is_automatic(headers) or (sender.endswith(f"@{own_domain}") and sender not in staff):
        return row  # letters Kai sent are on the timeline already

    if sender in staff:
        guests = _guests_with(db, [r for r in recipients if r not in staff])
        original = _FORWARDED.search(text)
        if guests:
            row.direction = "OUT"
        elif original:
            name, address = parseaddr(original[1].replace("*", "").replace("[mailto:", "<").replace("]", ">").strip())
            row.from_name, row.from_address = name[:128], address.lower()[:255]
            row.sender_confirmed = None
            guests = _guests_with(db, [address.lower()])
            rest = text[original.end():]
            # The other header lines of the forwarded email come first, then an empty line.
            text = re.sub(r"\A(?:[\s>*]*[\w-]{2,12}:[^\n]*\n)+", "", rest.lstrip("\n"))
    else:
        guests = _guests_with(db, [sender])
    row.body = without_quotes(text)[:BODY_LIMIT]
    row.status = "UNKNOWN" if not guests else "LOGGED"
    if guests:
        put_on_timeline(row, guests)
    return row


def put_on_timeline(row: GuestEmail, guests: List[CRMClient]) -> None:
    """A couple may share one address. The email is then on both pages."""
    incoming = row.direction == "IN"
    who = row.from_name or row.from_address
    for guest in guests:
        entry = {
            "id": f"email_{row.provider_id}", "category": "EMAIL", "direction": "INBOUND" if incoming else "OUTBOUND",
            "summary": f"Email from {guest.full_name}: {row.subject}" if incoming else f"Email to {guest.full_name}: {row.subject}",
            "details": row.body, "operator_name": guest.full_name if incoming else who,
            "timestamp": row.received_at.replace(tzinfo=timezone.utc).isoformat(),
        }
        if row.sender_confirmed is False:
            entry["summary"] += " (sender not confirmed)"
        guest.activity_log = trim_activity_log([entry, *(guest.activity_log or [])])
    row.client_ids = [g.id for g in guests]
    row.status = "LOGGED"
    # What staff wrote themselves needs no reading.
    row.read_at = None if incoming else datetime.now(timezone.utc).replace(tzinfo=None)


# ──── Checking, and what the screens show ────

def _setting(db: Session) -> CRMAutomationSetting:
    return db.get(CRMAutomationSetting, SETTING_KEY) or CRMAutomationSetting(key=SETTING_KEY, enabled=True)


def is_on(db: Session) -> bool:
    return bool(_setting(db).enabled)


def _note(db: Session, result: str) -> None:
    setting = _setting(db)
    setting.last_run_at, setting.last_result = datetime.now(timezone.utc).replace(tzinfo=None), result[:256]
    db.add(setting)
    db.commit()


def check_mailbox(db: Session, force: bool = False) -> str:
    """Files whatever arrived since the last check. Returns what happened, in words for staff."""
    if not settings.RESEND_API_KEY:
        return NO_KEY
    with serialized(db, SETTING_KEY):
        setting = _setting(db)
        db.expire_all()
        last = setting.last_run_at
        if not force and last and datetime.now(timezone.utc).replace(tzinfo=None) - last < CHECK_EVERY:
            db.commit()
            return setting.last_result or ""
        try:
            filed = 0
            staff = _staff_addresses(db)
            problem = None
            for provider_id in _new_ids(db)[:MOST_PER_CHECK]:
                try:
                    row = _file(db, provider_id, _get(f"/{provider_id}"), staff)
                except MailboxError as exc:
                    problem = str(exc)
                    break  # the rest keeps its order and is read next time
                db.add(row)
                db.flush()
                filed += row.status == "LOGGED"
            old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=KEEP_UNKNOWN_DAYS)
            # The text of an email from a stranger is not kept for ever. The row stays, so it is not read again.
            db.query(GuestEmail).filter(GuestEmail.status == "UNKNOWN", GuestEmail.received_at < old).update({"status": "IGNORED", "body": ""})
            result = problem or (f"{filed} {'email' if filed == 1 else 'emails'} logged" if filed else "No new emails")
        except MailboxError as exc:
            result = str(exc)
        _note(db, result)
    return result


def problem(db: Session) -> Optional[str]:
    """Why emails are not being logged, or None when they are."""
    if not settings.RESEND_API_KEY:
        return NO_KEY
    last = _setting(db).last_result
    return last if last in (NO_KEY, SEND_ONLY, UNREACHABLE) else None


def guest_reply_to(db: Session) -> List[str]:
    """Where guests' answers go: always the staff mailbox, and Kai's too once it is known to be read."""
    addresses = [settings.RESEND_REPLY_TO_EMAIL]
    setting = _setting(db)
    if setting.enabled and setting.last_run_at and problem(db) in (None, UNREACHABLE):
        addresses.append(formataddr(("KAI Wellness Retreats", settings.GUEST_REPLIES_EMAIL)))
    return addresses


_ABOUT_OTHERS = re.compile(
    r"\b(?:my|our) (?:sister|brother|husband|wife|partner|friend|mother|mom|mum|father|dad|daughter|son|cousin|aunt|uncle|fianc\w+|boyfriend|girlfriend|"
    r"colleague|roommate|kids?|children)\b|\b(?:he|she|his|her|their|they)\b|\bif\b|\b(?:might|maybe|thinking|considering)\b", re.IGNORECASE)
_SUGGESTED = {
    "upsert_client": {"dietary_requirements", "append_dietary", "passport_expiry", "phone", "seeking_roommate"},
    "update_trip": {"flight_number", "flight_airline", "airline", "arrival_time"},
}


def _as_note(sentence: str) -> str:
    """"My flight is AA1234" the way staff would write it down."""
    for mine, theirs in ((r"\bI['’]m\b", "she is"), (r"\bI am\b", "she is"), (r"\bI['’]ve\b", "she has"), (r"\bI have\b", "she has"), (r"\bI\b", "she"), (r"\bmy\b", "her"), (r"\bme\b", "her")):
        sentence = re.sub(mine, theirs, sentence, flags=re.IGNORECASE if mine.startswith(r"\bm") else 0)
    return sentence


def suggestion(db: Session, row: GuestEmail) -> Optional[Dict[str, Any]]:
    """
    Facts about the guest in an email, as changes for staff to save. Only plain statements about the writer count,
    and never money, health, a signature or an email address.
    """
    from backend.sidecar.services.copilot_toolkit import _parse_single_clause, present_steps, resolve_guest_candidates
    from backend.sidecar.services.plain_notes import _CLAUSE_END, _profile_facts, _step

    if row.direction != "IN" or row.sender_confirmed is False or len(row.client_ids or []) != 1:
        return None
    client = db.get(CRMClient, row.client_ids[0])
    if not client:
        return None
    context = {"client_id": client.id, "active_guest_name": client.full_name}
    found = resolve_guest_candidates("her booking", db, guest_context=context)
    trip: Optional[CRMTrip] = found.get("trip") if found.get("status") == "matched" else None
    who = {"client_id": client.id, "client_name": client.full_name}
    facts: Dict[str, Any] = {}
    flight: Dict[str, Any] = {}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", row.body or ""):
        if not sentence.strip() or len(sentence) > 400 or "?" in sentence or _ABOUT_OTHERS.search(sentence):
            continue
        note = _as_note(sentence.strip().rstrip("!"))
        facts.update({k: v for k, v in _profile_facts(note).items() if k in _SUGGESTED["upsert_client"]})
        for clause in filter(None, (part.strip() for part in re.split(_CLAUSE_END, note))):
            if trip and re.search(r"\b(?:flight|fly|flying|land|landing|lands|arriv\w+)\b", clause, re.IGNORECASE):
                read = _parse_single_clause(clause, db, {"client": client, "trip": trip, "candidates": []}, None, guest_context=context)
                if read and read.get("tool_name") == "update_trip" and read["fields"].get("client_id") == client.id:
                    flight.update({k: v for k, v in read["fields"].items() if k in _SUGGESTED["update_trip"] and v})
    saved = (client.dietary_requirements or "").lower()
    if saved and facts.get("dietary_requirements") == "No allergies":
        facts.pop("dietary_requirements")  # never offered as a way to wipe an allergy that is on file
    if facts.get("dietary_requirements") and all(part.strip().lower() in saved for part in facts["dietary_requirements"].split(",")):
        facts.pop("dietary_requirements")
    if "dietary_requirements" not in facts:
        facts.pop("append_dietary", None)
    for name in ("passport_expiry", "phone", "seeking_roommate"):
        if name in facts and str(getattr(client, name) or "") == str(facts[name]):
            facts.pop(name)
    on_file = trip.smart_flight if trip and isinstance(trip.smart_flight, dict) else {}
    same = lambda a, b: re.sub(r"\W", "", str(a or "")).lower() == re.sub(r"\W", "", str(b or "")).lower()  # noqa: E731
    if flight and all(same(value, on_file.get({"flight_airline": "airline"}.get(name, name))) for name, value in flight.items()):
        flight = {}
    steps = []
    if facts:
        steps.append(_step("upsert_client", f"Update {client.full_name}", {**who, **facts}))
    if flight and trip:
        steps.append(_step("update_trip", f"Flight for {client.full_name}", {**who, "trip_id": trip.id, **flight}))
    return present_steps(steps, row.subject, db)["form_fill_proposal"] if steps else None


def _row(db: Session, row: GuestEmail, names: Dict[str, str], suggest: bool) -> Dict[str, Any]:
    guests = [{"id": i, "name": names[i]} for i in row.client_ids or [] if i in names]
    return {
        "id": row.id, "from_name": row.from_name, "from_address": row.from_address, "subject": row.subject, "body": row.body or "",
        "received_at": row.received_at.replace(tzinfo=timezone.utc).isoformat(), "sender_confirmed": row.sender_confirmed,
        "guests": guests, "proposal": suggestion(db, row) if suggest else None,
    }


def overview(db: Session) -> Dict[str, Any]:
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=SHOWN_DAYS)
    recent = db.query(GuestEmail).filter(GuestEmail.received_at >= since).order_by(GuestEmail.received_at.desc())
    unread = recent.filter(GuestEmail.status == "LOGGED", GuestEmail.read_at.is_(None)).limit(20).all()
    unknown = recent.filter(GuestEmail.status == "UNKNOWN").limit(50).all()
    names = {i: name for i, name in db.query(CRMClient.id, CRMClient.full_name)}
    setting = _setting(db)
    return {
        "address": settings.GUEST_REPLIES_EMAIL, "enabled": bool(setting.enabled), "problem": problem(db),
        "last_checked_at": setting.last_run_at.replace(tzinfo=timezone.utc).isoformat() if setting.last_run_at else None,
        "unread": [_row(db, row, names, True) for row in unread], "unknown": [_row(db, row, names, False) for row in unknown],
    }


def move_to(db: Session, old_id: str, new_id: str) -> None:
    """Two profiles were joined: emails of the one that goes now belong to the one that stays."""
    for row in db.query(GuestEmail).filter(GuestEmail.status == "LOGGED"):
        if old_id in (row.client_ids or []):
            row.client_ids = list(dict.fromkeys(new_id if i == old_id else i for i in row.client_ids))


def forget(db: Session, client_id: str) -> None:
    """A guest is deleted, and so is the text of their emails. An email of a couple stays with the other person."""
    for row in db.query(GuestEmail).filter(GuestEmail.status == "LOGGED"):
        if client_id in (row.client_ids or []):
            row.client_ids = [i for i in row.client_ids if i != client_id]
            if not row.client_ids:
                row.status, row.body = "IGNORED", ""


def mark_read(row: GuestEmail) -> None:
    row.read_at = datetime.now(timezone.utc).replace(tzinfo=None)


def assign(db: Session, row: GuestEmail, client_id: str) -> Tuple[bool, Optional[CRMClient]]:
    """Files an email from an unknown address under the guest staff picked."""
    client = db.get(CRMClient, client_id)
    if not client or row.status != "UNKNOWN":
        return False, client
    put_on_timeline(row, [client])
    return True, client
