"""
Reads what staff write after a call or a message, in their own words, and turns it into the changes to save.

"Called Anna, she's vegetarian and seeking a roommate. Remind me Tuesday." becomes a note, two facts and a task.
Only what the text says is used. Nothing is saved from here: every step goes back to the operator to approve.
"""
import re
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.sidecar.services.copilot_records import _DIETS, _PHONE, EMAIL_PATTERN
from backend.sidecar.services.copilot_toolkit import (
    ToolTier,
    _ask_for,
    _build_disambiguation,
    _cohort_row,
    _extract_iso_date,
    _parse_single_clause,
    ask_which,
    execute_universal_action,
    name_the_guest,
    normalize_voice_transcript,
    present_steps,
    resolve_cohort_slug,
    resolve_guest_candidates,
)
from backend.sidecar.services.guest_profile import parse_date
from backend.sidecar.services.undo import last_change

_THEY = r"(?:she|he|they)"
_SPOKE = r"called|phoned|rang|spoke|talked|chatted|emailed|texted|messaged|whats?app(?:ed|'d)|wrote|met|had a (?:call|chat|meeting)|got off the phone|heard (?:back )?from"
# "Called her" and "Priya emailed" report a contact. "Call her" and "email her" ask for one.
_REPORT = re.compile(
    rf"^(?:(?:i|we|just|kareena|armaan|have|had|i've|we've)\s+)*(?:{_SPOKE})\b"
    rf"|^(?:{_THEY}|[a-z'\-]+(?:\s+[a-z'\-]+)?)\s+(?:just\s+)?(?:called|phoned|rang|emailed|texted|messaged|wrote|told|said|mentioned|replied|whatsapped|wants|would like|prefers|asked|likes|hopes)\b",
    re.IGNORECASE,
)
_KIND = (("WHATSAPP", r"whats?app|texted|messaged"), ("EMAIL", r"emailed|wrote|replied"), ("MEETING", r"\bmet\b|meeting"), ("CALL", r"called|phoned|rang|spoke|talked|chatted|call|phone|chat"))
_QUESTION = re.compile(r"\?\s*$|^(?:who|what|when|where|which|why|how|is|are|does|do|did|can|could|has|have you|should|will)\b", re.IGNORECASE)
_COMMAND = re.compile(
    r"^(?:please|can you|could you)\b|^(?:add|assign|book|call|cancel|change|check|complete|create|delete|draft|email|export|find|give|list|log|make|mark|merge|message|move|"
    r"open|pair|promote|put|record|refund|remind|remove|reply|schedule|send|set|show|snooze|split|switch|take|tell|text|undo|update|upgrade|whatsapp|write)\b",
    re.IGNORECASE,
)
_RELATIVE = r"sister|brother|husband|wife|partner|friend|mother|mom|mum|father|dad|daughter|son|cousin|aunt|uncle|fianc[eé]e?|boyfriend|girlfriend|colleague"
_NAME = r"[A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){0,2}"
_COMPANION = re.compile(rf"\b(?:coming|travell?ing|going|bringing|sharing|staying|joined by)\b[^.;,]{{0,25}}?\b(?:her|his|their)\s+(?:{_RELATIVE}),?\s+({_NAME})")
_DATE = r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|(?:[A-Za-z]{3,9}\.?\s+\d{1,2}|\d{1,2}\s+[A-Za-z]{3,9})(?:st|nd|rd|th)?,?\s+\d{4})"
_PASSPORT = re.compile(rf"\bpassport\b[^.;]{{0,40}}?\b(?:expir\w+|valid|good|runs out|until|to)\b[^.;\d]{{0,20}}?{_DATE}", re.IGNORECASE)
_NEW_THOUGHT = (
    r"she|he|they|her|his|their|i|we|wants?|needs?|is|has|would|will|seeking|looking|flight|flying|passport|waiver|remind|follow|"
    r"arriv\w+|landing|lands|coming|travell?ing|paid|signed|call|email|send|please|phone"
)
_FACT_TOOLS = {"toggle_client_compliance", "record_payment", "update_trip"}

_CLAUSE_END = r"[;,]|\.(?:\s+|$)|\s+and\s+(?=(?:she|he|they|her|his|their|paid|sent|signed|flight)\b)"

Step = Dict[str, Any]


def _step(tool: str, title: str, fields: Dict[str, Any], tier: ToolTier = ToolTier.TIER_B_CRM_WRITE) -> Step:
    return {"tool_name": tool, "tier": tier, "low_risk": tool in ("log_client_activity", "create_advisor_task"), "title": title, "fields": fields}


