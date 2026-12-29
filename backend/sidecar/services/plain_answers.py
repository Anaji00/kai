"""
Answers to the questions staff ask in everyday words: who still owes, who is missing a flight, how many places are left.

Every answer is counted from the records at that moment, with or without the AI service, and changes nothing.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.services.cohort_capacity import CLOSED_COHORT_STATUSES, DEFAULT_CAPACITY, listed_cohorts, occupied_places
from backend.sidecar.services.copilot_toolkit import resolve_cohort_slug, resolve_guest_candidates
from backend.sidecar.services.crm_ledger import balance_due, compute_trip_paid
from backend.sidecar.services.guest_profile import days_until, guest_history, next_birthday, parse_date, parse_trip_window
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES, NOT_YET_AGREED_STATUSES
from backend.sidecar.services.missing_items import has_flight, long_day, missing_items, trip_window

LIST_LIMIT = 12
QUIET_DAYS = 30

HOW_TO: Tuple[Tuple[str, str], ...] = (
    (r"undo|take back|mistake", "After you save something here, press Undo on the notice at the bottom. You can also write “undo that” within 24 hours. Payments, cancellations and deletions are not undone this way; correct those on the guest's page."),
    (r"\b(?:guest|client|person|contact)s?\b.*\b(?:duplicate|twice|merge)|duplicate|merge", "Open Guests & Bookings and choose Duplicates. You see both profiles side by side before anything is joined."),
    (r"\badd\b.*\b(?:guest|client|person|contact)|new guest", "Write it here, for example: “New inquiry from Tom Hall, tom@mail.com, interested in Cozumel”. Or open Guests & Bookings and press New guest."),
    (r"payment|paid|deposit|zelle", "Write “Anna paid $500 by Zelle” here, or open the guest and choose Billing. You see the amount before it is saved."),
    (r"cancel|refund", "Open Guests & Bookings, choose Billing, pick the guest and open Cancellation. It shows what would be refunded before anything is saved."),
    (r"\bbook|trip|reservation", "Write “Book Tom Hall into Cozumel” here, or open Guests & Bookings and press New booking."),
    (r"remind|task|follow.?up", "Write “Remind me to call Anna on Friday” here. It shows up under Today on that day."),
    (r"email|message|letter|write to|whatsapp", "Write “Email Anna about her flight” here. The message waits under Drafts until someone reads and approves it."),
    (r"flight", "Paste the airline's confirmation with Paste confirmation, or write “Anna's flight is AA1234, landing at 2:15pm” here."),
    (r"room", "Write “Move Anna to the king room” here, or change the room in the guest table."),
    (r"retreat|places|capacity", "Open Guests & Bookings and choose Retreats. You can add a retreat there or change its number of places."),
    (r"automat", "Open Settings and choose Automations. Each one can be switched on or off."),
)
WHAT_I_CAN_DO = (
    "Write to me the way you would write to a colleague. For example:\n"
    "- “Called Anna, she is vegetarian and wants a quiet room. Remind me on Friday.”\n"
    "- “Marcus paid $200 by Zelle”\n"
    "- “Who is missing a flight?”\n"
    "- “What does Anna still need?”\n"
    "- “Send Anna the packing list”\n"
    "You see what will be saved before it is saved, and messages to guests wait for your approval."
)


@dataclass
class Answer:
    text: str
    followups: List[str] = field(default_factory=list)


@dataclass
class _Booking:
    trip: CRMTrip
    client: Optional[CRMClient]
    cohort: Optional[SanctuaryCohort]
    start: Optional[date]
    end: Optional[date]


def _bookings(db: Session, slug: Optional[str], today: date) -> List[_Booking]:
    """Agreed bookings, soonest first. Past ones stay in, because money can still be owed on them."""
    clients = {c.id: c for c in db.query(CRMClient)}
    cohorts = {(c.slug or "").lower(): c for c in db.query(SanctuaryCohort)}
    found = []
    for trip in db.query(CRMTrip):
        status, place = (trip.status or "").upper(), (trip.sanctuary_slug or "").lower()
        if status in (INACTIVE_TRIP_STATUSES - {"COMPLETED"}) | NOT_YET_AGREED_STATUSES or (slug and place != slug):
            continue
        cohort = cohorts.get(place)
        found.append(_Booking(trip, clients.get(trip.client_id), cohort, *trip_window(trip, cohort)))
    return sorted(found, key=lambda b: (b.start or date.max, b.trip.client_name or ""))


def _coming(bookings: List[_Booking], today: date) -> List[_Booking]:
    return [b for b in bookings if (b.trip.status or "").upper() != "COMPLETED" and (b.end is None or b.end >= today)]


def _list(rows: List[str]) -> str:
    more = len(rows) - LIST_LIMIT
    return "\n".join(f"- {row}" for row in rows[:LIST_LIMIT]) + (f"\n- and {more} more" if more > 0 else "")


def _people(count: int) -> str:
    return "1 guest" if count == 1 else f"{count} guests"


def _when(booking: _Booking, today: date) -> str:
    if not booking.start:
        return booking.trip.title
    days = days_until(booking.start, today)
    away = "there now" if days <= 0 else "tomorrow" if days == 1 else f"in {days} days"
    return f"{booking.trip.title}, {away}"


def _first(name: Optional[str]) -> str:
    return (name or "").split(" ")[0]


# ──── Questions about everyone ────

def _who_owes(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    owing = [(b, balance_due(b.trip)) for b in _bookings(db, slug, today) if balance_due(b.trip) > 0]
    if not owing:
        return Answer("Nobody owes anything right now.")
    owing.sort(key=lambda row: -row[1])
    total = sum(amount for _, amount in owing)
    rows = [f"{b.trip.client_name}: ${amount:,.2f} of ${float(b.trip.total_investment or 0):,.2f} ({_when(b, today)})" for b, amount in owing]
    return Answer(f"{_people(len(owing))} still {'owes' if len(owing) == 1 else 'owe'} ${total:,.2f} in total:\n{_list(rows)}", [f"Email {owing[0][0].trip.client_name} about the balance"])


def _who_lacks(key: str, words: str, done: str) -> Callable[..., Answer]:
    def answer(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
        coming = _coming(_bookings(db, slug, today), today)
        lacking = [b for b in coming if any(i.key == key for i in missing_items(b.trip, b.client, b.cohort, today))]
        if not coming:
            return Answer("There are no confirmed guests coming up, so there is nothing to check.")
        if not lacking:
            return Answer(done)
        rows = [f"{b.trip.client_name} ({_when(b, today)})" for b in lacking]
        return Answer(f"{_people(len(lacking))} {words}:\n{_list(rows)}", [f"What does {lacking[0].trip.client_name} still need?"])
    return answer


_FOODS = r"nut|peanut|shellfish|fish|egg|dairy|lactose|milk|gluten|celiac|wheat|soy|sesame|vegan|vegetarian|pescatarian|kosher|halal|pork|meat|strawberr\w*"


def _who_eats(db: Session, slug: Optional[str], today: date, lo: str) -> Answer:
    """Looks only at what guests said about food, never at their health notes."""
    asked = list(dict.fromkeys(re.findall(rf"\b({_FOODS})(s?)\b", lo)))
    named, said = [word for word, _ in asked], " or ".join(word + plural for word, plural in asked)
    told = [(b, (b.client.dietary_requirements or "").strip()) for b in _coming(_bookings(db, slug, today), today) if b.client]
    if named:
        rows = [f"{b.trip.client_name}: {diet} ({b.trip.title})" for b, diet in told if any(re.search(rf"\b{word}", diet.lower()) for word in named)]
        what = f"mention {said}"
    else:
        rows = [f"{b.trip.client_name}: {diet} ({b.trip.title})" for b, diet in told if diet and not re.fullmatch(r"(?i)\W*(?:none|no|nothing|n/?a)\b[^,;]*", diet)]
        what = "told us about food or allergies"
    unknown = sum(not diet for _, diet in told)
    note = f"\n\n{_people(unknown)} {'has' if unknown == 1 else 'have'} not told us about food yet, so ask before you rely on this." if unknown else ""
    if not rows:
        return Answer(f"No guest coming up {'mentions ' + said if named else 'has told us about food or allergies'}.{note}")
    return Answer(f"{_people(len(rows))} {what if len(rows) != 1 else what.replace('mention', 'mentions')}:\n{_list(rows)}{note}", ["Who has not told us about food?"] if unknown else [])


def _places(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    rows = []
    for cohort in listed_cohorts(db):
        start, end = parse_trip_window(cohort.dates)
        if slug and (cohort.slug or "").lower() != slug or not slug and end and end < today:
            continue
        size = int(cohort.capacity_limit or DEFAULT_CAPACITY)
        taken = occupied_places(db, cohort.slug)
        closed = (cohort.status or "").strip().upper() in CLOSED_COHORT_STATUSES
        state = "closed" if closed else "full" if taken >= size else f"{size - taken} of {size} places left"
        rows.append((start or date.max, f"{cohort.title}: {state}"))
    if not rows:
        return Answer("There are no retreats coming up.")
    lines = [line for _, line in sorted(rows)]
    return Answer(f"{lines[0]}." if len(lines) == 1 else f"Places left:\n{_list(lines)}")


def _money(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    bookings = _bookings(db, slug, today)
    agreed = sum(float(b.trip.total_investment or 0) for b in bookings)
    paid = sum(compute_trip_paid(b.trip) for b in bookings)
    owed = sum(balance_due(b.trip) for b in bookings)
    where = f" for {bookings[0].trip.title}" if slug and bookings else ""
    return Answer(
        f"Collected so far{where}: ${paid:,.2f}. Still to come: ${owed:,.2f}. That is from {len(bookings)} "
        f"confirmed {'booking' if len(bookings) == 1 else 'bookings'} worth ${agreed:,.2f}. Cancelled bookings and inquiries are not counted.",
        ["Who still owes money?"],
    )


def _quiet(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    rows = []
    for b in _coming(_bookings(db, slug, today), today):
        last = guest_history(b.client, [b.trip], today)["last_contacted_at"] if b.client else None
        since = days_until(today, datetime.fromisoformat(last.replace("Z", "+00:00")).date()) if last else None
        if since is None or since >= QUIET_DAYS:
            rows.append((-(since if since is not None else 9999), f"{b.trip.client_name}: {'no contact logged' if since is None else f'{since} days ago'} ({_when(b, today)})"))
    if not rows:
        return Answer(f"You have been in touch with every guest coming up in the last {QUIET_DAYS} days.")
    return Answer(f"No call or message in the last {QUIET_DAYS} days with {_people(len(rows))}:\n{_list([row for _, row in sorted(rows)])}")


def _arrivals(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    dated = [b for b in _coming(_bookings(db, slug, today), today) if b.start and b.start >= today]
    if not dated:
        return Answer("Nobody with set dates is arriving yet.")
    rows = [f"{b.trip.client_name}: {long_day(b.start)}, {b.trip.title}{'' if has_flight(b.trip) else ' (no flight yet)'}" for b in dated]
    return Answer(f"Next to arrive:\n{_list(rows)}")


def _birthdays(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    rows = sorted((day, c.full_name) for c in db.query(CRMClient) if (day := next_birthday(c.date_of_birth, today)) and days_until(day, today) <= 30)
    return Answer(f"Birthdays in the next 30 days:\n{_list([f'{name}: {day:%B} {day.day}' for day, name in rows])}" if rows else "No birthdays in the next 30 days.")


def _roommates(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    rows = [f"{b.trip.client_name} ({b.trip.title})" for b in _coming(_bookings(db, slug, today), today) if b.client and b.client.seeking_roommate and not b.client.companion_id]
    return Answer(f"Looking for a roommate:\n{_list(rows)}" if rows else "Nobody coming up is looking for a roommate.")


def _first_today(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    from backend.sidecar.routers.crm_today import get_crm_today

    steps = get_crm_today(db)["next_steps"]
    if not steps:
        return Answer("Nothing is waiting for you right now.")
    rows = [f"{step['title']}. {step['why']}." for step in steps[:5]]
    return Answer("Start with these:\n" + "\n".join(f"{n}. {row}" for n, row in enumerate(rows, 1)) + ("\n\nThe full list is under Today." if len(steps) > 5 else ""))


def _headcount(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    coming = _coming(_bookings(db, slug, today), today)
    by_retreat = Counter(b.trip.title for b in coming)
    if not coming:
        return Answer("No confirmed guests are coming up.")
    return Answer(f"{_people(len(coming))} confirmed and coming up:\n{_list([f'{title}: {count}' for title, count in by_retreat.items()])}", ["Who is arriving next?"])


def _this_week(db: Session, slug: Optional[str], today: date, _: str) -> Answer:
    week = today + timedelta(days=7)
    arriving = [f"{b.trip.client_name} arrives {long_day(b.start)}, {b.trip.title}" for b in _coming(_bookings(db, slug, today), today) if b.start and today <= b.start <= week]
    open_tasks = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.status.in_(["OPEN", "SNOOZED"])).all()
    due = sorted(((day, t) for t in open_tasks if (day := parse_date(t.due_date)) and day <= week), key=lambda row: row[0])
    tasks = [f"{t.title}{f' ({t.client_name})' if t.client_name and t.client_name not in t.title else ''}, {'late since' if day < today else 'due'} {long_day(day)}" for day, t in due]
    parts = [f"{heading}:\n{_list(rows)}" for heading, rows in (("Arriving", arriving), ("To do", tasks)) if rows]
    return Answer("In the next 7 days.\n\n" + "\n\n".join(parts) if parts else "Nobody arrives and no task is due in the next 7 days.", ["What should I do first today?"])


_WHO = r"\b(?:who|which guests?|which people|anyone|anybody|everyone who|how many (?:guests|people))\b"
_NOT = r"(?:not|n't|never|no|missing|without|still|needs?|lacks?|waiting)"

_QUESTIONS: Tuple[Tuple[str, Callable[..., Answer]], ...] = (
    (r"\bwhat (?:should|do|can|must) (?:i|we) (?:do|start|work|tackle)\b(?!.*\bto\b.*\?)|\bwhere (?:do|should) (?:i|we) start\b|\bwhat(?:'s| is) (?:most )?(?:urgent|first|next)\b", _first_today),
    (rf"{_WHO}.*(?:\bowes?\b|\bowing\b|{_NOT}.*\b(?:paid|pay|payment|balance|deposit)\b)", _who_owes),
    (rf"{_WHO}.*(?:{_NOT}.*\bflights?\b|\bflights?\b.*\bmissing\b)", _who_lacks("flight", "coming up without a flight on file", "Every guest coming up has a flight on file.")),
    (rf"{_WHO}.*{_NOT}.*\b(?:waivers?|signed)\b", _who_lacks("waiver", "coming up without a signed waiver", "Every guest coming up has signed the waiver.")),
    (rf"{_WHO}.*{_NOT}.*\bpassports?\b", _who_lacks("passport", "coming up without a valid passport on file", "Every guest coming up has a valid passport on file.")),
    (rf"{_WHO}.*{_NOT}.*\b(?:medical(?:ly)?|health|cleared|clearance)\b", _who_lacks("medical", "coming up with a health form still to review", "Every guest coming up has been cleared.")),
    (rf"{_WHO}.*{_NOT}.*\b(?:food|diets?|allerg\w+)\b(?!.*\bto\b)", _who_lacks("diet", "coming up who have not told us about food or allergies", "Every guest coming up has told us about food and allergies.")),
    (rf"{_WHO}.*\b(?:allerg\w+|eats?|diets?|dietary|{_FOODS})", _who_eats),
    (rf"{_WHO}.*(?:{_NOT}.*\b(?:talk\w*|spok\w*|speak|contact\w*|heard|hear|call\w*|reach\w*|touch)\b|\bquiet\b)", _quiet),
    (rf"\bbirthdays?\b.*\b(?:next|soon|coming|this|who|any)\b|(?:{_WHO}|when|any|upcoming|next)\b.*\bbirthdays\b|{_WHO}.*\bbirthday\b", _birthdays),
    (rf"{_WHO}.*\broommates?\b", _roommates),
    (r"\bhow many (?:guests|people|clients|bookings)\b", _headcount),
    (r"\bwhat(?:'s| is|s)? (?:happening|going on|coming up|on|planned|due)\b(?: (?:this|next|in the next) (?:week|7 days|few days)| soon|\W*$)", _this_week),
    (rf"{_WHO}.*\b(?:arriv\w+|coming|next|travell?ing)\b", _arrivals),
    (r"\bhow (?:many|much) (?:\w+ )?(?:places?|spots?|seats?|space|openings?)\b|\b(?:places?|spots?|seats?|space) (?:are |is )?(?:left|open|free|available)\b|\bis .{3,40} (?:full|sold out)\b|\b(?:which|any) retreats?\b.*\b(?:open|space|places?|spots?|full)\b", _places),
    (r"\bhow much (?:money |cash )?(?:have we|did we|has been|have you|is still|are we)\b.*\b(?:collect\w*|made|make|taken|take|received|receive|owed|paid|come in|earned)\b|\btotal (?:collected|received)\b", _money),
)


# ──── Questions about one guest ────

_NEEDS = r"\bwhat(?:'s| is| does| do|s)?\b.*\b(?:still need|need(?:s|ed)?|missing|outstanding|left to do|left for)\b|\bis\b.{2,40}\b(?:ready|all set)\b|\bwhat (?:else )?(?:is|are) (?:we|they) waiting (?:for|on)\b"
_ARRIVES = r"\bwhen\b.*\b(?:arriv\w*|com(?:e|es|ing)|travel\w*|land\w*|trip|retreat|get there)\b"


def _guest(message: str, db: Session, context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    found = resolve_guest_candidates(message, db, guest_context=context)
    return found if found["status"] == "matched" and found.get("trip") else None


def _profile(message: str, db: Session, context: Optional[Dict[str, Any]], today: date) -> Optional[Answer]:
    """Where a guest stands, for "show me Anna", "find Marcus" and "call her"."""
    found = resolve_guest_candidates(message, db, guest_context=context)
    if found["status"] != "matched":
        return None
    client, trip = found["client"], found.get("trip")
    rows = [f"Phone: {client.phone or 'not on file'}", f"Email: {client.email or 'not on file'}"]
    if trip:
        cohort = next((c for c in db.query(SanctuaryCohort) if (c.slug or "").lower() == (trip.sanctuary_slug or "").lower()), None)
        start, _ = trip_window(trip, cohort)
        needs = [item.staff for item in missing_items(trip, client, cohort, today)]
        rows += [f"Booking: {trip.title}{f', arriving {long_day(start)}' if start else ''}", f"Still needed: {', '.join(needs) if needs else 'nothing'}"]
    else:
        rows.append("Booking: none yet")
    return Answer(f"{client.full_name}:\n{_list(rows)}", [f"Email {client.full_name}"])


def _about_guest(message: str, lo: str, db: Session, context: Optional[Dict[str, Any]], today: date) -> Optional[Answer]:
    needs = re.search(_NEEDS, lo)
    if not needs and not re.search(_ARRIVES, lo):
        return None
    found = _guest(message, db, context)
    if not found:
        return None
    trip, client = found["trip"], found["client"]
    cohort = next((c for c in db.query(SanctuaryCohort) if (c.slug or "").lower() == (trip.sanctuary_slug or "").lower()), None)
    start, end = trip_window(trip, cohort)
    if not needs:
        if not start:
            return Answer(f"{client.full_name}'s dates are not set yet. The booking says “{trip.dates}”.")
        flight = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
        # Some bookings keep the airline's code in the flight number too.
        number, airline = str(flight.get("flight_number") or ""), str(flight.get("airline") or "")
        lands = " ".join(filter(None, ["" if airline and number.startswith(airline) else airline, number, f"landing at {flight['arrival_time']}" if flight.get("arrival_time") else ""]))
        days = days_until(start, today)
        away = f", in {days} days" if days > 1 else ", tomorrow" if days == 1 else ", today" if days == 0 else ""
        verb = "arrives" if days >= 0 else "arrived"
        return Answer(f"{client.full_name} {verb} on {long_day(start)}{away}, for {trip.title}. {f'Flight: {lands}.' if lands else 'There is no flight on file yet.'}")
    items = missing_items(trip, client, cohort, today)
    if not items:
        return Answer(f"{client.full_name} has everything in place for {trip.title}.")
    rows = _list([item.staff[0].upper() + item.staff[1:] for item in items])
    asks = [f"Write {client.full_name} an email asking for what is missing"] if any(item.guest for item in items) else []
    return Answer(f"{client.full_name} still needs, for {trip.title}:\n{rows}", asks)


def answer(message: str, db: Session, guest_context: Optional[Dict[str, Any]], sanctuary_slug: Optional[str], today: date) -> Optional[Answer]:
    """The answer to an everyday question, or None when this is not one of them."""
    lo = " ".join(message.replace("’", "'").lower().split()).strip()
    lo = re.sub(r"\b(has|have|did|does|is|are|was)nt\b", r"\1n't", lo)
    if len(lo) > 200:
        return None
    if re.search(r"^(?:what|how) (?:can|do) you (?:do|help)|^help\W*$|\bwhat can i (?:ask|say|write)\b", lo):
        return Answer(WHAT_I_CAN_DO, ["What should I do first today?", "Who still owes money?"])
    if re.search(r"^(?:so |ok |and )?(?:how (?:do|can|would|should) (?:i|we)|how to|where (?:do|can) (?:i|we)|where is the)\b", lo) and not re.search(r"\bwhere (?:do|should) (?:i|we) start\b", lo):
        return next((Answer(text) for words, text in HOW_TO if re.search(words, lo)), None)

    if re.fullmatch(r"(?:hi|hello|hey|good (?:morning|afternoon|evening))(?: (?:kai|there))?\W*", lo):
        return Answer("Hello. Ask me something, or tell me what happened with a guest.", ["What should I do first today?", "What can you do?"])
    if re.fullmatch(r"(?:ok(?:ay)?,? )?(?:thanks?(?: you)?|cheers|great|perfect)(?: (?:so much|a lot|kai))?\W*", lo):
        return Answer("You're welcome.")
    if re.fullmatch(r"(?:please )?(?:(?:show me|show|find|look up|who is|who's|tell me about|call|phone|ring)\s+)(?:[a-z'\-]+)(?:\s+[a-z'\-]+){0,2}[.?!]*", lo) and (profile := _profile(message, db, guest_context, today)):
        return profile

    slug = resolve_cohort_slug(message, db=db, default=None)
    for pattern, reply in _QUESTIONS:
        if re.search(pattern, lo):
            return reply(db, (slug or sanctuary_slug or "").lower() or None, today, lo)
    return _about_guest(message, lo, db, guest_context, today)