def _spoken_date(text: str) -> Optional[str]:
    """A date as staff type it: "May 2nd 2031" as well as 5/2/2031."""
    plain = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", text.replace(",", " ").replace(".", " "))
    plain = re.sub(r"^([A-Za-z]+)\s+(\d{1,2})\s+(\d{4})$", r"\1 \2, \3", " ".join(plain.split()))
    day = parse_date(plain)
    return day.isoformat() if day else None


def _denied(text: str, start: int) -> bool:
    return bool(re.search(r"(?:\bnot?\b|n't\b|\bno longer\b|\bnever\b|\bwithout\b)[^.;,]{0,20}$", text[:start].lower().replace("’", "'")))


def _diet(text: str) -> Optional[str]:
    found = [label for label, words in _DIETS[:5] if (m := re.search(rf"\b(?:{words})\b", text, re.IGNORECASE)) and not _denied(text, m.start())]
    # "Nuts, eggs and milk, she lands at 2" is three foods: better one word too many than an allergy left out.
    allergy = re.search(rf"\ballergic to\s+(.+?)(?=[.;]|\s*,?\s*(?:\b(?:and|but|so)\s+)?\b(?:{_NEW_THOUGHT})\b|$)", text, re.IGNORECASE)
    if allergy and not _denied(text, allergy.start()):
        found.append(f"Allergic to {allergy[1].strip(' ,')}")
    if not found and re.search(r"\b(?:no|not|without|isn't|doesn't have)\b[^.;,]{0,15}\b(?:allergies|allergic to anything)\b", text.replace("’", "'"), re.IGNORECASE):
        return "No allergies"
    return ", ".join(found) or None


def _profile_facts(message: str) -> Dict[str, Any]:
    facts: Dict[str, Any] = {}
    lo = message.lower().replace("’", "'")
    diet = _diet(message)
    if diet:
        facts.update(dietary_requirements=diet, append_dietary=True)
    passport = _PASSPORT.search(message)
    expiry = _spoken_date(passport[1]) if passport else None
    if expiry:
        facts["passport_expiry"] = expiry
    companion = _COMPANION.search(message)
    if companion and not _denied(message, companion.start()):
        facts["companion_name"] = companion[1]
    roommate = re.search(r"\b(?:seek\w*|look\w* for|wants?|needs?|would like|open to|happy (?:to have|with))\s+(?:a |another |to (?:share with|find) a )?roommate\b", lo)
    if roommate:
        facts["seeking_roommate"] = not _denied(lo, roommate.start())
    if re.search(r"\b(?:phone|number|cell|mobile)\b", lo) and (phone := re.search(_PHONE, message)):
        facts["phone"] = phone[1].strip()
    if re.search(r"\b(?:new|change\w*|update\w*|correct|her|his|their) e-?mail(?: address)?\b", lo) and (email := re.search(EMAIL_PATTERN, message)):
        facts["email"] = email[0].lower()
    return facts


def _room_step(message: str, guest: Dict[str, Any], db: Session) -> Optional[Step]:
    """"Move her to a king room": the retreat's own room with that word in its name."""
    wanted = re.search(
        r"\b(?:mov\w+|chang\w+|switch\w*|upgrad\w+|put)\b.{0,40}?\b(?:to|in|into)\s+(?:a |an |the )?((?:[\w\-]+\s+){1,4})(room|suite|villa|pavilion)\b", message, re.IGNORECASE
    )
    trip = guest.get("trip")
    if not wanted or not trip:
        return None
    cohort = _cohort_row(trip.sanctuary_slug or "", db)
    rooms = [str(t["name"]) for t in (cohort.room_tiers if cohort else None) or [] if isinstance(t, dict) and t.get("name")]
    words = wanted[1].lower().split()
    matching = [room for room in rooms if all(re.search(rf"\b{re.escape(word)}\b", room.lower()) for word in words)]
    if not rooms:  # the retreat has no room list, so the room is saved as it was typed
        matching = [f"{wanted[1].strip().capitalize()} {wanted[2].lower()}"]
    name = guest["client"].full_name
    if len(matching) == 1:
        return _step("update_trip", f"Change room for {name}", {"client_id": guest["client"].id, "client_name": name, "trip_id": trip.id, "room_tier": matching[0]})
    options = [{"label": room, "reply_text": f"Change room for {name} to {room}"} for room in (matching or rooms)[:6]]
    return _ask_for(f"Which room should **{name}** have?", options)


def _new_inquiry(message: str, normalized: str, db: Session, today: date) -> Optional[Dict[str, Any]]:
    if not re.search(r"\bnew (?:inquiry|enquiry|lead|request|contact)\b|\b(?:inquiry|enquiry) from\b", message, re.IGNORECASE):
        return None
    named = re.search(rf"\b(?:from|lead|contact|inquiry|enquiry|request)[:,]?\s+(?:from\s+)?({_NAME})", message)
    if not named:
        return _ask_for("Who is the inquiry from? Write their name, and an email or phone number if you have one.")
    name, email, phone = named[1], re.search(EMAIL_PATTERN, message), re.search(_PHONE, message)
    fields = {"full_name": name, "notes": message.strip()}
    if email:
        fields["email"] = email[0].lower()
    if phone:
        fields["phone"] = phone[1].strip()
    slug = resolve_cohort_slug(message, db=db)
    cohort = _cohort_row(slug, db) if slug else None
    about = f" about {cohort.title}" if cohort else ""
    return {"steps": [
        _step("upsert_client", f"Add {name}", fields),
        _step("create_advisor_task", f"Task: Reply to {name}", {
            "client_name": name, "title": f"Reply to {name}{about}", "due_date": today.isoformat(), "assigned_to": "Kareena Islam", "priority": "HIGH",
        }),
    ]}


def _reminder(normalized: str, guest: Dict[str, Any]) -> Optional[Step]:
    asked = re.search(r"\b(?:remind me|call (?:her|him|them) back|follow up|check (?:in|back)(?: with (?:her|him|them))?|ring (?:her|him|them) back)\b([^.;]*)", normalized, re.IGNORECASE)
    if not asked or _denied(normalized, asked.start()):
        return None
    due = _extract_iso_date(asked[0])
    remind = asked[0].lower().startswith("remind me")
    if not remind and not due:
        return None
    name = guest["client"].full_name
    what = re.sub(r"^\s*(?:to|about)\s+", "", re.sub(r"\s*\b(?:(?:on|by|before|next)\s+)?\d{4}-\d{2}-\d{2}\b", "", asked[1])).strip(" ,.") if remind else ""
    title = name_the_guest(f"{what[0].upper()}{what[1:]}", name) if what else f"Call {name} back" if "back" in asked[0].lower() and "call" in asked[0].lower() else f"Follow up with {name}"
    fields = {"client_id": guest["client"].id, "client_name": name, "title": title[:140], "due_date": due, "assigned_to": "Kareena Islam", "priority": "NORMAL"}
    if guest.get("trip"):
        fields["trip_id"] = guest["trip"].id
    return _step("create_advisor_task", f"Task: {title[:48]}", fields)


def _letter(lo: str) -> Optional[str]:
    if not re.search(r"\b(?:send|write|draft|email|stage|prepare)\b", lo):
        return None
    if re.search(r"\bpacking (?:list|guide)\b|\bwhat to pack\b", lo):
        return "draft_packing_guide"
    if re.search(r"\bwelcome (?:letter|email|message|note)\b", lo):
        return "draft_welcome"
    if re.search(r"\bthank[- ]?you (?:letter|email|message|note)\b|\bafter[- ]the[- ]retreat (?:letter|email)\b", lo):
        return "draft_post_retreat_arc"
    return None


def read_note(
    message: str,
    db: Session,
    guest_context: Optional[Dict[str, Any]],
    sanctuary_slug: Optional[str],
    admin: Any,
    today: date,
    auto_run_low_risk: bool = False,
) -> Optional[Dict[str, Any]]:
    """The reply for a note or an everyday request this module understands, or None to let the other tools read it."""
    text = message.strip()
    lo = " ".join(text.lower().replace("’", "'").split())

    if re.fullmatch(r"(?:please |can you |oops,? )?(?:undo|revert|take (?:that|it|this) back)(?: (?:that|it|this|the last (?:one|change|thing)))?[.!?]*", lo):
        entry = last_change(db, admin) if admin else None
        if not entry:
            return {"handled": True, "safety_tier": ToolTier.TIER_A_READ_NAV.value, "executed": True, "steps": [], "form_fill_proposal": None,
                    "response_text": "There is nothing from the last 24 hours that I can undo. Payments, cancellations and deletions are corrected on the guest's page."}
        return present_steps([_step("undo_change", f"Undo: {entry.title}", {"undo_id": entry.id})], text, db, admin)

    if _QUESTION.search(text) and not lo.startswith(("can you", "could you")):
        return None
    normalized = normalize_voice_transcript(text, today=today)
    inquiry = _new_inquiry(text, normalized, db, today)
    if inquiry:
        return ask_which(inquiry["disambiguation"], normalized) if "disambiguation" in inquiry else present_steps(inquiry["steps"], normalized, db, admin)

    report = bool(_REPORT.search(lo))
    letter = None if report else _letter(lo)
    cancels = re.search(r"\bcancel(?:s|led|ling|ing)?\b(?! policy| fee)", lo) and re.search(r"\b(?:booking|trip|reservation|retreat|stay|place|spot|her|him|them|wants to|needs to)\b", lo) and "task" not in lo
    facts = _profile_facts(text)
    room = re.search(r"\b(?:room|suite|villa|pavilion)\b", lo) and not re.search(r"\blog\b", lo)
    if not (report or letter or cancels or facts or room):
        return None

    # "Coming with her sister Laura" is about the guest, not about another Laura on file.
    about = _COMPANION.sub("", text)
    guest = resolve_guest_candidates(re.split(r"[,.;:]", about, maxsplit=1)[0] if report else about, db, guest_context=guest_context)
    if guest["status"] == "not_found" and report:
        guest = resolve_guest_candidates(about, db, guest_context=guest_context)
    if guest["status"] == "ambiguous":
        return ask_which(_build_disambiguation(text, guest["candidates"]), normalized)
    if guest["status"] != "matched":
        return None
    client, trip = guest["client"], guest.get("trip")
    who = {"client_id": client.id, "client_name": client.full_name}

    if letter:
        return present_steps([_step("stage_trip_letter", f"Write to {client.full_name}", {**who, "trip_id": trip.id if trip else None, "letter": letter}, ToolTier.TIER_C_EXTERNAL_DRAFT)], normalized, db, admin)

    steps: List[Step] = []
    not_done: List[str] = []
    loose = False
    reminder = _reminder(normalized, guest) if report or facts else None
    if report or facts:
        for clause in filter(None, (part.strip() for part in re.split(_CLAUSE_END, normalized))):
            read = _parse_single_clause(clause, db, {"client": client, "trip": trip, "candidates": []}, sanctuary_slug, guest_context={"client_id": client.id, "active_guest_name": client.full_name})
            if read and read.get("tool_name") in _FACT_TOOLS and read["fields"].get("client_id") == client.id:
                steps.append(read)
            elif _COMMAND.search(clause) and not _profile_facts(clause):
                if not (reminder and re.match(r"remind|call|follow|check|ring", clause, re.IGNORECASE)):
                    not_done.append(clause)
            elif not _profile_facts(clause) and not (reminder and _reminder(clause, guest)):
                loose = True
    if facts:
        steps.insert(0, _step("upsert_client", f"Update {client.full_name}", {**who, **facts}))
    if report or loose:  # words that are no fact on their own are kept too, so nothing typed is lost
        kind = next(kind for kind, words in (*_KIND, ("NOTE", "")) if re.search(words, lo.split(",")[0] if "," in lo else lo)) if report else "NOTE"
        steps.insert(0, _step("log_client_activity", f"Save a note about {client.full_name}", {**who, "activity_type": kind, "summary": text}))
    if reminder:
        steps.append(reminder)
    if not report and room and not facts and not cancels:
        change = _room_step(text, guest, db)
        if not change:
            return None
        if "disambiguation" in change:
            return ask_which(change["disambiguation"], normalized)
        steps.append(change)

    how_to_cancel = ""
    if cancels:
        policy = execute_universal_action("calculate_cancellation_policy", {**who, "trip_id": trip.id}, db, admin) if trip else {}
        terms = f" {policy['summary']}" if policy.get("success") else ""
        how_to_cancel = (
            f"I have not cancelled {client.full_name}'s booking, because that also settles the refund and frees the place. "
            f"To do it, open Guests & Bookings, choose Billing, pick the guest and open Cancellation.{terms}"
        )
    if not steps:
        return {"handled": True, "safety_tier": ToolTier.TIER_A_READ_NAV.value, "executed": True, "steps": [], "form_fill_proposal": None, "response_text": how_to_cancel}
    left_out = [f"Not done, so please ask for it on its own: \"{clause}\"" for clause in not_done if not cancels] + ([how_to_cancel] if how_to_cancel else [])
    return present_steps(steps, normalized, db, admin, auto_run_low_risk, "".join(f"\n\n{line}" for line in left_out))


def keep_as_note(message: str, db: Session, guest_context: Optional[Dict[str, Any]], admin: Any) -> Dict[str, Any]:
    """For a box on a guest's page: text nothing else understood is offered as a note. A request is never taken as one."""
    text = message.strip()
    client_id = (guest_context or {}).get("client_id")
    if client_id and not _QUESTION.search(text) and not _COMMAND.search(text):
        name = str((guest_context or {}).get("active_guest_name") or "this guest")
        return present_steps([_step("log_client_activity", f"Save a note about {name}", {"client_id": client_id, "client_name": name, "activity_type": "NOTE", "summary": text})], text, db, admin)
    return {
        "handled": True, "safety_tier": ToolTier.TIER_A_READ_NAV.value, "executed": True, "steps": [], "form_fill_proposal": None,
        "response_text": "I did not understand that, and nothing was changed. Try one of these, in your own words:",
        "followups": ["What can you do?"],
    }
