"""
Abstract Universal Copilot Toolkit for KAI Wellness Retreats.

Provides a clean, schema-validated, declarative tool registry covering EVERY CRM and
portal operation across `crm.py` and `crm_enhancements.py`, paired with:
  1. Voice-friendly transcript normalization (spoken currency, flight codes, relative dates)
  2. Fuzzy entity resolution & structured disambiguation (clients, trips, cohorts, VAX #)
  3. Multi-step compound command planner with deterministic offline fallback
  4. Strict 3-tier safety enforcement:
       - Tier A (tier_a): Instant read queries & safe UI navigation/modals/lenses
       - Tier B (tier_b): Reversible CRM writes with editable preview & AuditEvent logging
       - Tier C (tier_c): External guest comms — ALWAYS stages to ActionDraft (/portal/drafts), NEVER sends
"""
from __future__ import annotations

import difflib
import logging
import math
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.services.auth_service import AdminPrincipal, record_audit, record_clinical_access
from backend.sidecar.services.cohort_capacity import close_waitlist_entry, holds_place, lock_cohort, refresh_spots
from backend.sidecar.services.crm_ledger import (
    slug_equals,
    CANCELLED_STATUSES,
    EXPECTED_COMMISSION_PCT,
    cancellation_terms,
    compute_trip_net_paid,
    compute_trip_paid,
)
from backend.sidecar.services.guest_links import is_placeholder_email
from backend.sidecar.services.guest_profile import office_today, parse_date, parse_trip_window, passport_status, refresh_passport_validity, PASSPORT_OK_STATUSES
from backend.sidecar.services.guest_safety import RED_ALERT, allergy_level, discloses_nothing, triage_flags
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES
from backend.sidecar.services.task_templates import move_with_trip

logger = logging.getLogger("kai_copilot_toolkit")


class ToolTier(str, Enum):
    TIER_A_READ_NAV = "tier_a"
    TIER_B_CRM_WRITE = "tier_b"
    TIER_C_EXTERNAL_DRAFT = "tier_c"


@dataclass
class ToolParamSchema:
    name: str
    param_type: str = "string"
    required: bool = False
    description: str = ""
    enum: Optional[List[str]] = None


@dataclass
class ToolDefinition:
    name: str
    title: str
    category: str
    tier: ToolTier
    description: str
    params: List[ToolParamSchema] = field(default_factory=list)
    low_risk: bool = False
    target_url: str = "/portal/crm"
    target_tab: Optional[str] = "attendees"
    handler: Optional[Callable[[Dict[str, Any], Session, AdminPrincipal], Dict[str, Any]]] = None

    def to_catalog_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "category": self.category,
            "tier": self.tier.value,
            "low_risk": self.low_risk,
            "description": self.description,
            "target_url": self.target_url,
            "target_tab": self.target_tab,
            "params": [
                {
                    "name": p.name,
                    "type": p.param_type,
                    "required": p.required,
                    "description": p.description,
                    **({"enum": p.enum} if p.enum else {}),
                }
                for p in self.params
            ],
        }


def _ensure_admin(admin: Optional[Any]) -> AdminPrincipal:
    """The signed-in operator. Without one nothing is changed, so every change has a real name against it."""
    if isinstance(admin, AdminPrincipal):
        return admin
    raise HTTPException(status_code=401, detail="Sign in again. The assistant only makes changes for a signed-in operator. Nothing was changed.")


def _audit_copilot(
    db: Session,
    admin: AdminPrincipal,
    action: str,
    entity_type: str,
    entity_id: Any,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    """Joins the change's own transaction. If it cannot be recorded, the change is not saved either."""
    record_audit(
        db,
        admin,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details=details or {},
        commit=False,
    )


def _parse_bool(value: Any, label: str) -> bool:
    """Reads a yes or no. bool("false") is True, so text is matched word by word and anything unclear is refused."""
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    if word in ("true", "yes", "y", "1", "on"):
        return True
    if word in ("false", "no", "n", "0", "off"):
        return False
    raise ValueError(f"I could not read {label}: '{value}'. Say yes or no. Nothing was changed.")


# =============================================================================
# 1. VOICE-FRIENDLY NORMALIZATION (Currency, Flight Numbers, Relative Dates)
# =============================================================================

_SMALL_NUMS = {
    "zero": 0, "oh": 0, "o": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_NUMS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

_AIRLINE_PREFIXES = {
    "united airlines": "UA",
    "united": "UA",
    "american airlines": "AA",
    "american": "AA",
    "delta air lines": "DL",
    "delta": "DL",
    "jetblue": "B6",
    "jet blue": "B6",
    "southwest": "WN",
    "alaska airlines": "AS",
    "alaska": "AS",
    "aeromexico": "AM",
    "aero mexico": "AM",
    "air canada": "AC",
    "british airways": "BA",
    "lufthansa": "LH",
    "ita airways": "AZ",
    "emirates": "EK",
    "singapore": "SQ",
    "spirit": "NK",
    "frontier": "F9",
}

_WEEKDAY_MAP = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_NUM_WORD_SET = set(_SMALL_NUMS.keys()) | set(_TENS_NUMS.keys()) | {"hundred", "thousand"}


def _words_to_int(tokens: List[str]) -> Optional[int]:
    clean = [t.lower().strip(",.-") for t in tokens if t.lower().strip(",.-") not in ("and", "")]
    if not clean:
        return None

    # Shorthand pairs like "twenty four fifty" -> 2450, "fourteen twenty" -> 1420, "eight eighty four" -> 884
    if all(t in _SMALL_NUMS or t in _TENS_NUMS for t in clean):
        parts: List[int] = []
        i = 0
        while i < len(clean):
            tok = clean[i]
            if tok in _TENS_NUMS:
                val = _TENS_NUMS[tok]
                if i + 1 < len(clean) and clean[i + 1] in _SMALL_NUMS and _SMALL_NUMS[clean[i + 1]] < 10:
                    val += _SMALL_NUMS[clean[i + 1]]
                    i += 2
                else:
                    i += 1
                parts.append(val)
            else:
                parts.append(_SMALL_NUMS[tok])
                i += 1

        if len(parts) == 1:
            return parts[0]
        if len(parts) == 2:
            a, b = parts
            if b >= 10:
                return a * 100 + b
            return a * 10 + b
        if len(parts) == 3:
            a, b, c = parts
            if a < 10 and b < 10 and c >= 10:
                return (a * 10 + b) * 100 + c
            if a < 10 and b < 10 and c < 10:
                return a * 100 + b * 10 + c
        if len(parts) == 4 and all(p < 10 for p in parts):
            return parts[0] * 1000 + parts[1] * 100 + parts[2] * 10 + parts[3]
        return None

    total = 0
    current = 0
    seen = False
    for tok in clean:
        if tok in _SMALL_NUMS:
            current += _SMALL_NUMS[tok]
            seen = True
        elif tok in _TENS_NUMS:
            current += _TENS_NUMS[tok]
            seen = True
        elif tok == "hundred":
            current = (current or 1) * 100
            seen = True
        elif tok == "thousand":
            total += (current or 1) * 1000
            current = 0
            seen = True
        else:
            return None
    return total + current if seen else None


def _normalize_spoken_flights(text: str) -> str:
    airline_alt = "|".join(re.escape(k) for k in sorted(_AIRLINE_PREFIXES.keys(), key=len, reverse=True))
    num_alt = "|".join(sorted(_NUM_WORD_SET, key=len, reverse=True))
    pattern = re.compile(
        rf"\b({airline_alt})\s+(?:flight\s+)?((?:{num_alt})(?:\s+(?:{num_alt})){{0,3}}|\d{{2,4}})\b",
        re.IGNORECASE,
    )

    def _repl(m: re.Match) -> str:
        code = _AIRLINE_PREFIXES.get(m.group(1).lower().strip(), m.group(1).upper())
        num_part = m.group(2).strip()
        if num_part.isdigit():
            return f"{code} {num_part}"
        val = _words_to_int(num_part.split())
        if val is not None and 10 <= val <= 9999:
            return f"{code} {val}"
        return m.group(0)

    return pattern.sub(_repl, text)


def _clean_messy_text(text: str) -> str:
    """Strip HTML/<script> tags, invisible Unicode garbage (BOM, zero-width, control chars), normalize NBSP & curly quotes."""
    if not text:
        return ""
    cleaned = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", cleaned)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", cleaned)
    cleaned = cleaned.replace("\u00a0", " ")
    cleaned = cleaned.replace("\u2019", "'").replace("\u2018", "'")
    cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"')
    cleaned = cleaned.replace("\u2014", " - ").replace("\u2013", "-")
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalize_mobile_typos(text: str) -> str:
    """Corrects ultra-common mobile keyboard typos in advisor commands."""
    replacements = [
        (r"\brecieved\b", "received"),
        (r"\bzele\b", "zelle"),
        (r"\bwhatsap\b", "whatsapp"),
        (r"\bwavier\b", "waiver"),
    ]
    out = text
    for pat, repl in replacements:
        out = re.sub(pat, repl, out, flags=re.IGNORECASE)
    return out


def _fold_accents(text: str) -> str:
    """Fold Latin diacritics (José -> Jose, Chloé -> Chloe) for accent-insensitive entity matching."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize_spoken_currency(text: str) -> str:
    # Shorthand numeric "1.5k", "$2.5k", "2k" -> "$1,500", "$2,500", "$2,000"
    def _k_repl(m: re.Match) -> str:
        try:
            val = float(m.group(1))
            if 0 < val <= 1000:
                return f"${int(round(val * 1000)):,}"
        except ValueError:
            pass
        return m.group(0)

    text = re.sub(r"(?<!\w)\$?(\d+(?:\.\d{1,2})?)\s*k\b", _k_repl, text, flags=re.IGNORECASE)

    num_alt = "|".join(sorted(_NUM_WORD_SET, key=len, reverse=True))

    # "four point five k" / "three point two thousand"
    dec_pat = re.compile(
        rf"\b({num_alt})\s+point\s+({num_alt})\s*(?:k|thousand)(?:\s+dollars?)?\b",
        re.IGNORECASE,
    )

    def _dec_repl(m: re.Match) -> str:
        whole = _words_to_int([m.group(1)])
        frac = _words_to_int([m.group(2)])
        if whole is not None and frac is not None and frac < 10:
            return f"${int(round((whole + frac / 10.0) * 1000)):,}"
        return m.group(0)

    text = dec_pat.sub(_dec_repl, text)

    # "twenty four fifty dollars" / "three thousand bucks"
    suffix_pat = re.compile(
        rf"\b((?:(?:{num_alt}|and)(?:\s+|$)){{1,6}})(dollars?|bucks|usd)\b",
        re.IGNORECASE,
    )

    def _suffix_repl(m: re.Match) -> str:
        val = _words_to_int(m.group(1).split())
        if val is not None and val > 0:
            return f"${val:,}"
        return m.group(0)

    text = suffix_pat.sub(_suffix_repl, text)

    # Contextual money phrases: "payment of twenty four fifty", "deposit fifteen hundred", "paid twenty four fifty"
    ctx_pat = re.compile(
        rf"\b(pay(?:ment|ing)?|paid|deposit|balance|commission|rate|price|charge|refund|log|record|of|for)\s+((?:(?:{num_alt}|and)\s+){{1,5}}(?:{num_alt}))\b",
        re.IGNORECASE,
    )

    def _ctx_repl(m: re.Match) -> str:
        prefix = m.group(1)
        val = _words_to_int(m.group(2).split())
        if val is not None and (val >= 100 or prefix.lower() in ("paid", "deposit", "payment", "commission")):
            return f"{prefix} ${val:,}"
        return m.group(0)

    return ctx_pat.sub(_ctx_repl, text)


def _normalize_relative_dates(text: str, today: Optional[date] = None) -> str:
    ref = today or office_today()

    def _next_weekday(target_wd: int, force_next: bool = False) -> date:
        delta = (target_wd - ref.weekday()) % 7
        if delta == 0:
            delta = 7
        elif force_next and delta <= 1:
            delta += 7
        return ref + timedelta(days=delta)

    small_alt = "|".join(_SMALL_NUMS.keys())

    def _in_days_repl(m: re.Match) -> str:
        raw_n = m.group(1).lower()
        unit = m.group(2).lower()
        n = int(raw_n) if raw_n.isdigit() else (_words_to_int([raw_n]) or 1)
        return (ref + timedelta(days=n * 7 if unit.startswith("week") else n)).isoformat()

    text = re.sub(rf"\bin\s+(\d+|{small_alt})\s+(days?|weeks?)\b", _in_days_repl, text, flags=re.IGNORECASE)

    wd_alt = "|".join(sorted(_WEEKDAY_MAP.keys(), key=len, reverse=True))

    def _wd_repl(m: re.Match) -> str:
        qual = (m.group(1) or "").lower().strip()
        target = _next_weekday(_WEEKDAY_MAP[m.group(2).lower()], force_next=(qual == "next"))
        prefix = f"{qual} " if qual in ("on", "by", "before", "for") else ""
        return f"{prefix}{target.isoformat()}"

    text = re.sub(rf"\b(?:(next|this|on|by|before)\s+)?({wd_alt})\b", _wd_repl, text, flags=re.IGNORECASE)
    text = re.sub(r"\btomorrow\b", (ref + timedelta(days=1)).isoformat(), text, flags=re.IGNORECASE)
    text = re.sub(r"\btoday\b", ref.isoformat(), text, flags=re.IGNORECASE)
    return text


def normalize_voice_transcript(text: str, today: Optional[date] = None) -> str:
    """Normalizes invisible Unicode, curly quotes, spoken currency ('twenty four fifty'/'1.5k' -> '$2,450'/'$1,500'), flights ('united fourteen twenty' -> 'UA 1420'), and relative dates ('next Friday' -> YYYY-MM-DD)."""
    if not text or not text.strip():
        return ""
    cleaned = _clean_messy_text(text)
    if not cleaned:
        return ""
    cleaned = _normalize_mobile_typos(cleaned)
    cleaned = _normalize_spoken_flights(cleaned)
    cleaned = _normalize_spoken_currency(cleaned)
    cleaned = _normalize_relative_dates(cleaned, today=today)
    return cleaned


# =============================================================================
# 2. FUZZY ENTITY RESOLUTION & DISAMBIGUATION
# =============================================================================

_NAME_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "her", "his", "their", "our",
    "mark", "set", "update", "change", "add", "create", "new", "guest", "client", "trip",
    "waiver", "signed", "medical", "cleared", "clearance", "assign", "host", "task", "call",
    "email", "whatsapp", "draft", "send", "stage", "chaser", "chasers", "cohort", "readiness",
    "check", "show", "open", "switch", "filter", "balance", "payment", "record", "log",
    "paid", "settle", "commission", "invoiced", "expected", "waitlist", "promote", "roommate",
    "pair", "match", "duplicate", "duplicates", "merge", "audit", "overdue", "tasks",
    "snooze", "complete", "reassign", "cancellation", "policy", "rates", "fx", "currency",
    "bulk", "broadcast", "rooming", "manifest", "kitchen", "driver", "flight", "room",
    "suite", "villa", "status", "confirmed", "nosara", "amalfi", "bali", "vallarta",
    "riviera", "kareena", "armaan", "please", "today", "tomorrow", "friday",
    "monday", "tuesday", "wednesday", "thursday", "saturday", "sunday", "next", "all",
    "guests", "tabs", "tab", "modal", "drawer", "note", "notes", "activity", "alumni",
    "referral", "referred", "solo", "split", "folio", "vax", "supplier",
}


def _digits_only(val: Optional[str]) -> str:
    return re.sub(r"\D+", "", str(val or ""))


_GENERIC_RETREAT_WORDS = {
    "retreat", "retreats", "wellness", "sanctuary", "cohort", "group", "spring", "summer", "autumn", "fall", "winter",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
}


def resolve_cohort_slug(text: str, db: Optional[Session] = None, default: Optional[str] = None) -> Optional[str]:
    t = (text or "").lower().strip()
    if not t:
        return default

    if db is not None:
        from backend.models import SanctuaryCohort
        exact: List[Any] = []
        by_word: List[Any] = []
        for c in db.query(SanctuaryCohort).order_by(SanctuaryCohort.id).all():
            slug = (c.slug or "").lower()
            names = (slug, (c.title or "").lower(), (getattr(c, "resort_name", "") or "").lower())
            airport = (getattr(c, "gateway_airport", "") or "").lower()
            if any(len(n) >= 4 and n in t for n in names) or slug == t:
                exact.append(c)
            elif (len(airport) == 3 and re.search(rf"\b{re.escape(airport)}\b", t)) or any(
                len(tok) >= 4 and not tok.isdigit() and tok not in _GENERIC_RETREAT_WORDS and re.search(rf"\b{re.escape(tok)}\b", t)
                for tok in re.split(r"[\-_\s]+", slug)
            ):
                by_word.append(c)
        matches = exact or by_word
        if matches:
            # The same destination can run in two years: the year named wins, then the retreat on screen.
            dated = [c for c in matches if c.year and str(c.year) in t]
            on_screen = [c for c in matches if default and c.slug == default]
            return (dated or on_screen or matches)[0].slug

    alias_map = [
        ("puerto-vallarta-2027", ["vallarta", "valarta", "pvr", "marival", "armony", "punta de mita", "pv 2027", "pv"]),
        ("nosara", ["nosara", "noasra", "nosra", "costa rica", "nicoya", "lir", "liberia"]),
        ("amalfi", ["amalfi", "amlfi", "italy", "naples", "positano", "ravello", "nap"]),
        ("bali", ["bali", "ubud", "uluwatu", "dps", "indonesia"]),
        ("riviera-maya", ["riviera", "riviera maya", "cancun", "cun", "el dorado", "maroma"]),
    ]
    for slug, keywords in alias_map:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", t):
                return slug
    return default


def _client_candidate_dict(client: Any, trip: Optional[Any], score: float) -> Dict[str, Any]:
    return {
        "client_id": client.id,
        "trip_id": trip.id if trip else None,
        "full_name": client.full_name,
        "email": client.email or "",
        "sanctuary_slug": trip.sanctuary_slug if trip else None,
        "room_tier": trip.room_tier if trip else None,
        "score": round(float(score), 3),
    }


# Capitalised words that can follow a first name without being a surname.
_NOT_A_SURNAME = _NAME_STOPWORDS | _GENERIC_RETREAT_WORDS | {
    "ocean", "oceanfront", "garden", "king", "queen", "penthouse", "private", "shared", "sacred", "cliffside", "canopy",
    "pavilion", "two", "puerto", "costa", "rica", "mexico", "italy", "zelle", "venmo", "stripe", "wire", "cash", "usd",
    "eur", "mxn", "to", "is", "has", "on", "at", "in", "by", "as", "of", "or",
}


# Everyday words that follow or precede a name in lowercase messages. Any other word there is read as part of a name.
_NOT_A_NAME = _NOT_A_SURNAME | {
    "a", "an", "it", "its", "it's", "she", "he", "they", "them", "him", "we", "i", "my", "me", "you", "your", "who", "what", "when",
    "where", "which", "how", "why", "if", "then", "than", "also", "but", "not", "no", "yes", "now", "just", "still", "again",
    "already", "about", "into", "onto", "over", "under", "before", "after", "until", "since", "via", "per", "re", "through",
    "was", "were", "be", "been", "are", "am", "will", "would", "should", "could", "can", "cannot", "did", "does", "do", "done",
    "had", "have", "having", "got", "get", "gets", "needs", "need", "wants", "want", "says", "said", "asked", "asks", "told", "tell",
    "sent", "sends", "gave", "give", "made", "make", "put", "move", "moves", "remove", "delete", "cancel", "cancels", "book", "books",
    "booked", "booking", "bookings", "pays", "pay", "owes", "owe", "sign", "signs", "arrives", "arrive", "arriving", "lands", "landing",
    "flies", "flying", "leaves", "leaving", "comes", "coming", "goes", "going", "staying", "stays", "joins", "joining", "switched",
    "moved", "changed", "updated", "confirms", "confirm", "called", "emailed", "texted", "wrote", "write", "log", "logged", "find",
    "look", "see", "view", "give", "ask", "remind", "schedule", "reschedule", "follow", "up", "out", "off", "down", "back", "here",
    "there", "full", "half", "deposit", "deposits", "total", "amount", "price", "refund", "refunded", "credit", "card", "check", "bank",
    "transfer", "diet", "dietary", "allergy", "allergies", "allergic", "vegan", "vegetarian", "gluten", "health", "passport", "waivers",
    "form", "forms", "phone", "number", "address", "birthday", "name", "profile", "account", "file", "record", "records", "details",
    "info", "date", "dates", "day", "days", "week", "weeks", "month", "months", "year", "years", "morning", "afternoon", "evening",
    "tonight", "yesterday", "late", "early", "soon", "asap", "status", "ready", "pending", "complete", "completed", "missing",
    "mr", "mrs", "ms", "miss", "dr", "prof", "dear", "hi", "hello", "hey", "between", "both", "together", "sharing", "shares",
    "share", "same", "other", "another", "each", "every", "some", "any", "one", "two", "three", "four", "five", "first", "second",
    "last", "dollars", "dollar", "bucks", "grand", "thousand", "hundred", "pounds", "euros", "pesos", "plus", "minus", "less", "more",
    "travelling", "traveling", "travel", "flights", "seat", "seats", "bed", "beds", "single", "double", "twin", "view", "please",
    "thanks", "thank", "okay", "ok", "hold", "freeze", "clear", "clears", "approve", "approved", "reject", "rejected",
}


def _reads_as_name(word: str) -> bool:
    lowered = word.lower()
    if lowered in _NOT_A_NAME or lowered in _NAME_STOPWORDS or len(lowered) < 3:
        return False
    # Lowercase verbs and adverbs ("nora arrived", "nora finally") are not surnames.
    return word[0].isupper() or not re.search(r"(?:ed|ing|ly)$", lowered)


def _same_name(word: str, names: List[str]) -> bool:
    return any(difflib.SequenceMatcher(None, word.lower(), name).ratio() >= 0.75 for name in names)


def _another_surname_follows(first: str, parts: List[str], text: str) -> bool:
    """True for "Nora Smith" or "nora smith" when the guest on file is Nora Jones: same first name, somebody else."""
    return any(
        _reads_as_name(match[1]) and not _same_name(match[1], parts)
        for match in re.finditer(rf"\b(?i:{re.escape(first)})\s+([A-Za-z][a-z]+)\b", text)
    )


def _another_first_name_precedes(last: str, parts: List[str], text: str) -> bool:
    """True for "Paula Jones" when the guest on file is Nora Jones: same surname, somebody else."""
    return any(
        _reads_as_name(match[1]) and not _same_name(match[1], parts)
        for match in re.finditer(rf"\b([A-Za-z][a-z]+)\s+(?i:{re.escape(last)})\b", text)
    )


_NOT_A_PERSON = {"today", "tomorrow", "tonight", "yesterday", "guest", "client", "retreat", "everyone", "let", "that", "there", "here", "what", "who", "where"}


def _names_somebody(text: str) -> bool:
    """True when a message names a person, so an unknown name is never swapped for the guest open on screen."""
    if any(m[1].lower() not in _NOT_A_PERSON and _reads_as_name(m[1]) for m in re.finditer(r"\b([A-Za-z][a-z]{2,})['’]s\b", text)):
        return True
    # Two capitalised name words in a row: "Bob Miller". One alone may be the start of a sentence or a place.
    return any(_reads_as_name(m[1]) and _reads_as_name(m[2]) for m in re.finditer(r"\b([A-Z][a-z]+)\s+([A-Z][a-z]+)\b", text))


def guest_name_score(full_name: Optional[str], email: Optional[str], text: str) -> float:
    """How surely a message names this guest: 1.0 for the full name, below 0.86 for a spelling guess, 0 for no match."""
    folded = re.sub(r"'s\b", "", _fold_accents(_clean_messy_text(text or "")))
    q_norm = folded.lower()
    full_lower = _fold_accents((full_name or "").lower().strip())
    if not full_lower:
        return 0.0
    parts = [p for p in re.split(r"[\s\-]+", full_lower) if len(p) >= 2]
    first = parts[0] if parts else ""
    last = parts[-1] if len(parts) > 1 else ""
    email_local = _fold_accents(((email or "").split("@")[0]).lower())

    def typed(word: str) -> bool:
        return bool(re.search(rf"\b{re.escape(word)}\b", q_norm))

    if typed(full_lower):
        return 1.0
    if first and last and typed(first) and typed(last):
        return 0.97
    if len(email_local) >= 4 and typed(email_local):
        return 0.96
    if len(first) >= 3 and typed(first):
        return 0.0 if last and _another_surname_follows(first, parts[1:], folded) else 0.88
    if len(last) >= 4 and typed(last):
        return 0.0 if _another_first_name_precedes(last, parts[:-1], folded) else 0.86

    best = 0.0
    for word in re.findall(r"[a-z][a-z\-]{2,}", q_norm):
        if word in _NAME_STOPWORDS:
            continue
        if len(first) >= 3:
            ratio = difflib.SequenceMatcher(None, word, first).ratio()
            if ratio >= 0.78:
                best = max(best, round(ratio * 0.88, 3))
        if len(last) >= 4:
            ratio = difflib.SequenceMatcher(None, word, last).ratio()
            if ratio >= 0.82:
                best = max(best, round(ratio * 0.86, 3))
    # A guess never outranks a name that was typed in full.
    return min(best, 0.85)


_ABOUT_THE_GUEST = re.compile(r"\b(?:she|her|hers|he|his|him)\b", re.IGNORECASE)


def _is_about_another(guest: Any, text: str) -> bool:
    """
    With a guest open on screen and "she" or "his" in the message, somebody else is meant only when their name is there
    in full or as a name: "new", "room" and "May 2nd" are ordinary words, also when a guest is called New, Room or May.
    """
    score = guest_name_score(guest.full_name, guest.email, text)
    if score < NAMED_SCORE or score >= 0.96:
        return score >= 0.96
    folded = _fold_accents(text)
    names = [part for part in re.split(r"[\s\-]+", _fold_accents((guest.full_name or "").lower())) if len(part) >= 3]
    for match in re.finditer(rf"\b(?:{'|'.join(map(re.escape, names))})\b(?!\s+\d)", folded, re.IGNORECASE):
        ordinary = match[0].lower() in _NOT_A_NAME or match[0].lower() == "may"
        starts = not folded[:match.start()].strip() or re.search(r"[.!?:]\s*$", folded[:match.start()])
        if not ordinary or (match[0][0].isupper() and not starts):
            return True
    return False


def resolve_guest_candidates(
    query_text: str,
    db: Session,
    guest_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fuzzily resolves a guest by name, partial email, phone digits, or VAX number."""
    from backend.sidecar.models import CRMClient, CRMCommissionEntry, CRMTrip

    clients = db.query(CRMClient).all()
    trips = db.query(CRMTrip).order_by(CRMTrip.updated_at.desc()).all()
    trips_by_client: Dict[str, List[CRMTrip]] = {}
    for tr in trips:
        trips_by_client.setdefault(tr.client_id, []).append(tr)

    q_raw = (query_text or "").strip()
    q_lower = q_raw.lower()
    q_digits = _digits_only(q_raw)

    # The guest on screen comes first when the message says "she" or "his" and names nobody else. A phone number or
    # an email address in such a message is the new one to save, even when another guest has it too.
    on_screen = str((guest_context or {}).get("client_id") or (guest_context or {}).get("id") or "").strip()
    if on_screen and _ABOUT_THE_GUEST.search(q_raw) and not _names_somebody(q_raw):
        focused = next((c for c in clients if on_screen in (c.id, c.crm_contact_id)), None)
        if focused and not any(_is_about_another(c, q_raw) for c in clients if c.id != focused.id):
            tr = _pick_trip(trips_by_client.get(focused.id) or [])
            return {"status": "matched", "client": focused, "trip": tr, "candidates": [_client_candidate_dict(focused, tr, 0.95)]}

    # 1. Exact VAX reservation number match (via CRMCommissionEntry or trip smart_flight / title / notes)
    vax_m = re.search(r"\b(\d{7,10})\b", q_lower)
    if vax_m:
        vax_num = vax_m.group(1)
        comm = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.vax_reservation_number == vax_num).first()
        if comm and comm.trip_id:
            tr = next((t for t in trips if t.id == comm.trip_id), None)
            cl = next((c for c in clients if tr and c.id == tr.client_id), None)
            if cl:
                return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 1.0)]}
        for tr in trips:
            sf = tr.smart_flight or {}
            blob = f"{tr.title or ''} {sf.get('vax_reservation_number', '')} {sf.get('confirmation', '')}"
            if vax_num in blob:
                cl = next((c for c in clients if c.id == tr.client_id), None)
                if cl:
                    return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 1.0)]}

    # 2. Exact email match
    email_m = re.search(r"([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})", q_lower)
    if email_m:
        email_val = email_m.group(1)
        exact = [c for c in clients if (c.email or "").lower() == email_val]
        if len(exact) == 1:
            cl = exact[0]
            tr = _pick_trip(trips_by_client.get(cl.id) or [])
            return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 1.0)]}

    # 3. Name & partial email scoring (Unicode/diacritic & curly-quote normalized)
    scored: List[Tuple[float, CRMClient]] = []
    for cl in clients:
        best = guest_name_score(cl.full_name, cl.email, q_raw)
        if best >= 0.68:
            scored.append((best, cl))

    # 4. Phone digits: a whole number, or the last four when the message says they are from a phone. A name typed in
    # full wins, because digits in a message are usually a flight, an amount or a room.
    if any(score >= NAMED_SCORE for score, _ in scored):
        pass
    elif len(q_digits) >= 7:
        phone_hits = [c for c in clients if len(_digits_only(c.phone)) >= 7 and q_digits[-7:] in _digits_only(c.phone)]
        if len(phone_hits) == 1:
            cl = phone_hits[0]
            tr = _pick_trip(trips_by_client.get(cl.id) or [])
            return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.98)]}
        if len(phone_hits) > 1:
            return {
                "status": "ambiguous",
                "client": None,
                "trip": None,
                "candidates": [_client_candidate_dict(c, _pick_trip(trips_by_client.get(c.id) or []), 0.95) for c in phone_hits],
            }
    elif re.search(r"\b(?:phone|cell|mobile|number|ending|ends|guest\s+\d{4}|last\s+(?:4|four))\b|#", q_lower) and not _names_somebody(q_raw):
        four_digit_tokens = [
            d for d in re.findall(r"(?<![A-Za-z$])\b(\d{4})\b", q_raw)
            if not (2020 <= int(d) <= 2035)
        ]
        if len(four_digit_tokens) == 1:
            d4 = four_digit_tokens[0]
            phone_hits = [c for c in clients if len(_digits_only(c.phone)) >= 4 and _digits_only(c.phone).endswith(d4)]
            if len(phone_hits) == 1:
                cl = phone_hits[0]
                tr = _pick_trip(trips_by_client.get(cl.id) or [])
                return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.94)]}
            if len(phone_hits) > 1:
                return {
                    "status": "ambiguous",
                    "client": None,
                    "trip": None,
                    "candidates": [_client_candidate_dict(c, _pick_trip(trips_by_client.get(c.id) or []), 0.92) for c in phone_hits],
                }

    if not scored and guest_context and not _names_somebody(q_raw):
        ctx_id = str(guest_context.get("client_id") or guest_context.get("id") or "").strip()
        if ctx_id:
            for cl in clients:
                if cl.id == ctx_id or cl.crm_contact_id == ctx_id:
                    tr = _pick_trip(trips_by_client.get(cl.id) or [])
                    return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.95)]}
        ctx_name = str(
            guest_context.get("full_name")
            or guest_context.get("active_guest_name")
            or guest_context.get("name")
            or guest_context.get("guest_name")
            or ""
        ).strip()
        if ctx_name:
            for cl in clients:
                if (cl.full_name or "").lower() == ctx_name.lower():
                    tr = _pick_trip(trips_by_client.get(cl.id) or [])
                    return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.92)]}

    if not scored:
        return {"status": "not_found", "client": None, "trip": None, "candidates": []}

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score, top_client = scored[0]

    close_matches = [pair for pair in scored if top_score - pair[0] <= 0.04 and pair[0] >= 0.72]
    if top_score >= 0.97:  # the full name was typed, so only guests who share that name are in question
        close_matches = [pair for pair in scored if (pair[1].full_name or "").strip().lower() == (top_client.full_name or "").strip().lower()]
        in_focus = str((guest_context or {}).get("client_id") or (guest_context or {}).get("id") or "")
        focused = [pair for pair in close_matches if in_focus and in_focus in (pair[1].id, pair[1].crm_contact_id)]
        if focused:
            close_matches, (top_score, top_client) = focused, focused[0]
    if len(close_matches) > 1:
        return {
            "status": "ambiguous",
            "client": None,
            "trip": None,
            "candidates": [
                _client_candidate_dict(cl, _pick_trip(trips_by_client.get(cl.id) or []), sc)
                for sc, cl in close_matches[:5]
            ],
        }

    tr = _pick_trip(trips_by_client.get(top_client.id) or [])
    return {"status": "matched", "client": top_client, "trip": tr, "candidates": [_client_candidate_dict(top_client, tr, top_score)]}


def _pick_trip(trips: List[Any], sanctuary_slug: Optional[str] = None) -> Optional[Any]:
    """
    The trip a request most likely means: a live one before a waitlisted, finished or cancelled one, then the most
    recently changed. With a retreat named, only trips to that retreat count.
    """
    if sanctuary_slug:
        wanted = sanctuary_slug.strip().lower()
        trips = [t for t in trips if (t.sanctuary_slug or "").strip().lower() == wanted]

    def _rank(trip: Any) -> Tuple[int, float]:
        status = (trip.status or "").upper()
        group = 0 if status not in INACTIVE_TRIP_STATUSES else 2 if status in CANCELLED_STATUSES or status == "COMPLETED" else 1
        return group, -(trip.updated_at.timestamp() if trip.updated_at else 0.0)

    return min(trips, key=_rank, default=None)


# A first name, last name or email handle typed in full. Below this the match rests on a spelling guess.
NAMED_SCORE = 0.86
_FULL_NAME_SCORE = 0.96


def _find_client_and_trip(fields: Dict[str, Any], db: Session) -> Tuple[Optional[Any], Optional[Any]]:
    """
    The guest and trip an action is for. An id that matches nothing finds nothing: falling back to the name could
    change another guest's record. A name must be typed in full enough to identify one guest.
    """
    from backend.sidecar.models import CRMClient, CRMTrip

    slug = str(fields.get("sanctuary_slug") or "").strip() or None
    if fields.get("trip_id"):
        ref = str(fields["trip_id"])
        trip = db.query(CRMTrip).filter((CRMTrip.id == ref) | (CRMTrip.crm_trip_id == ref)).first()
        if not trip:
            return None, None
        return db.query(CRMClient).filter(CRMClient.id == trip.client_id).first(), trip

    name = fields.get("client_name") or fields.get("guest_name") or fields.get("full_name")
    if fields.get("client_id"):
        ref = str(fields["client_id"])
        client = db.query(CRMClient).filter((CRMClient.id == ref) | (CRMClient.crm_contact_id == ref)).first()
    elif name:
        res = resolve_guest_candidates(str(name), db)
        named = res["status"] == "matched" and res["candidates"][0]["score"] >= NAMED_SCORE
        client = res["client"] if named else None
    else:
        client = None

    if not client:
        return None, None
    return client, _pick_trip(db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all(), slug)


def _find_same_guest(full_name: str, email: str, db: Session) -> Optional[Any]:
    """An existing profile for a person being added: the same email, or exactly the same name when no email is given."""
    from backend.sidecar.models import CRMClient

    if email:
        return db.query(CRMClient).filter(func.lower(CRMClient.email) == email.lower()).first()
    wanted = " ".join(_fold_accents(full_name).lower().split())
    same = [c for c in db.query(CRMClient).all() if " ".join(_fold_accents(c.full_name or "").lower().split()) == wanted]
    return same[0] if len(same) == 1 else None


def _failure(message: str) -> Dict[str, Any]:
    return {"success": False, "error": message, "summary": message}


def _retreat_or_error(fields: Dict[str, Any], db: Session) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """The retreat an action is for. It is never guessed, unless the CRM holds only one."""
    from backend.sidecar.services.cohort_capacity import listed_cohorts

    named = str(fields.get("sanctuary_slug") or "").strip()
    slug = resolve_cohort_slug(named, db=db)
    if slug:
        return slug, None
    cohorts = listed_cohorts(db)
    if not named and len(cohorts) == 1:
        return cohorts[0].slug, None
    known = ", ".join(c.title for c in cohorts[:6]) or "none yet"
    if named:
        return None, _failure(f"No retreat matches '{named}'. Retreats in the CRM: {known}.")
    return None, _failure(f"Which retreat? Name one of: {known}.")


# =============================================================================
# 3. UNIVERSAL TOOL HANDLERS (Aligned 1:1 with CRM models & crm_enhancements.py)
# =============================================================================

def _strip_html(val: Any) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", "", str(val or ""), flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[a-zA-Z/!][^>]*>", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _as_list(value: Any) -> List[str]:
    return [str(v) for v in (value if isinstance(value, list) else [value]) if v]


def _stored_list(value: Any) -> List[Any]:
    """A list column's value. Some older rows hold plain text there, which would otherwise split into letters."""
    return value if isinstance(value, list) else []


def _append_note(existing: Optional[str], addition: str) -> str:
    """Adds to what is on file. Replacing it could drop an allergy or condition the new text does not repeat."""
    known = (existing or "").strip()
    if not known or known.lower() == "standard":
        return addition
    return known if addition.lower() in known.lower() else f"{known}; {addition}"


def _add_health_notes(client: Any, notes: str) -> bool:
    """Adds health notes. A cleared guest who discloses something new goes back to nurse review; returns True then."""
    client.health_notes = _append_note(client.health_notes, notes)
    if (client.medical_clearance_status or "").upper() == "CLEARED" and not discloses_nothing(notes):
        client.medical_clearance_status = "PENDING_REVIEW"
        return True
    return False


def _handle_upsert_client(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMClient, CRMTrip

    email = str(fields.get("email") or "").strip().lower()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return _failure(f"'{email}' is not a valid email address.")
    full_name = _strip_html(fields.get("full_name") or fields.get("client_name") or fields.get("guest_name"))

    if fields.get("client_id") or fields.get("trip_id"):
        client, _ = _find_client_and_trip(fields, db)
        if not client:
            return _failure("That guest is no longer in the CRM. Nothing was changed.")
    else:
        if not full_name:
            return _failure("Guest full_name is required to create a client.")
        client = _find_same_guest(full_name, email, db)
        if not client and not email and len(full_name.split()) == 1:
            # "Elena" alone is someone already on file, never a new profile called "Elena".
            client, _ = _find_client_and_trip({"client_name": full_name}, db)

    created = client is None
    notes: List[str] = []
    if created:
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{uuid.uuid4().hex[:8]}",
            full_name=full_name,
            email=email or f"{re.sub(r'[^a-z0-9]+', '.', full_name.lower()).strip('.')}.{uuid.uuid4().hex[:4]}@kai-guest.com",
            phone=str(fields.get("phone") or "").strip() or None,
            tags=_as_list(fields.get("tags")) or ["KAI_GUEST"],
            dietary_requirements=_strip_html(fields.get("dietary_requirements")) or None,
            health_notes=_strip_html(fields.get("health_notes")) or None,
            seeking_roommate=_parse_bool(fields.get("seeking_roommate") or False, "whether they want a roommate"),
            roommate_preferences=_strip_html(fields.get("roommate_preferences")) or None,
            referred_by=_strip_html(fields.get("referred_by")) or None,
            alumni_cohorts=_as_list(fields.get("alumni_cohorts")),
        )
        db.add(client)
        if not email:
            notes.append("No email was given, so add one before writing to them.")
        if _strip_html(fields.get("notes")):
            client.notes = _strip_html(fields["notes"])
    else:
        if email and email != (client.email or "").lower():
            taken = db.query(CRMClient).filter(func.lower(CRMClient.email) == email, CRMClient.id != client.id).first()
            if taken:
                return _failure(f"{email} already belongs to {taken.full_name}. Merge the two profiles instead.")
            client.email = email
            for trip in db.query(CRMTrip).filter(CRMTrip.client_id == client.id):
                trip.client_email = email
        new_name = _strip_html(fields.get("full_name"))
        if fields.get("client_id") and new_name and new_name != client.full_name:
            client.full_name = new_name
            for trip in db.query(CRMTrip).filter(CRMTrip.client_id == client.id):
                trip.client_name = new_name
        for attr in ("phone", "notes", "roommate_preferences", "referred_by"):
            cleaned = _strip_html(fields.get(attr))
            if cleaned:
                setattr(client, attr, _append_note(client.notes, cleaned) if attr == "notes" else cleaned)
        health = _strip_html(fields.get("health_notes"))
        if health and _add_health_notes(client, health):
            notes.append("The new health note sends them back to nurse review.")
        diet = _strip_html(fields.get("dietary_requirements"))
        if diet:
            previous = (client.dietary_requirements or "").strip()
            keep = fields.get("append_dietary") or allergy_level(previous)
            client.dietary_requirements = _append_note(previous, diet) if keep else diet
            if keep and previous and not fields.get("append_dietary"):
                notes.append("Their earlier allergy note was kept.")
            if (
                (client.medical_clearance_status or "").upper() == "CLEARED"
                and allergy_level(diet)
                and allergy_level(client.dietary_requirements) != allergy_level(previous)
            ):
                client.medical_clearance_status = "PENDING_REVIEW"
                notes.append("The new allergy sends them back to nurse review.")
        if fields.get("seeking_roommate") is not None:
            client.seeking_roommate = _parse_bool(fields["seeking_roommate"], "whether they want a roommate")
        if fields.get("passport_valid_6mo") is not None:
            client.passport_valid_6mo = _parse_bool(fields["passport_valid_6mo"], "whether the passport is valid")
            trips = db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all()
            if client.passport_valid_6mo and passport_status(client, trips) not in PASSPORT_OK_STATUSES:
                notes.append("Their passport still counts as unconfirmed until a valid expiry date is on file.")
        if fields.get("passport_expiry"):
            expiry = parse_date(fields["passport_expiry"])
            if not expiry:
                db.rollback()
                return _failure(f"'{fields['passport_expiry']}' is not a date. Write the passport's expiry date like 2031-05-02.")
            client.passport_expiry = expiry.isoformat()
            trips = db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all()
            refresh_passport_validity(client, trips)
            if passport_status(client, trips) not in PASSPORT_OK_STATUSES:
                notes.append("That passport does not cover their trip: it must be valid for six months after they arrive.")
        companion = _strip_html(fields.get("companion_name"))
        if companion and companion.lower() != (client.companion_name or "").lower():
            if client.companion_id:
                db.rollback()
                return _failure(f"{client.full_name} is already linked to {client.companion_name}. Change that on their profile first.")
            client.companion_name = companion
        if fields.get("alumni_cohorts") is not None:
            client.alumni_cohorts = list(dict.fromkeys([*_stored_list(client.alumni_cohorts), *_as_list(fields["alumni_cohorts"])]))
        if fields.get("tags") is not None:
            client.tags = list(dict.fromkeys([*_stored_list(client.tags), *_as_list(fields["tags"])]))

    db.flush()
    _audit_copilot(
        db, admin,
        action="COPILOT_CREATE_CLIENT" if created else "COPILOT_UPDATE_CLIENT",
        entity_type="crm_clients",
        entity_id=client.id,
        details={"full_name": client.full_name, "fields": sorted(k for k, v in fields.items() if v not in (None, ""))},
    )
    if fields.get("health_notes") or fields.get("dietary_requirements"):
        record_clinical_access(db, admin, client.full_name, "EDIT_CLINICAL_FIELDS", "health or diet notes, by assistant")
    db.commit()
    verb = "Created" if created else "Updated"
    reach = "no email on file" if is_placeholder_email(client.email) else client.email
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": client.id,
        "title": f"{verb} Guest: {client.full_name}",
        "summary": " ".join([f"{verb} CRM profile for **{client.full_name}** ({reach}).", *notes]),
        "changes": {
            "client_id": client.id,
            "client_name": client.full_name,
            "email": client.email,
            "seeking_roommate": client.seeking_roommate,
            "referred_by": client.referred_by,
            "alumni_cohorts": client.alumni_cohorts,
        },
    }


def _handle_toggle_compliance(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.services.clinical_governance_engine import DeterministicClinicalEngine

    client, trip = _find_client_and_trip(fields, db)
    if not client:
        return _failure("Could not locate guest for compliance update.")
    if fields.get("medical_cleared") is not None:
        fields["medical_cleared"] = _parse_bool(fields["medical_cleared"], "whether they are medically cleared")
    if fields.get("medical_cleared"):
        # Lifting a hold is a nurse's decision, made with the notes in view.
        status = (client.medical_clearance_status or "").upper()
        frozen = db.query(CRMTrip.id).filter(CRMTrip.client_id == client.id, func.upper(CRMTrip.status) == "MEDICAL_FREEZE").first()
        report = DeterministicClinicalEngine.evaluate(
            client_name=client.full_name or "",
            sanctuary_slug=(trip.sanctuary_slug if trip else "") or "",
            clinical_profile={
                "health_notes": client.health_notes,
                "dietary_requirements": client.dietary_requirements,
                "intentions": client.intentions,
            },
        )
        reason = None
        if status not in ("", "PENDING", "PENDING_REVIEW", "CLEARED") or frozen:
            reason = "is on a medical hold"
        elif status != "CLEARED" and (report.findings or triage_flags(client.health_notes or "") or allergy_level(client.dietary_requirements, client.health_notes)):
            reason = "has health notes that need a nurse to read them"
        if reason:
            return _failure(f"{client.full_name} {reason}, so the assistant cannot clear them. Open their profile and set the medical status there.")

    if fields.get("medical_cleared") is False and (client.medical_clearance_status or "PENDING").upper() not in ("PENDING", "PENDING_REVIEW", "CLEARED"):
        return _failure(f"{client.full_name} is already on a medical hold. Nothing was changed.")

    changes: Dict[str, Any] = {"client_name": client.full_name}
    if fields.get("waiver_signed") is not None:
        signed = _parse_bool(fields["waiver_signed"], "whether the waiver is signed")
        client.waiver_status = "SIGNED" if signed else "PENDING"
        client.waiver_signed_at = datetime.now(timezone.utc) if signed else None
        changes["waiver_status"] = client.waiver_status
    if fields.get("medical_cleared") is not None:
        cleared = fields["medical_cleared"]
        client.medical_clearance_status = "CLEARED" if cleared else "PENDING_REVIEW"
        changes["medical_clearance_status"] = client.medical_clearance_status

    if trip:
        tl = list(trip.activity_timeline) if isinstance(trip.activity_timeline, list) else []
        tl.append({
            "event": "COMPLIANCE_UPDATED",
            "title": "Documents updated",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operator": admin.full_name,
            "notes": ", ".join(f"{k}={v}" for k, v in changes.items() if k != "client_name"),
        })
        trip.activity_timeline = tl

    db.flush()
    _audit_copilot(db, admin, "COPILOT_UPDATE_COMPLIANCE", "crm_clients", client.id, changes)
    if "medical_clearance_status" in changes:
        record_clinical_access(db, admin, client.full_name, "EDIT_CLINICAL_FIELDS", "medical_clearance_status, by assistant")
    db.commit()
    parts = []
    if "waiver_status" in changes:
        parts.append(f"Waiver: **{changes['waiver_status']}**")
    if "medical_clearance_status" in changes:
        parts.append(f"Medical Clearance: **{changes['medical_clearance_status']}**")
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": client.id,
        "title": f"Documents updated — {client.full_name}",
        "summary": f"{client.full_name}: {', '.join(parts) or 'Compliance updated'}.",
        "changes": changes,
    }


def _handle_log_activity(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm import CRMActivityCreateRequest, log_crm_client_activity

    client, _ = _find_client_and_trip(fields, db)
    if not client:
        return _failure("Could not locate guest for activity log.")
    text = _strip_html(fields.get("summary") or fields.get("note"))
    if not text:
        return _failure(f"What should the note on {client.full_name} say?")

    act_type = str(fields.get("activity_type") or "NOTE").upper()
    if act_type not in ("CALL", "WHATSAPP", "EMAIL", "NOTE", "MEETING", "CLINICAL"):
        act_type = "NOTE"
    fits = len(text) <= 160
    res = log_crm_client_activity(
        client.id,
        CRMActivityCreateRequest(category=act_type, summary=text if fits else f"{text[:157].rstrip()}...", details=None if fits else text),
        db=db,
        admin=admin,
    )
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": res["activity"]["id"],
        "title": f"Note saved: {client.full_name}",
        "summary": f"Saved a note about **{client.full_name}**: {text}",
        "changes": {"client_name": client.full_name, "activity_type": act_type, "summary": text},
    }


def _handle_detect_duplicates(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import detect_duplicate_clients
    res = detect_duplicate_clients(db=db)
    count = res.get("count", 0)
    pairs = res.get("pairs", [])
    lines = [
        f"• **{p['primary']['full_name']}** ({p['primary']['email']}) ↔ **{p['duplicate']['full_name']}** ({p['duplicate']['email']}) — {', '.join(p['reasons'])}"
        for p in pairs[:6]
    ]
    summary = (
        f"Found **{count}** potential duplicate guest pair(s):\n" + "\n".join(lines)
        if count > 0
        else "No duplicate guest profiles detected — CRM hygiene is clean."
    )
    return {
        "success": True,
        "entity_type": "crm_clients",
        "title": f"Duplicate Scan ({count} found)",
        "summary": summary,
        "data": res,
        "changes": {"duplicates_found": count},
    }


def _exact_guest_id(text: str, db: Session) -> Optional[str]:
    """Id of the one guest a full name or email identifies, or None when the name is partial, shared or misspelled."""
    res = resolve_guest_candidates(text, db)
    if res["status"] != "matched" or res["candidates"][0]["score"] < _FULL_NAME_SCORE:
        return None
    from backend.sidecar.models import CRMClient
    name = (res["client"].full_name or "").strip().lower()
    if "@" not in text and db.query(CRMClient).filter(func.lower(func.trim(CRMClient.full_name)) == name).count() > 1:
        return None
    return res["client"].id


def _handle_merge_duplicates(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import merge_duplicate_clients, MergeClientsRequest

    primary_id = fields.get("primary_client_id")
    duplicate_id = fields.get("duplicate_client_id")
    if not primary_id and fields.get("primary_name"):
        primary_id = _exact_guest_id(str(fields["primary_name"]), db)
    if not duplicate_id and fields.get("duplicate_name"):
        duplicate_id = _exact_guest_id(str(fields["duplicate_name"]), db)

    if not primary_id or not duplicate_id or primary_id == duplicate_id:
        return _failure("A merge cannot be undone, so it needs two guests named in full or by email. Open Duplicates to compare them side by side.")

    res = merge_duplicate_clients(
        MergeClientsRequest(primary_client_id=str(primary_id), duplicate_client_id=str(duplicate_id)),
        db=db,
        admin=admin,
    )
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": str(primary_id),
        "title": "Merged Duplicate Guest Profiles",
        "summary": f"Merged duplicate ({res.get('merged_email')}) into primary profile (moved {res.get('moved_trips', 0)} trip(s) and {res.get('moved_tasks', 0)} task(s)).",
        "changes": res,
    }


def _money(raw: Any, label: str, *, allow_zero: bool = False) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
    """Reads an amount. Returns (None, None) when none was given, and an error for anything unreadable."""
    if raw is None or raw == "":
        return None, None
    try:
        value = float(str(raw).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None, _failure(f"Invalid {label}: '{raw}'.")
    if not math.isfinite(value) or value > 1_000_000 or value < 0 or (value == 0 and not allow_zero):
        return None, _failure(f"{label} must be a finite {'non-negative number' if allow_zero else 'number greater than zero'}.")
    return round(value, 2), None


def _host_name(raw: Any) -> str:
    host = str(raw or "").strip()
    return {"armaan": "Armaan Islam", "kareena": "Kareena Islam"}.get(host.lower(), host)


def _cohort_row(slug: str, db: Session) -> Optional[Any]:
    from backend.models import SanctuaryCohort
    return db.query(SanctuaryCohort).filter(func.lower(SanctuaryCohort.slug) == slug.lower()).first()


def _tier_price(cohort: Optional[Any], room_tier: str) -> Optional[float]:
    """The price a retreat lists for a room."""
    for tier in (cohort.room_tiers if cohort else None) or []:
        if isinstance(tier, dict) and str(tier.get("name") or "").strip().lower() == room_tier.strip().lower():
            price, _ = _money(tier.get("price"), "price")
            return price
    return None


def _handle_create_trip(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.services.retreats_service import is_paused
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.services.cohort_capacity import listed_cohorts
    from backend.sidecar.routers.crm import CRMTripCreateRequest, create_crm_trip_record, record_trip_split_payment

    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    cohort = _cohort_row(slug, db)
    on_offer = listed_cohorts(db)
    if is_paused(slug) and (not cohort or cohort.id not in {c.id for c in on_offer}):
        names = ", ".join(c.title for c in on_offer if not is_paused(c.slug))
        return _failure(f"{cohort.title if cohort else slug.replace('-', ' ').title()} is not offered at the moment. Nothing was booked. On offer now: {names}.")
    room_tier = str(fields.get("room_tier") or "Room to be assigned")

    total, error = _money(fields.get("total_investment"), "total_investment")
    if not error and total is None:
        total = _tier_price(cohort, room_tier)
        if total is None:
            error = _failure("What is the total price? Nothing was booked.")
    paid, paid_error = _money(fields.get("amount_paid"), "amount_paid", allow_zero=True)
    deposit, deposit_error = _money(fields.get("deposit_amount"), "deposit_amount", allow_zero=True)
    error = error or paid_error or deposit_error
    if error:
        return error
    if (paid or 0) > total:
        return _failure(f"${paid:,.2f} paid is more than the ${total:,.2f} price.")

    status = str(fields.get("status") or "").strip().upper()
    if status and status not in _ALLOWED_TRIP_STATUSES:
        return _failure(f"Invalid trip status '{status}'. Allowed: {sorted(_ALLOWED_TRIP_STATUSES)}")
    if status in CANCELLED_STATUSES:
        return _failure("A new booking cannot start out cancelled.")

    email = str(fields.get("email") or "").strip().lower()
    name = _strip_html(fields.get("client_name") or fields.get("guest_name"))
    if fields.get("client_id"):
        client, _ = _find_client_and_trip({"client_id": fields["client_id"]}, db)
        if not client:
            return _failure("That guest is no longer in the CRM. Nothing was booked.")
    else:
        if not name:
            return _failure("Guest name is required to create a reservation.")
        client = _find_same_guest(name, email, db)
        if not client and not email and len(name.split()) == 1:
            client, _ = _find_client_and_trip({"client_name": name}, db)

    if email and not client and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return _failure(f"`{email}` is not an email address. Nothing was booked.")
    live = [t for t in db.query(CRMTrip).filter(slug_equals(CRMTrip.sanctuary_slug, slug)) if holds_place(t.status)]
    if client and any(t.client_id == client.id for t in live):
        return _failure(f"{client.full_name} already has a booking for `{slug}`. Change that one instead.")
    waitlist = status.startswith("WAITLIST")
    if waitlist and paid:
        return _failure("A waitlisted guest cannot have paid yet. Book them, or leave the payment out.")

    res = create_crm_trip_record(
        CRMTripCreateRequest(
            client_id=client.id if client else None,
            client_name=client.full_name if client else name,
            client_email=None if client else email or f"{re.sub(r'[^a-z0-9]+', '.', name.lower()).strip('.')}.{uuid.uuid4().hex[:4]}@kai-guest.com",
            sanctuary_slug=slug,
            title=str(fields.get("title") or (cohort.title if cohort else "") or f"KAI {slug.replace('-', ' ').title()}"),
            dates=str(fields.get("dates") or (cohort.dates if cohort else "") or "Dates TBA"),
            room_tier=room_tier,
            total_investment=total,
            deposit_amount=deposit,
            waitlist=waitlist,
        ),
        db=db,
        admin=admin,
    )
    trip = db.query(CRMTrip).filter(CRMTrip.id == res["id"]).first()
    if status and status != trip.status:
        trip.status = status
        refresh_spots(db, slug)
    if fields.get("assigned_host"):
        trip.created_by = _host_name(fields["assigned_host"])
    db.commit()
    if paid:
        record_trip_split_payment(
            trip.id,
            payload={"amount": paid, "payment_method": str(fields.get("payment_method") or "NOT_SPECIFIED"), "notes": "Recorded with the booking by the KAI Assistant"},
            db=db,
            admin=admin,
        )
        db.refresh(trip)
    owed = f", ${trip.final_balance:,.2f} still due" if paid else ", nothing paid yet"
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Created Trip — {trip.client_name}",
        "summary": f"Created **{trip.status}** reservation for **{trip.client_name}** in `{slug}` ({trip.room_tier}, ${trip.total_investment:,.2f} total{owed}).",
        "changes": {
            "trip_id": trip.id,
            "client_name": trip.client_name,
            "sanctuary_slug": slug,
            "room_tier": trip.room_tier,
            "status": trip.status,
            "total_investment": trip.total_investment,
            "final_balance": trip.final_balance,
        },
    }


_ALLOWED_TRIP_STATUSES = {
    "INQUIRY",
    "PROPOSED_ITINERARY",
    "PROPOSAL_SIGNED",
    "DEPOSIT_PAID",
    "CONFIRMED",
    "WAITLIST",
    "WAITLIST_PRIORITY",
    "COMPLETED",
    "CANCELLED",
    "MEDICAL_FREEZE",
    "FORCE_MAJEURE_POSTPONED",
}


def _handle_update_trip(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm import _release_cohort_place, _require_place_for

    client, trip = _find_client_and_trip(fields, db)
    if client and not trip:  # The retreat named is where the guest is moving to, not where they are booked.
        client, trip = _find_client_and_trip({**fields, "sanctuary_slug": None}, db)
    if not client or not trip:
        return _failure("Could not locate guest trip to update.")

    current = (trip.status or "").upper()
    if current in CANCELLED_STATUSES or current == "COMPLETED":
        return _failure(f"{client.full_name}'s trip is {current.replace('_', ' ').lower()}. Open the booking to change it.")

    status = str(fields.get("status") or "").strip().upper()
    if status and status not in _ALLOWED_TRIP_STATUSES:
        return _failure(f"Invalid trip status '{status}'. Allowed: {sorted(_ALLOWED_TRIP_STATUSES)}")
    if status == "CANCELLED" and compute_trip_net_paid(trip) > 0:
        return _failure(f"{client.full_name} has paid ${compute_trip_net_paid(trip):,.2f}. Cancel from Billing so the refund policy is applied.")
    if current == "MEDICAL_FREEZE" and status not in ("", "MEDICAL_FREEZE", "CANCELLED"):
        return _failure(f"{client.full_name}'s trip is on a medical hold, so the assistant cannot change its status. A nurse can lift it from the booking.")
    slug = None
    if fields.get("sanctuary_slug"):
        slug, error = _retreat_or_error(fields, db)
        if error:
            return error

    changes: Dict[str, Any] = {"client_name": client.full_name, "trip_id": trip.id}
    old_dates, old_slug = trip.dates, trip.sanctuary_slug
    moving = bool(slug) and slug.lower() != (old_slug or "").strip().lower()
    for name in sorted({(s or "").strip().lower() for s in (old_slug, slug) if s}):
        lock_cohort(db, name)
    if status and status != current:
        trip.status = status
        if status == "CANCELLED":
            _release_cohort_place(db, trip)
        changes["status"] = status
    if fields.get("room_tier"):
        trip.room_tier = str(fields["room_tier"])
        changes["room_tier"] = trip.room_tier
    if fields.get("assigned_host"):
        trip.created_by = _host_name(fields["assigned_host"])
        changes["assigned_host"] = trip.created_by
    if slug and slug.lower() != (trip.sanctuary_slug or "").lower():
        cohort = _cohort_row(slug, db)
        trip.sanctuary_slug = slug
        if cohort:
            trip.title, trip.dates = cohort.title, cohort.dates
            changes["dates"] = trip.dates
        changes["sanctuary_slug"] = slug
    if fields.get("dates"):
        trip.dates = str(fields["dates"])
        changes["dates"] = trip.dates
    if fields.get("flight_airline") or fields.get("flight_number") or fields.get("arrival_time"):
        sf = dict(trip.smart_flight) if isinstance(trip.smart_flight, dict) else {}
        if fields.get("flight_airline"):
            sf["airline"] = str(fields["flight_airline"])
        if fields.get("flight_number"):
            sf["flight_number"] = str(fields["flight_number"])
        if fields.get("arrival_time"):
            sf["arrival_time"] = str(fields["arrival_time"])
        trip.smart_flight = sf
        changes["flight"] = f"{sf.get('airline', '')} {sf.get('flight_number', '')}".strip()
    if fields.get("itinerary_block"):
        blocks = list(trip.itinerary_blocks) if isinstance(trip.itinerary_blocks, list) else []
        blocks.append(fields["itinerary_block"])
        trip.itinerary_blocks = blocks
        changes["itinerary_blocks_count"] = len(blocks)
    if holds_place(trip.status) and (moving or not holds_place(current)):
        _require_place_for(db, trip, trip.status)
        close_waitlist_entry(db, trip)
    if moving:
        refresh_spots(db, old_slug)
    refresh_spots(db, trip.sanctuary_slug)
    if len(changes) == 2:
        return _failure(f"There was nothing to change on {client.full_name}'s trip.")
    tasks_moved = move_with_trip(db, trip, old_dates, old_slug)
    if tasks_moved:
        changes["checklist_tasks_moved"] = tasks_moved

    tl = list(trip.activity_timeline) if isinstance(trip.activity_timeline, list) else []
    tl.append({
        "event": "COPILOT_TRIP_UPDATE",
        "title": "Trip updated",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "operator": admin.full_name,
        "notes": ", ".join(f"{k}={v}" for k, v in changes.items() if k not in ("client_name", "trip_id")),
    })
    trip.activity_timeline = tl

    db.flush()
    _audit_copilot(db, admin, "COPILOT_UPDATE_TRIP", "crm_trips", trip.id, changes)
    db.commit()
    desc = ", ".join(f"{k}: {v}" for k, v in changes.items() if k not in ("client_name", "trip_id"))
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Updated Trip — {client.full_name}",
        "summary": f"Updated **{client.full_name}**'s trip ({desc or 'saved'}).",
        "changes": changes,
    }


def _handle_bulk_trip_action(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.routers.crm_enhancements import execute_bulk_trip_action, BulkTripActionRequest, _slug_matches

    action = str(fields.get("action") or "").strip().lower()
    value = fields.get("value") or fields.get("assigned_host") or fields.get("status")
    if action == "assign_host":
        value = _host_name(value)
    if action in ("assign_host", "update_status") and not value:
        return _failure("Say which host or status to set.")

    trip_ids = [str(i) for i in fields.get("trip_ids") or []]
    if not trip_ids:
        slug, error = _retreat_or_error(fields, db)
        if error:
            return error
        left_out = CANCELLED_STATUSES | {"COMPLETED"} | ({"MEDICAL_FREEZE"} if action == "stage_broadcast" else set())
        trip_ids = [
            t.id for t in db.query(CRMTrip).all()
            if _slug_matches(t.sanctuary_slug, slug) and (t.status or "").strip().upper() not in left_out
        ]
    if not trip_ids:
        return _failure("No matching trips found for bulk action.")

    res = execute_bulk_trip_action(
        BulkTripActionRequest(
            trip_ids=trip_ids,
            action=action,
            value=str(value) if value else None,
            message=fields.get("message") or fields.get("broadcast_body"),
        ),
        db=db,
        admin=admin,
    )
    if action == "stage_broadcast":
        n_drafts = len(res.get("staged_draft_ids") or [])
        return {
            "success": True,
            "entity_type": "action_drafts",
            "title": f"Group message ready ({n_drafts} drafts)",
            "summary": f"**{n_drafts}** message(s) are waiting under To approve. Nothing was sent.",
            "target_url": "/portal/drafts",
            "changes": res,
        }
    return {
        "success": True,
        "entity_type": "crm_trips",
        "title": f"Bulk {action.replace('_', ' ').title()} ({res.get('affected_count', 0)} trips)",
        "summary": f"Updated **{res.get('affected_count', 0)}** trip(s) via bulk `{action}`."
        + (" Skipped: " + "; ".join(f"{k['client_name']} ({k['reason']})" for k in res["skipped"]) + "." if res.get("skipped") else ""),
        "changes": res,
    }


def _handle_export_manifest(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMClient, CRMTrip
    from backend.sidecar.routers.crm_enhancements import _slug_matches

    manifest_type = str(fields.get("manifest_type") or "rooming_list").lower()
    named = str(fields.get("sanctuary_slug") or "").strip()
    slug = resolve_cohort_slug(named, db=db)
    if named and not slug:
        return _retreat_or_error(fields, db)[1]
    trips = [t for t in db.query(CRMTrip).all() if (t.status or "").strip().upper() not in INACTIVE_TRIP_STATUSES]
    if slug:
        trips = [t for t in trips if _slug_matches(t.sanctuary_slug, slug)]
    clients_by_id = {c.id: c for c in db.query(CRMClient).all()}

    rows = []
    for t in trips:
        c = clients_by_id.get(t.client_id)
        if manifest_type == "kitchen":
            diet = (c.dietary_requirements or "").strip() if c else ""
            alert = allergy_level(diet, c.health_notes if c else None)
            line = f"• **{t.client_name}** ({t.room_tier}): {diet or 'NOT PROVIDED. Ask the guest before cooking for them.'}"
            if alert == RED_ALERT:
                line += " **ALLERGY ALERT**"
            elif alert:
                line += " **Confirm allergy with guest**"
            if alert and not allergy_level(diet):
                line += " (from their health notes)"
            rows.append(line)
        elif manifest_type == "driver":
            sf = t.smart_flight if isinstance(t.smart_flight, dict) else {}
            flt = f"{sf.get('airline', '')} {sf.get('flight_number', '')}".strip() or "Flight TBD"
            rows.append(f"• **{t.client_name}** — {flt} (Arr: {sf.get('arrival_time') or 'TBD'})")
        else:
            rm = f" · Roommate: {c.companion_name}" if (c and c.companion_name) else ""
            rows.append(f"• **{t.client_name}** — {t.room_tier} [{t.status}]{rm}")

    label_map = {
        "kitchen": "Diets and allergies",
        "driver": "Airport pickups",
        "rooming_list": "Resort Rooming List",
    }
    title = f"{label_map.get(manifest_type, 'Resort Manifest')} ({slug or 'All Cohorts'})"
    body = "\n".join(rows) if rows else "Nobody is booked on this retreat yet."
    return {
        "success": True,
        "entity_type": "crm_trips",
        "title": title,
        "summary": f"**{title}** ({len(rows)} guest(s)):\n{body}",
        "ui_command": {
            "crm_tab": "cohorts" if manifest_type == "rooming_list" else "attendees",
            "sanctuary_slug": slug,
            "export_manifest": manifest_type,
        },
        "changes": {"manifest_type": manifest_type, "guest_count": len(rows), "sanctuary_slug": slug or "all"},
    }


def _handle_upsert_cohort(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.models import SanctuaryCohort
    from backend.sidecar.routers.crm_enhancements import (
        create_crm_cohort, update_crm_cohort, CohortCreateRequest, CohortUpdateRequest,
    )

    slug = str(fields.get("slug") or fields.get("sanctuary_slug") or "").strip().lower()
    title = str(fields.get("title") or "").strip()
    if not slug and title:
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if not slug:
        return {"success": False, "error": "Which retreat? Give its name."}

    parsed_cap: Optional[int] = None
    if "capacity_limit" in fields and fields["capacity_limit"] is not None:
        try:
            parsed_cap = int(fields["capacity_limit"])
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid capacity_limit: '{fields['capacity_limit']}'."}
        if parsed_cap < 1 or parsed_cap > 200:
            return {"success": False, "error": "capacity_limit must be between 1 and 200."}

    existing = db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).first()
    if existing:
        res = update_crm_cohort(
            slug,
            CohortUpdateRequest(
                title=fields.get("title"),
                destination=fields.get("destination"),
                resort_name=fields.get("resort_name"),
                gateway_airport=fields.get("gateway_airport"),
                dates=fields.get("dates"),
                capacity_limit=parsed_cap,
                status=fields.get("status"),
            ),
            db=db,
            admin=admin,
        )
        c = res["cohort"]
        return {
            "success": True,
            "entity_type": "sanctuary_cohorts",
            "record_id": slug,
            "title": f"Retreat updated: {c['title']}",
            "summary": f"Updated **{c['title']}** (up to {c['capacity_limit']} guests).",
            "changes": c,
        }

    if not str(fields.get("dates") or "").strip():
        return _failure("What are the retreat's dates? Nothing was created.")
    destination = str(fields.get("destination") or title or slug.replace("-", " ").title())
    year = re.search(r"\b(20\d{2})\b", f"{fields['dates']} {slug}")
    res = create_crm_cohort(
        CohortCreateRequest(
            slug=slug,
            title=title or slug.replace("-", " ").title(),
            destination=destination,
            country=str(fields.get("country") or "To be confirmed"),
            resort_name=fields.get("resort_name"),
            gateway_airport=str(fields.get("gateway_airport") or "TBC"),
            dates=str(fields["dates"]),
            year=int(year.group(1)) if year else office_today().year,
            investment_starting=str(fields.get("investment_starting") or "Price to be set"),
            capacity_limit=parsed_cap or 12,
            status=str(fields.get("status") or "OPEN").upper(),
        ),
        db=db,
        admin=admin,
    )
    c = res["cohort"]
    return {
        "success": True,
        "entity_type": "sanctuary_cohorts",
        "record_id": c["slug"],
        "title": f"Retreat added: {c['title']}",
        "summary": f"Added **{c['title']}** (up to {c['capacity_limit']} guests).",
        "changes": c,
    }


def _handle_check_cohort_readiness(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_cohort_readiness

    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    res = get_cohort_readiness(slug, db=db)
    total = res.get("guest_count", 0)
    avg = res.get("avg_readiness_pct", 0)
    incomplete = res.get("incomplete_count", 0)
    guest_lines = [
        f"• **{g['client_name']}** ({g['readiness_score']}%): missing {', '.join(g['missing_items'])}"
        for g in (res.get("guests") or [])
        if g.get("missing_items")
    ][:6]
    detail = ("\n" + "\n".join(guest_lines)) if guest_lines else " All guests are 100% ready."
    headline = (
        f"**{slug}** readiness is **{avg}%** across {total} guest(s) ({incomplete} with missing items).{detail}"
        if total
        else f"No guests are booked on **{slug}** yet, so there is no readiness to report."
    )
    return {
        "success": True,
        "entity_type": "sanctuary_cohorts",
        "record_id": slug,
        "title": f"What is missing: {slug}",
        "summary": headline,
        "data": res,
        "changes": {"sanctuary_slug": slug, "avg_readiness_pct": avg, "incomplete_count": incomplete},
    }


def _handle_stage_cohort_chasers(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import stage_cohort_chaser_batch, ChaserBatchRequest

    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    milestone = str(fields.get("milestone") or "T-30").upper()
    if milestone not in ("T-60", "T-30", "T-14", "T-7"):
        milestone = "T-30"
    res = stage_cohort_chaser_batch(
        slug,
        ChaserBatchRequest(milestone=milestone, custom_note=fields.get("custom_note")),
        db=db,
        admin=admin,
    )
    staged = res.get("staged_count", 0)
    return {
        "success": True,
        "entity_type": "action_drafts",
        "record_id": slug,
        "title": f"Reminders ready ({staged} drafts)",
        "summary": f"**{staged}** reminder(s) about missing items for `{slug}` ({milestone}) are waiting under To approve. Nothing was sent.",
        "target_url": "/portal/drafts",
        "changes": {"sanctuary_slug": slug, "milestone": milestone, "staged_count": staged},
    }


def _handle_promote_waitlist(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import promote_waitlist_guest, WaitlistPromoteRequest

    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    raw_hold = fields.get("hold_hours")
    if raw_hold is None:
        hold_hours = 48
    else:
        try:
            hold_hours = int(raw_hold)
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid hold_hours: '{raw_hold}'. Must be an integer between 12 and 168."}
        if hold_hours < 12 or hold_hours > 168:
            return {"success": False, "error": "hold_hours must be between 12 and 168."}
    res = promote_waitlist_guest(
        slug,
        WaitlistPromoteRequest(trip_id=fields.get("trip_id"), hold_hours=hold_hours),
        db=db,
        admin=admin,
    )
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": res.get("trip_id"),
        "title": f"Moved from waitlist: {res.get('guest_name')}",
        "summary": f"Promoted **{res.get('guest_name')}** from waitlist in `{slug}` and held the place for {hold_hours} hours. An offer is waiting under To approve.",
        "target_url": "/portal/drafts",
        "changes": res,
    }


def _handle_find_roommate_matches(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_cohort_roommate_matches

    slug, error = _retreat_or_error(fields, db)
    if error:
        return error
    res = get_cohort_roommate_matches(slug, db=db)
    solo = res.get("solo_guests", [])
    pairs = res.get("suggested_pairs", [])
    lines = [
        f"• **{p['guest_a']['client_name']}** + **{p['guest_b']['client_name']}** ({p.get('reason', 'Compatible solo guests')})"
        for p in pairs[:5]
    ]
    summary = (
        f"Found **{len(solo)}** unpaired solo guest(s) in `{slug}` ({len(pairs)} suggested pair(s)):\n" + "\n".join(lines)
        if solo
        else f"No unpaired solo guests found in `{slug}`."
    )
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": slug,
        "title": f"Roommate Matches — {slug}",
        "summary": summary,
        "data": res,
        "changes": {"sanctuary_slug": slug, "solo_count": len(solo), "pairs_count": len(pairs)},
    }


def _handle_pair_roommates(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.routers.crm_enhancements import pair_cohort_roommates, PairRoommatesRequest

    trip_a = fields.get("primary_trip_id") or fields.get("trip_id_a")
    trip_b = fields.get("secondary_trip_id") or fields.get("trip_id_b")
    if not trip_a and fields.get("guest_a"):
        _, tr = _find_client_and_trip({"client_name": fields["guest_a"]}, db)
        trip_a = tr.id if tr else None
    if not trip_b and fields.get("guest_b"):
        _, tr = _find_client_and_trip({"client_name": fields["guest_b"]}, db)
        trip_b = tr.id if tr else None

    if not trip_a or not trip_b:
        return _failure("Both guests must have active trips to pair as roommates.")

    # The pair decides the retreat: they must be on the same one.
    first = db.query(CRMTrip).filter((CRMTrip.id == str(trip_a)) | (CRMTrip.crm_trip_id == str(trip_a))).first()
    slug = first.sanctuary_slug if first else str(fields.get("sanctuary_slug") or "")
    split = _parse_bool(fields.get("split_folio_evenly", fields.get("split_folio_50_50")) or False, "whether to split the bill")
    res = pair_cohort_roommates(
        slug,
        PairRoommatesRequest(
            primary_trip_id=str(trip_a),
            secondary_trip_id=str(trip_b),
            shared_room_tier=fields.get("room_tier"),
            split_folio_evenly=split,
        ),
        db=db,
        admin=admin,
    )
    names = " & ".join(res.get("paired") or [])
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": str(trip_a),
        "title": f"Paired Roommates — {names}",
        "summary": f"Paired **{names}** as shared roommates in `{slug}`" + (" and split the cost evenly" if split else "") + " and prepared an introduction for each of them, waiting under To approve.",
        "target_url": "/portal/drafts",
        "changes": res,
    }


def _handle_record_payment(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    """Records money through the same ledger route as Billing, so limits and duplicate checks are the same."""
    from backend.sidecar.routers.crm import record_trip_split_payment
    from backend.sidecar.routers.crm_enhancements import get_live_fx_rates

    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return _failure("Could not locate guest trip to record payment.")

    currency = str(fields.get("currency") or "USD").strip().upper()
    if fields.get("settle_balance"):
        currency = "USD"
        amount = round(float(trip.total_investment or 0.0) - compute_trip_paid(trip), 2)
        if amount <= 0:
            return _failure(f"{client.full_name} has no remaining balance to settle.")
    else:
        amount, error = _money(fields.get("amount"), "payment amount")
        if error or amount is None:
            return error or _failure("Payment amount is required.")

    payment: Dict[str, Any] = {
        "amount": amount,
        "currency": currency,
        "payment_method": str(fields.get("payment_method") or "NOT_SPECIFIED"),
        "transaction_reference": fields.get("transaction_reference"),
        "notes": str(fields.get("note") or ("Settled remaining balance" if fields.get("settle_balance") else "Recorded through the KAI Assistant")),
    }
    if currency != "USD":
        rate = (get_live_fx_rates().get("rates") or {}).get(currency)
        if not rate:
            return _failure(f"There is no exchange rate for {currency}. Record the payment in Billing with the rate your bank used.")
        payment["fx_rate"] = float(rate)
    res = record_trip_split_payment(trip.id, payload=payment, db=db, admin=admin)
    original = f" ({amount:,.2f} {currency} at {payment['fx_rate']:.4f})" if currency != "USD" else ""
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Recorded Payment — {client.full_name}",
        "summary": (
            f"Recorded **${res['amount_recorded']:,.2f} USD** for **{client.full_name}**{original}. "
            f"Total paid: **${res['total_paid']:,.2f}** · Balance due: **${res['remaining_balance']:,.2f}**. "
            "A receipt is waiting for your review in /portal/drafts."
        ),
        "changes": {
            "client_name": client.full_name,
            "payment_recorded": f"${res['amount_recorded']:,.2f}",
            "total_paid": res["total_paid"],
            "remaining_balance": res["remaining_balance"],
            "status": res["trip_status"],
            "draft_id": res["draft_id"],
        },
    }


def _handle_cancellation_policy(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    """Previews what Billing would refund if the guest cancelled today. Changes nothing."""
    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return _failure("Could not locate guest trip to calculate cancellation policy.")
    if (trip.status or "").upper() in CANCELLED_STATUSES:
        return _failure(f"{client.full_name}'s trip is already cancelled.")
    start, _ = parse_trip_window(trip.dates)
    if not start:
        return _failure(f"{client.full_name}'s trip has no readable start date ('{trip.dates}'), and the refund depends on it. Add the date first.")

    days_out = (start - office_today()).days
    paid = compute_trip_net_paid(trip)
    terms = cancellation_terms(paid, float(trip.deposit_amount or 0.0), days_out)
    with_certificate = (
        f" With a doctor's certificate, all ${paid:,.2f} becomes credit instead." if 30 <= days_out <= 60 and paid else ""
    )
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Cancellation Calculation — {client.full_name}",
        "summary": (
            f"If **{client.full_name}** cancels today, {days_out} days before arrival, with **${paid:,.2f}** paid: "
            f"refund **${terms['cash_refund']:,.2f}**, credit **${terms['concierge_credit']:,.2f}**, "
            f"kept **${terms['forfeiture_penalty']:,.2f}**.{with_certificate} Nothing has been cancelled."
        ),
        "changes": {
            "client_name": client.full_name,
            "days_before_arrival": days_out,
            "amount_paid": paid,
            "refundable_usd": terms["cash_refund"],
            "credit_usd": terms["concierge_credit"],
            "retained_usd": terms["forfeiture_penalty"],
            "policy_tier": terms["policy_tier"],
        },
    }


def _handle_upsert_commission(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMCommissionEntry
    from backend.sidecar.routers.crm_enhancements import (
        create_crm_commission, update_crm_commission, CommissionCreateRequest, CommissionUpdateRequest,
    )

    client, trip = _find_client_and_trip(fields, db)
    vax = str(fields.get("vax_reservation_number") or "").strip() or None
    query = db.query(CRMCommissionEntry)
    existing = None
    if fields.get("commission_id"):
        existing = query.filter(CRMCommissionEntry.id == str(fields["commission_id"])).first()
        if not existing:
            return _failure("That commission is no longer on the ledger.")
    elif vax:
        existing = query.filter(CRMCommissionEntry.vax_reservation_number == vax).first()
    if not existing and trip and not fields.get("commission_id"):
        for_trip = query.filter(CRMCommissionEntry.trip_id == trip.id).all()
        if len(for_trip) > 1:
            return _failure(f"{client.full_name}'s trip has {len(for_trip)} commissions. Give the VAX reservation number.")
        existing = for_trip[0] if for_trip and (not vax or not for_trip[0].vax_reservation_number) else None

    gross, gross_error = _money(fields.get("gross_booking_amount"), "gross_booking_amount", allow_zero=True)
    raw_expected = fields.get("expected_commission") if fields.get("expected_commission") is not None else fields.get("expected_amount_usd")
    expected, expected_error = _money(raw_expected, "expected_commission", allow_zero=True)
    rate, rate_error = _money(fields.get("commission_rate_pct"), "commission_rate_pct", allow_zero=True)
    error = gross_error or expected_error or rate_error
    if not error and rate is not None and rate > 50:
        error = _failure("commission_rate_pct must be between 0 and 50.")
    if error:
        return error

    if existing:
        wanted = {
            "status": str(fields["status"]).upper() if fields.get("status") else None,
            "gross_booking_amount": gross,
            "commission_rate_pct": rate,
            "expected_commission": expected,
            "notes": fields.get("notes"),
            "vax_reservation_number": vax,
        }
        wanted = {k: v for k, v in wanted.items() if v is not None and v != getattr(existing, k)}
        if not wanted:
            return _failure(f"The commission for {existing.client_name} already says that.")
        e = update_crm_commission(existing.id, CommissionUpdateRequest(**wanted), db=db, admin=admin)["entry"]
        return {
            "success": True,
            "entity_type": "crm_commission_entries",
            "record_id": e["id"],
            "title": f"Commission {e['status']} — {e['supplier_name']}",
            "summary": f"Updated commission for **{e['client_name']}** ({e['supplier_name']}, ${e['expected_commission']:,.2f}) to **{e['status']}**.",
            "changes": e,
        }

    client_name = client.full_name if client else str(fields.get("client_name") or "").strip()
    if not client_name:
        return _failure("Which guest is this commission for?")
    if gross is None:
        gross = round(float(trip.total_investment or 0.0), 2) if trip else 0.0
    if expected is None and gross <= 0:
        return _failure(f"There is no booking total for {client_name} to work a commission out from. Give the amount.")
    slug = trip.sanctuary_slug if trip else None
    if not slug:
        slug, error = _retreat_or_error(fields, db)
        if error:
            return error
    e = create_crm_commission(
        CommissionCreateRequest(
            trip_id=trip.id if trip else None,
            sanctuary_slug=slug,
            client_name=client_name,
            vax_reservation_number=vax,
            supplier_name=str(fields.get("supplier_name") or "ALGV / VAX VacationAccess"),
            gross_booking_amount=gross,
            commission_rate_pct=rate if rate is not None else EXPECTED_COMMISSION_PCT,
            expected_commission=expected,
            status=str(fields.get("status") or "EXPECTED").upper(),
            notes=fields.get("notes"),
        ),
        db=db,
        admin=admin,
    )["entry"]
    return {
        "success": True,
        "entity_type": "crm_commission_entries",
        "record_id": e["id"],
        "title": f"Logged Commission — {e['supplier_name']}",
        "summary": f"Logged **${e['expected_commission']:,.2f}** ({e['status']}) commission for **{e['client_name']}** ({e['supplier_name']}).",
        "changes": e,
    }


def _handle_query_fx_rates(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_live_fx_rates

    res = get_live_fx_rates()
    rates = res.get("rates") or {}
    pairs = ", ".join(f"1 {k} = ${v} USD" for k, v in rates.items() if k != "USD")
    return {
        "success": True,
        "entity_type": "fx_rates",
        "title": "Exchange rates for US dollars",
        "summary": f"**FX Rates** ({res.get('source', 'live')}): {pairs}.",
        "data": res,
        "changes": rates,
    }


def _handle_create_task(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import create_crm_task, AdvisorTaskCreateRequest

    client, trip = _find_client_and_trip(fields, db)
    title = str(fields.get("title") or "").strip() or (f"Follow up with {client.full_name}" if client else "Follow-up task")
    host = str(fields.get("assigned_to") or "Kareena Islam").strip()
    if host.lower() == "armaan":
        host = "Armaan Islam"
    elif host.lower() == "kareena":
        host = "Kareena Islam"

    raw_priority = str(fields.get("priority") or "NORMAL").strip().upper()
    if raw_priority in ("HIGH", "URGENT", "CRITICAL", "P0", "P1"):
        norm_priority = "HIGH"
    elif raw_priority in ("LOW", "MINOR", "P3"):
        norm_priority = "LOW"
    else:
        norm_priority = "NORMAL"

    res = create_crm_task(
        AdvisorTaskCreateRequest(
            client_id=client.id if client else None,
            client_name=client.full_name if client else fields.get("client_name"),
            trip_id=trip.id if trip else None,
            title=title,
            notes=fields.get("notes") or fields.get("description"),
            due_date=fields.get("due_date"),
            priority=norm_priority,
            assigned_to=host,
        ),
        db=db,
        admin=admin,
    )
    t = res["task"]
    due_note = f" (due {t['due_date']})" if t.get("due_date") else ""
    return {
        "success": True,
        "entity_type": "crm_advisor_tasks",
        "record_id": t["id"],
        "title": f"Task added: {t['title']}",
        "summary": f"Added task **{t['title']}** assigned to **{t['assigned_to']}**{due_note}.",
        "changes": t,
    }


_TASK_COMMAND_WORDS = _NAME_STOPWORDS | {"done", "finish", "finished", "completed", "reminder", "follow", "up", "to", "days", "day", "week"}


def _find_open_task(fields: Dict[str, Any], db: Session) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """The one open task a request means. When several fit, they are listed instead of picking one."""
    from backend.sidecar.models import CRMAdvisorTask

    if fields.get("task_id"):
        task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == str(fields["task_id"])).first()
        return (task, None) if task else (None, _failure("No matching open advisor task found."))

    query = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.status != "DONE")
    whose = ""
    names: set = set()
    if fields.get("client_id") or fields.get("client_name"):
        client, _ = _find_client_and_trip({"client_id": fields.get("client_id"), "client_name": fields.get("client_name")}, db)
        if not client:
            return None, _failure(f"No matching client found for '{fields.get('client_name') or fields.get('client_id')}'.")
        query = query.filter(CRMAdvisorTask.client_id == client.id)
        whose = f" for {client.full_name}"
        names = set(re.findall(r"[a-z]{3,}", (client.full_name or "").lower()))
    tasks = query.order_by(CRMAdvisorTask.due_date.asc().nullslast(), CRMAdvisorTask.created_at.desc()).all()

    title = str(fields.get("title") or "").strip().lower()
    if title:
        tasks = [t for t in tasks if title in (t.title or "").lower()]
        if not tasks:
            return None, _failure(f"No open advisor task{whose} matching '{fields['title']}'.")
    elif fields.get("query") and len(tasks) > 1:
        words = set(re.findall(r"[a-z]{3,}", str(fields["query"]).lower())) - _TASK_COMMAND_WORDS - names
        scored = [(len(words & set(re.findall(r"[a-z]{3,}", (t.title or "").lower()))), t) for t in tasks]
        best = max(score for score, _ in scored)
        if best:
            tasks = [t for score, t in scored if score == best]

    if not tasks:
        return None, _failure(f"No open advisor task found{whose}.")
    if len(tasks) > 1:
        listed = "; ".join(f"'{t.title}'" + (f" (due {t.due_date})" if t.due_date else "") for t in tasks[:5])
        return None, _failure(f"Which task{whose}? There are {len(tasks)} open: {listed}.")
    return tasks[0], None


def _handle_update_task(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import update_crm_task, AdvisorTaskUpdateRequest

    task, error = _find_open_task(fields, db)
    if error:
        return error

    changes = {
        "status": str(fields["status"]).upper() if fields.get("status") else None,
        "due_date": fields.get("due_date"),
        "assigned_to": _host_name(fields.get("assigned_to")),
        "priority": str(fields["priority"]).upper() if fields.get("priority") else None,
    }
    changes = {k: v for k, v in changes.items() if v}  # A field left out keeps its value; null would clear it.
    if not changes:
        return _failure(f"What should change on the task '{task.title}'?")
    res = update_crm_task(
        task.id,
        AdvisorTaskUpdateRequest(**changes),
        db=db,
        admin=admin,
    )
    t = res["task"]
    return {
        "success": True,
        "entity_type": "crm_advisor_tasks",
        "record_id": t["id"],
        "title": f"Updated Task — {t['title']}",
        "summary": f"Updated task **{t['title']}** (status: **{t['status']}**, assigned: {t['assigned_to']}, due: {t.get('due_date') or 'unset'}).",
        "changes": t,
    }


def _handle_query_tasks(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import list_crm_tasks

    status_filter = str(fields.get("status") or "OPEN").upper()
    overdue_only = _parse_bool(fields.get("overdue_only") or False, "whether to list overdue tasks only")
    tasks = list_crm_tasks(status=status_filter, assigned_to=fields.get("assigned_to"), db=db)
    if overdue_only:
        tasks = [t for t in tasks if t.get("is_overdue")]

    lines = [
        f"• **{t['title']}** — {t.get('assigned_to')} (Due: {t.get('due_date') or 'TBD'}, {t.get('priority')})"
        for t in tasks[:8]
    ]
    label = "Overdue Advisor Tasks" if overdue_only else f"{status_filter.title()} Advisor Tasks"
    summary = f"**{label}** ({len(tasks)}):\n" + "\n".join(lines) if tasks else f"No {label.lower()} right now."
    return {
        "success": True,
        "entity_type": "crm_advisor_tasks",
        "title": f"{label} ({len(tasks)})",
        "summary": summary,
        "data": tasks,
        "changes": {"count": len(tasks), "overdue_only": overdue_only},
    }


def _handle_inspect_audit_log(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_crm_audit_log

    try:
        limit = int(fields.get("limit") if fields.get("limit") is not None else 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(100, limit))
    items = get_crm_audit_log(limit=limit, entity_type=fields.get("entity_type"), operator_email=None, db=db)
    lines = [
        f"• `{it.get('action')}` on {it.get('entity_type')} by {it.get('operator_email') or 'staff'}"
        for it in items[:8]
    ]
    summary = (
        f"**Recent Staff Audit Log** ({len(items)} events):\n" + "\n".join(lines)
        if items
        else "No recent staff audit events logged yet."
    )
    return {
        "success": True,
        "entity_type": "audit_events",
        "title": f"Change history ({len(items)} entries)",
        "summary": summary,
        "data": items,
        "changes": {"events_count": len(items)},
    }


def _handle_stage_communication(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.models import ActionDraft

    client, trip = _find_client_and_trip(fields, db)
    if not client:
        asked = fields.get("client_name") or fields.get("guest_name")
        return _failure(f"No guest matches '{asked}', so no draft was written." if asked else "Which guest is this message for?")
    guest_name = client.full_name
    channel = str(fields.get("channel") or "email").lower()
    draft_type = "whatsapp_reply" if ("whatsapp" in channel or "sms" in channel) else "email_reply"
    if draft_type == "email_reply" and (not client.email or is_placeholder_email(client.email)):
        return _failure(f"{guest_name} has no email address on file, so the draft would have nowhere to go. Add one first.")
    if draft_type == "whatsapp_reply" and len(_digits_only(client.phone)) < 7:
        return _failure(f"{guest_name} has no phone number on file, so the draft would have nowhere to go. Add one first.")
    subject_raw = str(fields.get("subject") or f"KAI Wellness Retreat — Personal Follow-Up for {guest_name}")
    # Strip CRLF/newlines (prevents email header injection) and script/HTML tags
    subject_clean = re.sub(r"<script[^>]*>.*?</script>", " ", subject_raw, flags=re.IGNORECASE | re.DOTALL)
    subject_clean = re.sub(r"<[^>]+>", " ", subject_clean)
    subject = re.sub(r"[\r\n]+", " ", subject_clean).strip()
    subject = re.sub(r"\s{2,}", " ", subject) or f"KAI Wellness Retreat — Personal Follow-Up for {guest_name}"

    first_name = (guest_name.strip().split()[0]) if guest_name.strip() else "Guest"
    body_raw = str(fields.get("body") or (
        f"Dear {first_name},\n\n"
        "Your trip is coming up. Is there anything you need help with, such as flights, your room or food?\n\n"
        "Warm regards,\nThe KAI team"
    ))
    body_clean = re.sub(r"<script[^>]*>.*?</script>", "", body_raw, flags=re.IGNORECASE | re.DOTALL)
    body_clean = re.sub(r"<[^>]+>", "", body_clean)
    body = body_clean.replace("\r\n", "\n").replace("\r", "\n").strip()
    content = f"Subject: {subject}\n\n{body}" if draft_type == "email_reply" else body

    draft = ActionDraft(
        type=draft_type,
        guest_name=guest_name,
        recipient_email=client.email,
        recipient_phone=client.phone,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips" if trip else "crm_clients",
        target_entity_id=trip.id if trip else client.id,
    )
    db.add(draft)
    db.flush()
    _audit_copilot(db, admin, "COPILOT_STAGE_DRAFT", "action_drafts", draft.id, {"guest_name": guest_name, "channel": channel})
    db.commit()
    return {
        "success": True,
        "entity_type": "action_drafts",
        "record_id": str(draft.id),
        "title": f"{channel.title()} draft ready: {guest_name}",
        "summary": f"{'An email' if channel == 'email' else 'A WhatsApp'} draft for **{guest_name}** is waiting under To approve. Nothing was sent.",
        "target_url": "/portal/drafts",
        "changes": {"draft_id": draft.id, "guest_name": guest_name, "channel": channel, "status": "pending_review"},
    }


def _handle_trip_letter(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    """One of the standard letters about a booking, put under To approve."""
    from backend.sidecar.routers.crm import automate_trip_outreach

    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return _failure("That guest has no booking yet, so there is no letter to write.")
    res = automate_trip_outreach(trip.id, None, action_type=str(fields.get("letter") or ""), db=db, admin=admin)
    return {
        "success": True, "entity_type": "action_drafts", "record_id": str(res["draft_id"]),
        "title": f"Letter ready: {client.full_name}", "summary": f"{res['message']} Nothing was sent.",
        "target_url": "/portal/drafts", "changes": {"draft_id": res["draft_id"], "guest_name": client.full_name},
    }


def _handle_undo_change(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.services.undo import undo

    title = undo(db, str(fields.get("undo_id") or ""), admin)
    return {"success": True, "entity_type": "crm", "title": "Undone", "summary": f"Undone: {title}", "changes": {}}


def _handle_run_milestone_sweep(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from datetime import date as date_cls
    from backend.sidecar.services.milestone_scheduler import run_milestone_sweep

    ref_date = None
    if fields.get("reference_date"):
        try:
            ref_date = date_cls.fromisoformat(str(fields["reference_date"]).strip())
        except ValueError:
            ref_date = None

    res = run_milestone_sweep(
        db=db,
        operator=admin,
        today=ref_date,
        dry_run=_parse_bool(fields.get("dry_run") or False, "whether this is a trial run"),
        target_slug=fields.get("sanctuary_slug") or None,
    )
    staged = res.get("staged_count", 0)
    skipped = res.get("skipped_duplicates", 0)
    cohorts = res.get("matched_cohorts") or []
    cohort_names = ", ".join(f"{c['slug']} ({c['milestone']})" for c in cohorts) or "none is 60, 30, 14 or 7 days away today"
    return {
        "success": True,
        "entity_type": "action_drafts",
        "title": "Reminders before departure",
        "summary": (
            f"Reminders checked ({res['date']}). Retreats: **{cohort_names}**. "
            f"**{staged}** new reminder(s) are waiting under To approve ({skipped} were already there). Nothing was sent."
        ),
        "target_url": "/portal/drafts",
        "changes": res,
    }


def _handle_check_comms_health(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.routers.health import get_communications_health

    status = get_communications_health()
    return {
        "success": True,
        "entity_type": "system_health",
        "title": "Email status",
        "summary": (
            f"**Sending email:** {status['email_mode']} · "
            f"**Email service (Resend):** {'ready' if status['resend_configured'] else 'not set up'} · "
            f"**Backup email server:** {'ready' if status['smtp_fallback_configured'] else 'not set up'} · "
            f"**WhatsApp:** {'on' if status['whatsapp_live'] else 'off, nothing is really sent'} · "
            f"**Daily reminders:** {'set up' if status['cron_secret_configured'] else 'not set up'}"
        ),
        "target_url": "/portal/drafts",
        "changes": status,
    }


def _handle_query_guest_summary(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import _compute_trip_paid, compute_trip_readiness
    from backend.sidecar.services.missing_items import listed, missing_items

    client, trip = _find_client_and_trip(fields, db)
    if not client:
        return _failure("Could not locate guest profile.")

    if trip:
        paid = _compute_trip_paid(trip)
        total = float(trip.total_investment or 0.0)
        balance = max(0.0, round(total - paid, 2))
        readiness = compute_trip_readiness(trip, client)
        needed = [item.staff for item in missing_items(trip, client, _cohort_row(trip.sanctuary_slug or "", db), office_today()) if item.key != "balance"]
        owes = f"still owes **${balance:,.2f}**" if balance else "has paid in full"
        summary = f"**{client.full_name}** {owes} for {trip.title}: ${paid:,.2f} of ${total:,.2f} paid."
        summary += f"\nStill needed: {listed(needed)}." if needed else "\nNothing else is missing."
        return {
            "success": True,
            "entity_type": "crm_clients",
            "record_id": client.id,
            "title": f"Guest Summary — {client.full_name}",
            "summary": summary,
            "data": {"paid": paid, "balance": balance, "total": total, "readiness_score": readiness["readiness_score"]},
            "changes": {"client_name": client.full_name, "balance_due": balance, "paid": paid},
        }

    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": client.id,
        "title": f"Guest Summary — {client.full_name}",
        "summary": f"**{client.full_name}** has no booking yet, so nothing is owed.",
        "changes": {"client_name": client.full_name},
    }


def _handle_ui_command(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    cmd = dict(fields)
    if cmd.get("open_guest_name") and not cmd.get("open_guest_id"):
        client, _ = _find_client_and_trip({"client_name": cmd["open_guest_name"]}, db)
        if not client:
            return _failure(f"No single guest matches '{cmd['open_guest_name']}'.")
        cmd["open_guest_id"] = client.id
        cmd["open_guest_name"] = client.full_name
    label = str(cmd.get("title") or "Portal Navigation")
    return {
        "success": True,
        "entity_type": "portal_ui",
        "title": label,
        "summary": f"**{label}**.",
        "target_url": cmd.get("route") or "/portal/crm",
        "ui_command": cmd,
        "changes": cmd,
    }


# =============================================================================
# 4. DECLARATIVE UNIVERSAL TOOL REGISTRY
# =============================================================================

class UniversalToolkitRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, ToolDefinition] = {}
        self._register_defaults()

    def register(self, tool: ToolDefinition) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDefinition]:
        return self._tools.get(name)

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> List[Dict[str, Any]]:
        return [t.to_catalog_dict() for t in self._tools.values()]

    def _register_defaults(self) -> None:
        for td in [
            ToolDefinition("upsert_client", "Create / Update Guest", "clients_hygiene", ToolTier.TIER_B_CRM_WRITE, "Create or update CRMClient profile, dietary, alumni, referral, or roommate opt-in.", handler=_handle_upsert_client),
            ToolDefinition("toggle_client_compliance", "Update Waiver / Medical Clearance", "clients_hygiene", ToolTier.TIER_B_CRM_WRITE, "Toggle waiver_status or medical_clearance_status on a guest.", handler=_handle_toggle_compliance),
            ToolDefinition("log_client_activity", "Log Guest Activity", "clients_hygiene", ToolTier.TIER_B_CRM_WRITE, "Log call, WhatsApp, or internal note to guest timeline.", low_risk=True, handler=_handle_log_activity),
            ToolDefinition("detect_duplicate_clients", "Detect Duplicate Guests", "clients_hygiene", ToolTier.TIER_A_READ_NAV, "Detect duplicate CRMClient profiles.", handler=_handle_detect_duplicates),
            ToolDefinition("merge_duplicate_clients", "Merge Duplicate Guests", "clients_hygiene", ToolTier.TIER_B_CRM_WRITE, "Merge a duplicate guest into the main profile.", handler=_handle_merge_duplicates),
            ToolDefinition("create_trip", "Create Reservation", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Create a new CRMTrip reservation.", handler=_handle_create_trip),
            ToolDefinition("update_trip", "Update Trip / Host / Flight", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Update trip status, room, dates, flight, host advisor, or itinerary blocks.", handler=_handle_update_trip),
            ToolDefinition("bulk_trip_action", "Bulk Trip Action", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Bulk assign host, update status, or stage group broadcast drafts.", handler=_handle_bulk_trip_action),
            ToolDefinition("export_manifest", "Make a list", "trips_bulk", ToolTier.TIER_A_READ_NAV, "Make a room list, a list of diets, or a list of airport pickups.", target_tab="cohorts", handler=_handle_export_manifest),
            ToolDefinition("upsert_cohort", "Add or change a retreat", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Add a retreat or change its details.", target_tab="cohorts", handler=_handle_upsert_cohort),
            ToolDefinition("check_cohort_readiness", "Check what is missing", "cohorts_waitlist", ToolTier.TIER_A_READ_NAV, "See which guests still owe documents, flights or payments.", target_tab="cohorts", handler=_handle_check_cohort_readiness),
            ToolDefinition("stage_cohort_chasers", "Stage Chaser Batch", "cohorts_waitlist", ToolTier.TIER_C_EXTERNAL_DRAFT, "Stage T-60/T-30/T-14/T-7 missing-items chaser drafts into /portal/drafts.", target_url="/portal/drafts", target_tab="cohorts", handler=_handle_stage_cohort_chasers),
            ToolDefinition("promote_waitlist_guest", "Promote Waitlist Guest", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Promote top waitlisted guest with 48h hold and stage offer draft.", target_tab="cohorts", handler=_handle_promote_waitlist),
            ToolDefinition("find_roommate_matches", "Find Roommate Matches", "cohorts_waitlist", ToolTier.TIER_A_READ_NAV, "Find compatible solo guests seeking roommates.", target_tab="cohorts", handler=_handle_find_roommate_matches),
            ToolDefinition("pair_roommates", "Pair two guests in one room", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Pair two solo guests into a shared room with optional 50/50 split.", target_tab="cohorts", handler=_handle_pair_roommates),
            ToolDefinition("record_payment", "Record Payment / Settle Balance", "billing_commissions", ToolTier.TIER_B_CRM_WRITE, "Record USD/FX payment or settle remaining balance.", target_tab="billing", handler=_handle_record_payment),
            ToolDefinition("calculate_cancellation_policy", "Cancellation Policy Calculation", "billing_commissions", ToolTier.TIER_A_READ_NAV, "Calculate refund/forfeiture under 60/30-day policy.", target_tab="billing", handler=_handle_cancellation_policy),
            ToolDefinition("upsert_commission", "Log / Update VAX Commission", "billing_commissions", ToolTier.TIER_B_CRM_WRITE, "Log commission or transition EXPECTED -> INVOICED -> PAID.", target_tab="billing", handler=_handle_upsert_commission),
            ToolDefinition("query_fx_rates", "Show exchange rates", "billing_commissions", ToolTier.TIER_A_READ_NAV, "Query live/fallback USD exchange rates.", target_tab="billing", handler=_handle_query_fx_rates),
            ToolDefinition("create_advisor_task", "Create Advisor Task", "tasks_audit", ToolTier.TIER_B_CRM_WRITE, "Create a follow-up task assigned to Kareena or Armaan.", low_risk=True, handler=_handle_create_task),
            ToolDefinition("update_advisor_task", "Update Advisor Task", "tasks_audit", ToolTier.TIER_B_CRM_WRITE, "Complete, snooze, or reassign an advisor task.", low_risk=True, handler=_handle_update_task),
            ToolDefinition("query_advisor_tasks", "Show tasks", "tasks_audit", ToolTier.TIER_A_READ_NAV, "List open or overdue advisor tasks.", handler=_handle_query_tasks),
            ToolDefinition("inspect_audit_log", "Show change history", "tasks_audit", ToolTier.TIER_A_READ_NAV, "Inspect recent staff AuditEvent mutations.", handler=_handle_inspect_audit_log),
            ToolDefinition("stage_guest_communication", "Stage Guest Draft", "external_comms", ToolTier.TIER_C_EXTERNAL_DRAFT, "Write an email or WhatsApp draft for review. It is not sent.", target_url="/portal/drafts", handler=_handle_stage_communication),
            ToolDefinition("stage_trip_letter", "Write a standard letter", "external_comms", ToolTier.TIER_C_EXTERNAL_DRAFT, "Write the welcome letter, packing list or after-the-retreat letter for review. It is not sent.", target_url="/portal/drafts", handler=_handle_trip_letter),
            ToolDefinition("undo_change", "Undo a change", "tasks_audit", ToolTier.TIER_B_CRM_WRITE, "Take back the last change saved through the assistant.", handler=_handle_undo_change),
            ToolDefinition("run_milestone_sweep", "Prepare reminders before departure", "cohorts_waitlist", ToolTier.TIER_C_EXTERNAL_DRAFT, "Prepare reminders 60, 30, 14 and 7 days before each retreat.", target_url="/portal/drafts", handler=_handle_run_milestone_sweep),
            ToolDefinition("check_communications_health", "Check email status", "system_ops", ToolTier.TIER_A_READ_NAV, "Inspect Resend, SMTP fallback, WhatsApp, and milestone cron readiness.", target_url="/portal/drafts", handler=_handle_check_comms_health),
            ToolDefinition("query_guest_summary", "Guest Balance & Readiness Summary", "clients_hygiene", ToolTier.TIER_A_READ_NAV, "Instant Tier A summary of a guest's balance due, paid amount, flight, compliance, and readiness.", handler=_handle_query_guest_summary),
            ToolDefinition("crm_ui_command", "Portal UI Navigation", "ui_navigation", ToolTier.TIER_A_READ_NAV, "Navigate portal routes, switch CRM tabs, apply lenses, open drawers or modals.", handler=_handle_ui_command),
        ]:
            self.register(td)


UNIVERSAL_TOOLKIT = UniversalToolkitRegistry()


# =============================================================================
# 5. MULTI-STEP CHAINING & DETERMINISTIC NL INTENT PARSER
# =============================================================================

def _split_compound_clauses(text: str) -> List[str]:
    protected = re.sub(
        r"\b(pair|match|merge)\s+([A-Za-z\-]+(?:\s+[A-Za-z\-]+)?)\s+and\s+([A-Za-z\-]+(?:\s+[A-Za-z\-]+)?)",
        r"\1 \2 __AND__ \3",
        text,
        flags=re.IGNORECASE,
    )
    parts = re.split(
        r"\s*(?:;\s*|,\s+and\s+then\s+|,\s+and\s+|,\s+then\s+|\s+and\s+then\s+|\s+then\s+|"
        r"\s+and\s+(?=(?:mark|set|assign|add|create|log|record|update|change|stage|send|draft|check|show|open|snooze|complete|promote|pair|merge|settle|email|whatsapp|call|put|move|upgrade|remind)\b)|"
        r",\s+(?=(?:mark|set|assign|add|create|log|record|update|change|stage|send|draft|check|show|open|snooze|complete|promote|pair|merge|settle|email(?!\s*:|\s+\S+@)|whatsapp|put|move|upgrade|remind)\b))",
        protected,
        flags=re.IGNORECASE,
    )
    return [p.replace("__AND__", "and").strip(" ,.;") for p in parts if p and p.strip(" ,.;")]


def _extract_iso_date(text: str) -> Optional[str]:
    m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
    return m.group(1) if m else None


def _extract_money_and_currency(text: str) -> Tuple[Optional[float], str]:
    currency = "USD"
    cur_m = re.search(r"\b(MXN|EUR|CHF|CAD|GBP|USD)\b", text, re.IGNORECASE)
    if cur_m:
        currency = cur_m.group(1).upper()
    elif "€" in text or "euro" in text.lower():
        currency = "EUR"
    elif "peso" in text.lower():
        currency = "MXN"

    k_m = re.search(r"\$?\s*(\d+(?:\.\d+)?)\s*k\b", text, re.IGNORECASE)
    if k_m:
        return round(float(k_m.group(1)) * 1000.0, 2), currency
    dol_m = re.search(r"[\$€]\s*(\d[\d,]*(?:\.\d{1,2})?)", text)
    if dol_m:
        return float(dol_m.group(1).replace(",", "")), currency
    num_cur_m = re.search(r"\b(\d[\d,]*(?:\.\d{1,2})?)\s*(?:USD|MXN|EUR|CHF|CAD|GBP|dollars?|euros?|pesos?)\b", text, re.IGNORECASE)
    if num_cur_m:
        return float(num_cur_m.group(1).replace(",", "")), currency
    pay_m = re.search(r"\b(?:pay(?:ment)?|paid|deposit|commission|amount|of)\s+(\d[\d,]*(?:\.\d{1,2})?)\b", text, re.IGNORECASE)
    if pay_m:
        return float(pay_m.group(1).replace(",", "")), currency
    return None, currency


def _extract_host(text: str) -> Optional[str]:
    tl = text.lower()
    if "armaan" in tl:
        return "Armaan Islam"
    if "kareena" in tl:
        return "Kareena Islam"
    return None


def _build_disambiguation(original_clause: str, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    options = []
    for c in candidates[:5]:
        subtitle = " · ".join(x for x in [c.get("email"), c.get("sanctuary_slug"), c.get("room_tier")] if x)
        first = (c["full_name"] or "").split()[0]
        reply = original_clause
        if c["full_name"].lower() not in reply.lower():
            reply = re.sub(rf"\b{re.escape(first)}(?:'s)?\b", c["full_name"], reply, count=1, flags=re.IGNORECASE)
        if c["full_name"].lower() not in reply.lower():
            reply = f"{original_clause} ({c['full_name']})"
        if c.get("email") and sum(o["full_name"].lower() == c["full_name"].lower() for o in candidates) > 1:
            reply = f"{reply} ({c['email']})"  # two guests share the name, so only the address tells them apart
        options.append({
            "client_id": c["client_id"],
            "label": c["full_name"],
            "subtitle": subtitle or "CRM Guest",
            "reply_text": reply,
        })
    return {
        "reason": "ambiguous_guest",
        "prompt": "Multiple guests match that name — pick the guest you meant:",
        "options": options,
    }


# What the menu and the CRM tabs are called on screen.
ROUTE_NAMES = {
    "/portal/drafts": "To approve", "/portal/calendar": "Calendar", "/portal/travel-logistics": "Weather, Maps & Dining",
    "/portal/vendors": "Vendors & Suppliers", "/portal/crm": "Guests & Bookings",
}
TAB_NAMES = {"billing": "Billing", "cohorts": "Retreats", "attendees": "Guests"}

_NEGATION = (
    r"\b(?:not|never|no longer|cannot|neither|nor|refused|refuses|declined|denied|failed to|forgot to|yet to|"
    r"still (?:needs?|has|have) to|(?:is|are|was|were|has|have|had|did|does|do|wo|ca|ai)n'?t)\b"
)
# "Don't forget to record it" and "not only signed it but" ask for or state the thing; they do not deny it.
_REMINDER = r"\b(?:(?:do not|don'?t|never) forget\b(?: to| that)?|not only\b)"
_UNSETTLED = r"\b(?:will|would|should|must|may|might|could|needs? to|has to|have to|to be|if|whether|until|unless|once|when|expects?|promised|tomorrow)\b"
_PAYMENT_WORDS = r"pay|paid|payment|deposit|received?|record|log|settled?"


def _denies(lo: str, words: str) -> bool:
    """
    True when a message says something did not happen: "hasn't paid", "did not sign", "clearance denied".
    The denial has to be about these words: "has not paid but signed the waiver" does not deny the waiver.
    """
    lo = re.sub(_REMINDER, " ", lo)
    said = rf"(?:{words})"
    between = r"(?:\W+(?!(?:pay|paid|payment|deposit|balance|passport|flight|sign|signed|clear|cleared|received)\b)[\w']+){0,3}?\W+"
    return bool(re.search(rf"{_NEGATION}{between}{said}|\b{said}\w*[^.;,:]{{0,25}}\b(?:refused|declined|denied|bounced|failed|reversed)\b", lo))


def _compliance_state(lo: str, done: str, undone: str) -> Optional[bool]:
    """
    Whether a message says a waiver or clearance is done. None when that is not plain ("will be signed Friday",
    "signed the pending waiver"), so that nobody is marked by a guess.
    """
    lo = re.sub(_REMINDER, " ", lo)
    if re.search(r"\b(?:do not|don'?t) (?:mark|record|set|check|tick)\b", lo):
        return None  # an instruction to leave it alone, not news about the guest
    if _denies(lo, rf"{done}|{undone}|sign|return|complete|receive|waiver|clear"):
        return False
    said_done = bool(re.search(rf"\b(?:{done})\b", lo))
    said_undone = bool(re.search(rf"\b(?:uncheck|unmark|pending|missing|incomplete|{undone})\b", lo))
    if re.search(rf"{_NEGATION}|{_UNSETTLED}", lo) or (said_done and said_undone):
        return None
    if said_undone:
        return False
    return True if said_done or re.search(r"^\W*(?:please\s+)?(?:mark|tick|check off)\b", lo) else None


_FACT_TOOLS = {"toggle_client_compliance", "record_payment"}
_SMALL_TALK = {"please", "thanks", "thank", "you", "hi", "hey", "hello", "ok", "okay", "fyi", "also", "and", "but", "so", "just", "update", "kai"}


def _split_facts(clause: str) -> List[str]:
    """Splits "paid $500 but hasn't signed the waiver" into the separate things it says."""
    parts = re.split(
        r"\s*(?:;|\n|,(?=\s)|(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bSt)[.!](?=\s))\s*(?:(?:and|but)\s+)?|"
        r"\s+(?:but|though|although|however|while|whereas)\s+|"
        r"\s+and\s+(?=(?:(?:also|then|she|he|they|we|her|his|their|the|still)\s+)*"
        r"(?:has|have|had|hasn'?t|haven'?t|did|didn'?t|is|isn'?t|was|wasn'?t|never|not|paid|signed|needs?|owes?|waiver|medical|medically|passport)\b)",
        clause,
        flags=re.IGNORECASE,
    )
    return [p.strip(" ,.;") for p in parts if p and p.strip(" ,.;")]


def _parse_facts(
    clause: str,
    whole: Dict[str, Any],
    db: Session,
    shared_guest: Optional[Dict[str, Any]],
    shared_slug: Optional[str],
    guest_context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Reads a waiver, clearance or payment message one fact at a time, so that a "not" about one thing never decides another.
    Returns the steps, what was understood as nothing to record, and what was not understood. None when there is only one fact.
    """
    facts = _split_facts(clause)
    if len(facts) < 2:
        return None
    guest = resolve_guest_candidates(clause, db, guest_context=guest_context)
    if guest["status"] == "ambiguous":
        named = [resolve_guest_candidates(f, db) for f in facts]
        if any(n["status"] == "ambiguous" for n in named) or not any(n["status"] == "matched" for n in named):
            return None
    elif guest["status"] == "matched":
        shared_guest = {"client": guest["client"], "trip": guest["trip"], "candidates": []}

    steps: List[Dict[str, Any]] = []
    nothing_to_record: List[str] = []
    unread: List[str] = []
    for fact in facts:
        parsed = _parse_single_clause(fact, db, shared_guest, shared_slug, guest_context)
        question = (parsed or {}).get("disambiguation")
        if question and question.get("reason") == "missing_field" and not parsed.get("compliance_question") and not re.search(r"\b(?:pay|paid|payment|deposit)\b", fact.lower()):
            unread.append(fact)  # a side remark, such as "flight not booked yet"
        elif question:
            return {"disambiguation": {**question, "prompt": f"{question['prompt']} Nothing from your message is recorded yet, so send the rest again afterwards."}}
        elif parsed and parsed.get("denied_payment"):
            nothing_to_record.append(fact)
        elif parsed and parsed["tool_name"] in _FACT_TOOLS:
            steps.append(parsed)
            named_guest = _find_client_and_trip({"client_id": parsed["fields"]["client_id"]}, db)
            shared_guest = {"client": named_guest[0], "trip": named_guest[1], "candidates": []}
        elif _denies(fact.lower(), "pay|paid|payment|deposit"):
            nothing_to_record.append(fact)
        else:
            words = set(re.findall(r"[a-z']+", fact.lower())) - _SMALL_TALK
            if shared_guest:
                words -= set(re.findall(r"[a-z']+", (shared_guest["client"].full_name or "").lower()))
            if words:
                unread.append(fact)
    if any(
        re.search(_NEGATION, f.lower()) and re.search(r"\b(?:sign\w*|clear\w*|receiv\w*|it|that|by)\b", f.lower())
        and not re.search(r"\b(?:passport|flight|form|contract|roommate)\b", f.lower())
        for f in unread
    ):
        # "Waiver signed, but not by her" takes back what the first half says.
        name = steps[0]["fields"]["client_name"] if steps else None
        return _ask_for(f"I'm not sure what to record{f' for **{name}**' if name else ''}. Please send it as one fact, such as \"waiver signed\" or \"waiver not signed\". Nothing is recorded yet.")
    if not steps:
        return None if not nothing_to_record or whole.get("denied_payment") else {"steps": [], "nothing_to_record": nothing_to_record, "unread": unread}
    return {"steps": steps, "nothing_to_record": nothing_to_record, "unread": unread}


def _iso_today_as_word(text: str) -> str:
    """Dates were already spelled out for the write tools; "today's list" is a place, not a date."""
    return text.replace(office_today().isoformat(), "today")


def _ask_for(prompt: str, options: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    return {"disambiguation": {"reason": "missing_field", "prompt": prompt, "options": options or []}}


def _retreat_options(clause: str, db: Session) -> List[Dict[str, str]]:
    from backend.sidecar.services.cohort_capacity import listed_cohorts
    return [
        {"label": c.title, "subtitle": c.dates or "", "reply_text": f"{clause.rstrip(' .?')} for {c.slug}"}
        for c in listed_cohorts(db)[:6]
    ]


def name_the_guest(title: str, name: str) -> str:
    verbs = r"call|email|text|ring|phone|message|ask|write to|check (?:in )?(?:with|on)|follow up with|speak (?:to|with)|talk to"
    return re.sub(rf"^({verbs})\s+(?:her|him|them)\b", lambda m: f"{m[1]} {name}", title, flags=re.IGNORECASE)


def _parse_single_clause(
    clause: str,
    db: Session,
    shared_guest: Optional[Dict[str, Any]],
    shared_slug: Optional[str],
    guest_context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    cl = clause.strip()
    lo = cl.lower()
    raw_lo = _iso_today_as_word(lo)
    slug = resolve_cohort_slug(cl, db=db, default=shared_slug)
    is_question = cl.endswith("?") or bool(re.match(r"(?:is|are|has|have|did|does|do|what|when|which|who|how|why)\b", lo))

    def _resolve_target_guest() -> Dict[str, Any]:
        res = resolve_guest_candidates(cl, db, guest_context=guest_context)
        if res["status"] == "not_found" and shared_guest:
            return {"status": "matched", **shared_guest}
        return res

    def _ask_retreat(doing: str) -> Dict[str, Any]:
        return _ask_for(f"Which retreat should I {doing}?", _retreat_options(cl, db))

    # 1. UI Navigation, Tabs, Lenses, Modals & Guest Drawer (Tier A)
    if re.search(r"\btoday(?:'s)?\s+(?:tab|list|view)\b|\b(?:what|who)\b.*\bneeds? (?:me|attention|doing)\b|\bwhat(?:'s| is) due\b", raw_lo):
        return {
            "tool_name": "crm_ui_command",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": "Open Today",
            "fields": {"route": "/portal/crm", "crm_tab": "today", "title": "Open Today"},
        }

    for route, kws in [
        ("/portal/drafts", ["open drafts", "go to drafts", "review queue", "open review queue", "show drafts", "open messages", "go to messages"]),
        ("/portal/calendar", ["open calendar", "go to calendar", "show calendar"]),
        ("/portal/travel-logistics", ["open travel", "travel logistics", "go to travel", "open logistics"]),
        ("/portal/vendors", ["open vendors", "go to vendors", "show vendors"]),
        ("/portal/crm", ["open crm", "go to crm"]),
    ]:
        if any(k in lo for k in kws):
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Open {ROUTE_NAMES[route]}",
                "fields": {"route": route, "title": f"Open {ROUTE_NAMES[route]}"},
            }

    for modal_key, kws in [
        ("new_cohort", ["new cohort modal", "launch new cohort", "open new cohort", "open cohort modal"]),
        ("duplicates", ["open duplicates", "duplicates modal", "launch duplicates"]),
        ("audit_log", ["open audit log", "audit log modal", "launch audit"]),
        ("vax", ["open vax", "launch vax", "vax modal", "vax importer"]),
        ("new_guest", ["new guest modal", "open new guest"]),
        ("new_trip", ["new trip modal", "open new trip"]),
    ]:
        if any(k in lo for k in kws):
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Open {modal_key.replace('_', ' ').title()}",
                "fields": {"route": "/portal/crm", "open_modal": modal_key, "title": f"Open {modal_key.replace('_', ' ').title()} Modal"},
            }

    for lens_key, kws in [
        ("BALANCE_DUE", ["show balances due", "filter balance due", "balance due lens", "who owes money", "filter balances"]),
        ("MISSING_FLIGHT", ["missing flights", "filter missing flight", "missing flight lens"]),
        ("PENDING_CLEARANCE", ["pending clearance", "filter clearance", "needs medical clearance"]),
        ("ALERTS", ["show alerts", "filter alerts", "needs attention"]),
    ]:
        if any(k in lo for k in kws):
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Filter: {lens_key.replace('_', ' ').title()}",
                "fields": {"route": "/portal/crm", "crm_tab": "attendees", "lens": lens_key, "title": f"Filter: {lens_key.replace('_', ' ').title()}"},
            }

    for tab_key, kws in [
        ("billing", ["billing tab", "switch to billing", "open billing", "commissions tab"]),
        ("cohorts", ["cohorts tab", "switch to cohorts", "open cohorts", "retreats tab", "switch to retreats", "open retreats", "villas tab", "switch to villas"]),
        ("attendees", ["attendees tab", "switch to attendees", "roster tab", "guests tab", "switch to guests", "all guests table"]),
    ]:
        if any(k in lo for k in kws):
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Open {TAB_NAMES[tab_key]}",
                "fields": {"route": "/portal/crm", "crm_tab": tab_key, "title": f"Open {TAB_NAMES[tab_key]}"},
            }

    if re.search(r"\b(open|view|show)\b.*\b(drawer|profile|dossier)\b", lo) or re.match(r"^(?:pull up|look up|open guest)\s+\S+", lo):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Open {g['client'].full_name}",
                "fields": {
                    "route": "/portal/crm",
                    "crm_tab": "attendees",
                    "open_guest_id": g["client"].id,
                    "open_guest_name": g["client"].full_name,
                    "title": f"Open {g['client'].full_name}'s Drawer",
                },
            }

    # 1b. Instant Guest Balance / Readiness Lookup (Tier A)
    if (
        re.search(r"\b(how much|what(?:'s| is))\b.*\b(owe|balance|paid|remaining)\b", lo)
        or re.search(r"\b(is|check)\b.*\bready\b", lo)
        or lo.startswith("status on ")
        # "Has Elena paid?" and "is her waiver signed?" ask; they must not record a payment or sign a waiver.
        or (is_question and re.search(r"\b(paid|pay|deposit|waiver|cleared|clearance|flight|owes?|balance)\b", lo))
    ) and not re.search(r"\b(?:settle|record|log)\b", lo) and (is_question or not re.search(r"\bpa(?:y|id)\s", lo)):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            return {
                "tool_name": "query_guest_summary",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Summary — {g['client'].full_name}",
                "fields": {
                    "client_id": g["client"].id,
                    "client_name": g["client"].full_name,
                    "trip_id": g["trip"].id if g.get("trip") else None,
                },
            }

    # 2. Live FX Rates & Comms Health (Tier A)
    if any(k in lo for k in ["smtp", "email status", "email health", "comms status", "communications health", "resend status", "mail fallback"]):
        return {"tool_name": "check_communications_health", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Check email status", "fields": {}}

    if any(k in lo for k in ["milestone sweep", "run milestone", "departure sweep", "run t-60", "run t-30", "scheduled reminders"]):
        return {
            "tool_name": "run_milestone_sweep",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": "Prepare reminders before departure",
            "fields": {"sanctuary_slug": slug} if slug else {},
        }

    if any(k in lo for k in ["fx rate", "exchange rate", "live fx", "currency rate", "mxn rate", "eur rate"]):
        return {"tool_name": "query_fx_rates", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Show exchange rates", "fields": {}}

    # 3. Audit Log (Tier A)
    if any(k in lo for k in ["audit log", "audit events", "recent staff", "staff activity", "who changed"]):
        return {"tool_name": "inspect_audit_log", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Show change history", "fields": {"limit": 10}}

    # 4. Duplicate Detection & Merge
    if any(k in lo for k in ["detect duplicate", "find duplicate", "check duplicate", "duplicate guest", "duplicate client", "scan duplicate"]):
        return {"tool_name": "detect_duplicate_clients", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Detect Duplicate Guests", "fields": {}}

    if "merge" in lo and any(k in lo for k in ["duplicate", "profile", "client", "guest", "into"]):
        m_pair = re.search(r"merge\s+(.+?)\s+(?:into|with)\s+(.+)$", cl, re.IGNORECASE)
        ids = [_exact_guest_id(m_pair.group(i), db) for i in (1, 2)] if m_pair else []
        if len(ids) != 2 or not all(ids) or ids[0] == ids[1]:
            # A merge cannot be undone, so a partial or shared name opens the side-by-side comparison instead.
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": "Open Duplicates",
                "fields": {"route": "/portal/crm", "open_modal": "duplicates", "title": "Compare Duplicates Side by Side"},
            }
        from backend.sidecar.models import CRMClient
        by_id = {c.id: c for c in db.query(CRMClient).filter(CRMClient.id.in_(ids))}
        fields: Dict[str, Any] = {
            "primary_client_id": ids[1],
            "primary_name": by_id[ids[1]].full_name,
            "duplicate_client_id": ids[0],
            "duplicate_name": by_id[ids[0]].full_name,
        }
        return {"tool_name": "merge_duplicate_clients", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Merge {fields['duplicate_name']} into {fields['primary_name']}", "fields": fields}

    # 5. Cohort Readiness / Chasers / Waitlist / Roommates
    if any(k in lo for k in ["readiness", "cohort ready", "missing items"]) and "chaser" not in lo and "stage" not in lo:
        if not slug:
            return _ask_retreat("check")
        return {
            "tool_name": "check_cohort_readiness",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": f"What is missing ({slug})",
            "fields": {"sanctuary_slug": slug},
        }

    if any(k in lo for k in ["chaser", "chase missing", "t-60", "t-30", "t-14", "t-7", "t60", "t30", "t14", "t7"]):
        ms_m = re.search(r"\bt[\-\s]?(60|30|14|7)\b", lo)
        milestone = f"T-{ms_m.group(1)}" if ms_m else "T-30"
        if not slug:
            return _ask_retreat("write reminders for")
        return {
            "tool_name": "stage_cohort_chasers",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": f"Prepare {milestone} reminders ({slug})",
            "fields": {"sanctuary_slug": slug, "milestone": milestone},
        }

    if ("promote" in lo and "waitlist" in lo) or any(k in lo for k in ["promote waitlist", "promote top waitlist", "waitlist guest", "48h hold", "48-hour hold", "72h hold", "72-hour hold", "promote from waitlist"]):
        hold_m = re.search(r"\b(\d{2,3})\s*(?:h|hr|hrs|hour|hours|\-hour)\b", lo)
        hold_hours = max(12, min(168, int(hold_m.group(1)))) if hold_m else 48
        fields: Dict[str, Any] = {"sanctuary_slug": slug, "hold_hours": hold_hours}
        g = _resolve_target_guest()
        if g["status"] == "matched" and g.get("trip"):
            fields["trip_id"] = g["trip"].id
            fields["client_name"] = g["client"].full_name
            if g["trip"].sanctuary_slug:
                fields["sanctuary_slug"] = g["trip"].sanctuary_slug
        if not fields["sanctuary_slug"]:
            return _ask_retreat("promote someone on")
        return {
            "tool_name": "promote_waitlist_guest",
            "tier": ToolTier.TIER_B_CRM_WRITE,
            "low_risk": False,
            "title": f"Move from waitlist ({fields.get('client_name') or fields['sanctuary_slug']})",
            "fields": fields,
        }

    if ("pair" in lo and "roommate" in lo) or re.search(r"\bpair\s+\S+.*\b(?:and|with)\b", lo):
        m_pair = re.search(r"pair\s+(.+?)\s+(?:and|with)\s+(.+?)(?:\s+(?:with|in|for|as|50/50|split|roommate)|$)", cl, re.IGNORECASE)
        fields = {
            "sanctuary_slug": slug,
            "split_folio_evenly": ("50/50" in lo or "split" in lo or "half" in lo),
        }
        if m_pair:
            ga = resolve_guest_candidates(m_pair.group(1), db)
            gb = resolve_guest_candidates(m_pair.group(2), db)
            for res in (ga, gb):
                if res["status"] == "ambiguous":
                    return {"disambiguation": _build_disambiguation(cl, res["candidates"])}
            if ga["client"]:
                fields["guest_a"] = ga["client"].full_name
                if ga["trip"]:
                    fields["primary_trip_id"] = ga["trip"].id
            if gb["client"]:
                fields["guest_b"] = gb["client"].full_name
                if gb["trip"]:
                    fields["secondary_trip_id"] = gb["trip"].id
        return {"tool_name": "pair_roommates", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": "Pair two guests in one room", "fields": fields}

    if any(k in lo for k in ["roommate match", "solo roommate", "find roommate", "seeking roommate", "who wants a roommate"]):
        if not slug:
            return _ask_retreat("look for roommates on")
        return {
            "tool_name": "find_roommate_matches",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": f"Find Roommate Matches ({slug})",
            "fields": {"sanctuary_slug": slug},
        }

    # 6. Dynamic Cohort Create / Update
    if re.search(r"\b(create|add|new|update|edit)\b.*\bcohort\b", lo):
        cap_m = re.search(r"\b(\d{1,2})\s*(?:guests?|spots?|cap|capacity)\b", lo)
        dates = re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", cl)
        title_m = re.search(
            r"cohort\s+(?:called\s+|named\s+)?['\"]?([A-Za-z0-9\s\-&]+?)['\"]?(?:\s+(?:with|cap|capacity|at|starting|from|20\d{2}-\d{2}-\d{2})|$)",
            cl,
            re.IGNORECASE,
        )
        c_title = title_m.group(1).strip() if title_m else (slug.replace("-", " ").title() if slug else "New retreat")
        is_create = bool(re.search(r"\b(create|add|new)\b", lo))
        c_slug = re.sub(r"[^a-z0-9]+", "-", c_title.lower()).strip("-") if (is_create and title_m) else (slug or re.sub(r"[^a-z0-9]+", "-", c_title.lower()).strip("-"))
        fields = {
            "slug": c_slug,
            "title": c_title,
            **({"destination": c_title} if is_create else {}),
            **({"capacity_limit": int(cap_m.group(1))} if cap_m else {}),
            **({"dates": " to ".join(dates[:2])} if dates else {}),
        }
        if is_create and not dates:
            return _ask_for(f"What are the dates of {c_title}? Repeat the request with them, such as 2027-04-10 to 2027-04-15.")
        return {"tool_name": "upsert_cohort", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Add or change a retreat: {c_title}", "fields": fields}

    # 7. Bulk Trip Ops
    if "bulk" in lo or "everyone in" in lo or "all guests in" in lo or ("broadcast" in lo and any(k in lo for k in ["group", "cohort", "all", "bulk", "stage"])):
        if not slug:
            return _ask_retreat("do that for")
        if "broadcast" in lo or "message all" in lo or "email all" in lo:
            said = re.search(r":\s*(.+)$|\b(?:saying|that says|to say|that)\s+(.+)$", cl, re.IGNORECASE)
            message = next((g.strip(" '\"") for g in said.groups() if g), "") if said else ""
            if not message:
                return _ask_for("What should the message say? Put it after a colon, such as 'broadcast to everyone in Bali: dinner moves to 7'.")
            return {
                "tool_name": "bulk_trip_action",
                "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
                "low_risk": False,
                "title": f"Write to everyone on {slug}",
                "fields": {"action": "stage_broadcast", "sanctuary_slug": slug, "message": message},
            }
        host = _extract_host(cl)
        if host and ("assign" in lo or "host" in lo):
            return {
                "tool_name": "bulk_trip_action",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Assign {host} to everyone in {slug}",
                "fields": {"action": "assign_host", "sanctuary_slug": slug, "value": host},
            }
        for st in ("CONFIRMED", "DEPOSIT_PAID", "WAITLIST", "CANCELLED"):
            if st.lower().replace("_", " ") in lo or st.lower() in lo:
                return {
                    "tool_name": "bulk_trip_action",
                    "tier": ToolTier.TIER_B_CRM_WRITE,
                    "low_risk": False,
                    "title": f"Set everyone in {slug} to {st}",
                    "fields": {"action": "update_status", "sanctuary_slug": slug, "value": st},
                }

    # 8. Manifest Export (Rooming List / Kitchen / Driver)
    if any(k in lo for k in ["rooming list", "export rooming", "print rooming", "kitchen manifest", "dietary manifest", "chef sheet", "driver manifest", "airport manifest", "chauffeur manifest"]):
        m_type = "kitchen" if any(k in lo for k in ["kitchen", "dietary", "chef"]) else ("driver" if any(k in lo for k in ["driver", "airport", "chauffeur"]) else "rooming_list")
        return {
            "tool_name": "export_manifest",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": f"Export {m_type.replace('_', ' ').title()}",
            "fields": {"manifest_type": m_type, "sanctuary_slug": slug},
        }

    # 9. Commissions
    if "commission" in lo:
        vax_m = re.search(r"\b(\d{7,10})\b", lo)
        amt, _ = _extract_money_and_currency(cl.replace(vax_m[1], "") if vax_m else cl)  # a VAX number is not an amount
        unpaid = "unpaid" in lo or _denies(lo, "paid|received")
        status = None if unpaid else "PAID" if "paid" in lo else ("INVOICED" if "invoiced" in lo else ("EXPECTED" if "expected" in lo else None))
        sup = "Funjet Vacations" if "funjet" in lo else ("Apple Vacations" if "apple" in lo else ("Travel Impressions" if "travel impressions" in lo else "ALGV / VAX VacationAccess"))
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] != "matched" and not vax_m:
            return _ask_for("Which guest or VAX reservation number is this commission for?")
        # No status unless one was said: "commission $900 for Elena" must not turn a paid entry back to expected.
        fields = {"supplier_name": sup, "sanctuary_slug": slug, **({"status": status} if status else {})}
        if amt is not None:
            fields["expected_commission"] = amt
        if vax_m:
            fields["vax_reservation_number"] = vax_m.group(1)
        if g["status"] == "matched":
            fields["client_id"] = g["client"].id
            fields["client_name"] = g["client"].full_name
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
        return {"tool_name": "upsert_commission", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Commission{f' ({status})' if status else ''} — {fields.get('client_name') or sup}", "fields": fields}

    # 10. Advisor Tasks
    if (
        any(k in lo for k in ["overdue task", "show task", "list task", "my task", "open task", "what tasks"])
        or (
            re.search(r"\b(overdue|open|pending|show|list|my|what)\b.*\btasks?\b", lo)
            and not re.search(r"\b(add|create|new|complete|done|finish|snooze|reassign)\b", lo)
        )
    ):
        return {
            "tool_name": "query_advisor_tasks",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": "Show tasks",
            "fields": {"status": "OPEN", "assigned_to": _extract_host(cl), "overdue_only": "overdue" in lo},
        }

    if (
        any(k in lo for k in ["complete task", "mark task done", "finish task", "snooze task", "reassign task"])
        or re.search(r"\b(complete|finish|snooze|reassign)\b.*\b(task|follow[\-\s]?up|reminder)\b", lo)
        or (re.search(r"\bmark\b.*\b(task|follow[\-\s]?up|reminder)\b", lo) and any(k in lo for k in ["done", "complete", "finished"]))
    ):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        fields = {}
        if g["status"] == "matched":
            fields["client_id"] = g["client"].id
            fields["client_name"] = g["client"].full_name
        if "complete" in lo or "done" in lo or "finish" in lo:
            fields["status"] = "DONE"
        if "snooze" in lo:
            fields["status"] = "SNOOZED"
            fields["due_date"] = _extract_iso_date(cl) or (office_today() + timedelta(days=3)).isoformat()
        host = _extract_host(cl)
        if host:
            fields["assigned_to"] = host
        task, _ = _find_open_task({**fields, "query": cl}, db)
        if task:
            fields["task_id"] = task.id
        else:
            fields["query"] = cl
        return {"tool_name": "update_advisor_task", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": True, "title": f"Update Task{f': {task.title[:60]}' if task else ''}", "fields": fields}

    if re.search(r"\b(add|create|new|remind|schedule)\b.*\b(task|follow[\-\s]?up|reminder|to[\-\s]?do)\b", lo) or lo.startswith("remind me"):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        due = _extract_iso_date(cl)
        host = _extract_host(cl) or "Kareena Islam"
        prio = "HIGH" if ("urgent" in lo or "high" in lo) else "NORMAL"
        task_title = re.sub(r"^(?:add|create|new)\s+(?:a\s+)?(?:advisor\s+)?(?:task|reminder|follow[\-\s]?up)\s*(?:to\s*)?", "", cl, flags=re.IGNORECASE).strip()
        task_title = re.sub(r"\s*\b(?:(?:on|by|before|for)\s+)?\d{4}-\d{2}-\d{2}\b", "", task_title).strip(" ,.") or cl  # it is the due date
        task_title = re.sub(r"^(?:please\s+)?remind me\s+(?:to|about|that)\s+", "", task_title, flags=re.IGNORECASE)
        if g["status"] == "matched":  # "Call her" says nothing once it stands in a list
            task_title = name_the_guest(task_title, g["client"].full_name)
        task_title = task_title[0].upper() + task_title[1:]
        fields = {"title": task_title[:140], "due_date": due, "assigned_to": host, "priority": prio}
        if g["status"] == "matched":
            fields["client_id"] = g["client"].id
            fields["client_name"] = g["client"].full_name
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
        return {"tool_name": "create_advisor_task", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": True, "title": f"Task: {task_title[:48]}", "fields": fields}

    # 11. Cancellation Policy (Tier A)
    if "cancellation" in lo or "refund policy" in lo or "cancel policy" in lo:
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            return {
                "tool_name": "calculate_cancellation_policy",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Cancellation Policy — {g['client'].full_name}",
                "fields": {"client_id": g["client"].id, "client_name": g["client"].full_name, "trip_id": g["trip"].id if g["trip"] else None},
            }

    # 11b. Quick-Create Brand-New Guest (must run BEFORE Tier C comms so 'email foo@bar.com' doesn't misroute!)
    if re.search(r"\b(add|create)\s+(?:a\s+)?(?:new\s+)?(guest|client)\b", lo) and "modal" not in lo:
        email_m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", cl)
        phone_m = re.search(r"(\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", cl)
        name_m = re.search(
            r"\b(?:guest|client)\s+([A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+(?:\s+[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+){1,3})",
            cl,
        )
        if name_m:
            new_fields: Dict[str, Any] = {"full_name": name_m.group(1).strip()}
            if email_m:
                new_fields["email"] = email_m.group(0).lower()
            if phone_m:
                new_fields["phone"] = phone_m.group(0).strip()
            return {
                "tool_name": "upsert_client",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Add Guest — {new_fields['full_name']}",
                "fields": new_fields,
            }

    # 11c. Quick-Book Guest into a Cohort (create_trip)
    if (re.search(r"\bbook\s+\S+.*\b(into|for|to)\b", lo) or re.search(r"\b(add|create)\s+(?:a\s+)?(?:new\s+)?(trip|reservation)\b", lo)) and "modal" not in lo:
        if not slug:
            return _ask_retreat("book them on")
        nm = re.search(r"\b(?:[Bb]ook|[Ff]or)\s+([A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+(?:\s+[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+){1,2})", cl)
        full_name = nm.group(1).strip() if nm else ""
        g = _resolve_target_guest()
        if g["status"] == "matched" and full_name and g["candidates"] and g["candidates"][0]["score"] < _FULL_NAME_SCORE:
            g = {"status": "not_found"}  # "Elena Rossi" is not the Elena Smith on file.
        if g["status"] == "ambiguous" and not full_name:
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        amt, _ = _extract_money_and_currency(cl)
        trip_fields: Dict[str, Any] = {"sanctuary_slug": slug}
        if g["status"] == "matched":
            trip_fields["client_id"] = g["client"].id
            trip_fields["client_name"] = g["client"].full_name
        elif full_name:
            trip_fields["client_name"] = full_name
            email_m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", cl)
            if email_m:
                trip_fields["email"] = email_m.group(0).lower()
        if amt is not None:
            trip_fields["total_investment"] = amt
        for tier in [
            "Private Cliffside Plunge Villa",
            "Two-Bedroom Oceanfront Penthouse Villa",
            "Oceanfront King Suite",
            "Private Ocean Canopy Villa",
            "Garden Botanical Suite",
            "Shared Ocean Pavilion",
            "Sacred Garden Suite",
        ]:
            if tier.lower() in lo:
                trip_fields["room_tier"] = tier
                break
        if trip_fields.get("client_name"):
            cohort = _cohort_row(slug, db)
            if amt is None:
                listed = _tier_price(cohort, trip_fields.get("room_tier") or "")
                if listed is None:
                    return _ask_for(
                        f"What is the total price for {trip_fields['client_name']}'s booking? The room, if you know it, helps too.",
                        [
                            {"label": f"{t['name']} (${price:,.0f})", "reply_text": f"{cl.rstrip(' .')} {t['name']} ${price:,.0f}"}
                            for t in ((cohort.room_tiers if cohort else None) or [])
                            if isinstance(t, dict) and t.get("name") and (price := _tier_price(cohort, str(t["name"])))
                        ],
                    )
                trip_fields["total_investment"] = listed
            return {
                "tool_name": "create_trip",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Book {trip_fields['client_name']} on {slug} (${trip_fields['total_investment']:,.0f})",
                "fields": trip_fields,
            }

    # 12. Tier C External Guest Comms (Email / WhatsApp — ALWAYS STAGES)
    if re.search(r"\b(send|draft|email|whatsapp|text|message)\b", lo) and any(k in lo for k in ["email", "whatsapp", "message", "text", "reply"]) and "log " not in lo:
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] != "matched":
            # Unknown guest (not in CRM): defer to the personalized legacy email drafter
            # instead of staging a recipient-less "Retreat Guest" draft.
            return None
        channel = "whatsapp" if any(k in lo for k in ["whatsapp", "text", "sms"]) else "email"
        fields: Dict[str, Any] = {"channel": channel}
        guest_first = "there"
        if g["status"] == "matched":
            fields["client_id"] = g["client"].id
            fields["client_name"] = g["client"].full_name
            guest_first = (g["client"].full_name or "there").strip().split()[0]

        # Extract advisor's actual message/topic so staged draft is immediately personalized
        msg_m = re.search(r"\b(?:that|saying|about|regarding|re:|to tell (?:her|him|them))\s+(.+)$", cl, re.IGNORECASE)
        if not msg_m and ":" in cl:
            after_colon = cl.split(":", 1)[1].strip()
            if len(after_colon) >= 4:
                msg_m = re.match(r"(.+)", after_colon)
        if msg_m:
            advisor_msg = msg_m.group(1).strip()
            if channel == "whatsapp":
                fields["body"] = (
                    f"Hi {guest_first}! Quick update from Kareena & Armaan at KAI Wellness Retreats: "
                    f"{advisor_msg[0].upper() + advisor_msg[1:] if advisor_msg else ''}"
                )
            else:
                fields["subject"] = f"KAI Wellness Retreats — {advisor_msg[:72].strip()}"
                fields["body"] = (
                    f"Dear {guest_first},\n\n"
                    f"I am writing about {advisor_msg}.\n\n"
                    "Reply to this message if you need anything.\n\n"
                    "Warm regards,\nThe KAI team"
                )
        return {
            "tool_name": "stage_guest_communication",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": f"Write {channel} draft" + (f" — {g['client'].full_name}" if g["status"] == "matched" else ""),
            "fields": fields,
        }

    # 13. Compliance Toggle (Waiver / Medical Clearance)
    if any(k in lo for k in ["waiver", "medical clear", "medically clear", "clinical clear", "clinically clear", "health clear", "medical not clear"]):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            fields = {"client_id": g["client"].id, "client_name": g["client"].full_name}
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
            if "waiver" in lo:
                fields["waiver_signed"] = _compliance_state(lo, "signed|completed?|received|done", "unsigned")
            if any(k in lo for k in ("medical", "clinical", "health")):
                fields["medical_cleared"] = _compliance_state(lo, "cleared?|clearance (?:granted|approved|received|given|done)", "uncleared")
            states = {k: fields[k] for k in ("waiver_signed", "medical_cleared") if k in fields}
            name = g["client"].full_name
            if None in states.values() or (len(states) == 2 and False in states.values()):  # one "not", two topics: which one?
                return {"compliance_question": True, **_ask_for(
                    f"What should I record for **{name}**?",
                    [
                        option
                        for key, options in (
                            ("waiver_signed", (("Waiver signed", f"Mark {name} waiver signed"), ("Waiver not signed", f"Mark {name} waiver not signed"))),
                            ("medical_cleared", (("Medically cleared", f"Mark {name} medical cleared"), ("Not medically cleared", f"Mark {name} medical not cleared"))),
                        )
                        if key in states
                        for option in ({"label": label, "reply_text": reply} for label, reply in options)
                    ],
                )}
            labels = {
                ("waiver_signed", True): "waiver signed", ("waiver_signed", False): "waiver NOT signed",
                ("medical_cleared", True): "medically cleared", ("medical_cleared", False): "NOT medically cleared",
            }
            return {
                "tool_name": "toggle_client_compliance",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Mark {' and '.join(labels[item] for item in states.items())} — {name}",
                "fields": fields,
            }

    # 14. Log Activity (Call / WhatsApp / Note)
    if re.search(r"\blog\b.*\b(call|whatsapp|note|activity|conversation)\b", lo) or lo.startswith("note on ") or lo.startswith("add note"):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            act_type = "CALL" if "call" in lo else ("WHATSAPP" if "whatsapp" in lo else "NOTE")
            clean_summary = cl.split(":", 1)[1].strip() if ":" in cl and cl.split(":", 1)[1].strip() else cl
            return {
                "tool_name": "log_client_activity",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": True,
                "title": f"Log {act_type} — {g['client'].full_name}",
                "fields": {"client_id": g["client"].id, "client_name": g["client"].full_name, "activity_type": act_type, "summary": clean_summary},
            }

    # 15. Record Payment or Settle Balance
    if (
        any(k in lo for k in ["record payment", "record a payment", "log payment", "log a payment", "log deposit", "log a deposit", "record deposit", "paid ", "settle balance", "settle remaining", "pay balance", "paid in full"])
        or re.search(r"\breceived\s+\$?\d", lo)
        or (not is_question and re.search(r"\b(?:record|log|enter|add)\b.{0,30}\b(?:payment|deposit)\b", lo))
    ):
        g = _resolve_target_guest()
        if g["status"] == "not_found" and not is_question:
            return _ask_for("I can't find that guest in the CRM, so nothing was recorded. Which guest is this payment for?")
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        not_received = not re.match(r"\W*(?:please\s+)?(?:record|log|enter|add|settle)\b", re.sub(_REMINDER, " ", lo)) and re.search(
            r"\b(?:will|would|should|must|needs? to|has to|have to|if|until|unless|promised to|to be)\b[^.;,]{0,20}\b(?:pay|paid|received)\b", lo
        )
        if g["status"] == "matched" and (
            _denies(lo, _PAYMENT_WORDS) or not_received or re.search(r"\breceived\b.*\bback\b|\brefund(?:ed)?\b", lo)
        ):
            # "Hasn't paid $500" reports a debt. Recording it as money received would hide what the guest owes.
            return {
                "tool_name": "query_guest_summary",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "denied_payment": True,
                "title": f"Summary — {g['client'].full_name}",
                "fields": {
                    "client_id": g["client"].id,
                    "client_name": g["client"].full_name,
                    "trip_id": g["trip"].id if g["trip"] else None,
                },
            }
        if g["status"] == "matched":
            settle = any(k in lo for k in ["settle", "remaining balance", "paid in full", "full balance"])
            amt, cur = _extract_money_and_currency(cl)
            if amt is not None and re.search(_NEGATION, lo):
                settle = False  # "$500, not the full balance"
            method = None
            for m_kw, m_label in [
                ("zelle", "Zelle"),
                ("wire", "Wire"),
                ("ach", "ACH"),
                ("stripe", "Stripe"),
                ("vax", "VAX"),
                ("venmo", "Venmo"),
                ("check", "Check"),
                ("cash", "Cash"),
                ("credit card", "Credit Card"),
                ("card", "Card"),
            ]:
                if re.search(rf"\b{re.escape(m_kw)}\b", lo):
                    method = m_label
                    break
            if not settle and amt is None:
                trip = g.get("trip")
                paid = compute_trip_paid(trip) if trip else 0.0
                balance = round(float(trip.total_investment or 0.0) - paid, 2) if trip else 0.0
                options = []
                if balance > 0:
                    options.append({"label": f"Settle remaining balance (${balance:,.2f})", "reply_text": f"Settle remaining balance for {g['client'].full_name}"})
                if trip and paid <= 0 < float(trip.deposit_amount or 0.0) < balance:
                    options.append({"label": f"Record the ${trip.deposit_amount:,.2f} deposit", "reply_text": f"Record payment of ${trip.deposit_amount:,.2f} for {g['client'].full_name}"})
                return _ask_for(f"What payment amount should I record for **{g['client'].full_name}**?", options)
            pay_fields: Dict[str, Any] = {
                "client_id": g["client"].id,
                "client_name": g["client"].full_name,
                "trip_id": g["trip"].id if g["trip"] else None,
                "amount": amt,
                "currency": cur,
                "settle_balance": settle,
            }
            if method:
                pay_fields["payment_method"] = method
            return {
                "tool_name": "record_payment",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"{'Settle balance' if settle else f'Record {amt:,.2f} {cur}'} — {g['client'].full_name}",
                "fields": pay_fields,
            }

    # 16. Client Profile Attributes (Dietary / Allergy / Passport / Alumni / Referral / Roommate Opt-In)
    if any(k in lo for k in ["dietary", "allerg", "passport valid", "passport invalid", "passport expired", "roommate opt", "seeking roommate", "wants a roommate", "referred by", "referral", "alumni"]):
        target_clause = re.sub(r"\breferred\s+by\s+.*$", "", cl, flags=re.IGNORECASE).strip() or cl
        g = resolve_guest_candidates(target_clause, db, guest_context=guest_context)
        if g["status"] == "not_found" and shared_guest:
            g = {"status": "matched", **shared_guest}
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            fields = {"client_id": g["client"].id, "client_name": g["client"].full_name}
            if "dietary" in lo or "allerg" in lo:
                diet_m = re.search(r"(?:dietary(?:\s+requirements?|\s+notes?|\s+profile)?|allerg(?:y|ies))\s*(?:to|is|:|=)\s*(.+)$", cl, re.IGNORECASE)
                if diet_m:
                    fields["dietary_requirements"] = diet_m.group(1).strip(" .")
                else:
                    add_m = re.search(r"(?:add|note|set)\s+(.+?)\s+(?:for|on|to)\b", cl, re.IGNORECASE)
                    if add_m:
                        fields["dietary_requirements"] = add_m.group(1).strip(" .")
                        if lo.startswith("add ") or " add " in lo:
                            fields["append_dietary"] = True
            if "passport" in lo:
                fields["passport_valid_6mo"] = not any(neg in lo for neg in ["invalid", "expired", "not valid"])
            if "roommate" in lo:
                fields["seeking_roommate"] = "not " not in lo and "opt out" not in lo
            ref_m = re.search(r"referred\s+by\s+([A-Za-z\s\-]+?)(?:$|,|\.)", cl, re.IGNORECASE)
            if ref_m:
                fields["referred_by"] = ref_m.group(1).strip()
            if "alumni" in lo and slug:
                fields["alumni_cohorts"] = [slug]
            if len(fields) == 2:
                return None  # it names the topic, but nothing to save
            return {"tool_name": "upsert_client", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Update Profile — {g['client'].full_name}", "fields": fields}

    # 17. Update Trip (Assign Host / Flight / Room Tier / Cohort Transfer / Status / Medical Freeze)
    flt_m = re.search(r"\b([A-Z]{2}|B6)\s*[\-]?\s*(\d{2,4})\b", cl)
    host = _extract_host(cl)
    is_transfer = bool(slug and re.search(r"\b(move|transfer|switch)\b.*\bto\b", lo))
    if (host and any(k in lo for k in ["assign", "host"])) or flt_m or is_transfer or any(
        k in lo for k in ["flight", "upgrade room", "move to ", "move her to ", "move him to ", "move them to ", "penthouse", "change room", "set room", "room tier", "set status", "mark confirmed", "medical freeze", "medical hold"]
    ):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            fields = {"client_id": g["client"].id, "client_name": g["client"].full_name}
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
            if is_transfer and slug:
                fields["sanctuary_slug"] = slug
            if host and any(k in lo for k in ["assign", "host"]):
                fields["assigned_host"] = host
            if flt_m:
                fields["flight_airline"] = flt_m.group(1).upper()
                fields["flight_number"] = f"{flt_m.group(1).upper()} {flt_m.group(2)}"
                lands = re.search(r"\b(?:land(?:s|ing)?|arriv(?:es|ing))\s+(?:at\s+)?(\d{1,2}(?::\d{2})?\s*[ap]\.?m\b|\d{1,2}:\d{2})", lo)
                if lands:
                    fields["arrival_time"] = lands[1]
            for tier in [
                "Private Cliffside Plunge Villa",
                "Two-Bedroom Oceanfront Penthouse Villa",
                "Oceanfront King Suite",
                "Private Ocean Canopy Villa",
                "Shared Ocean Pavilion",
                "Sacred Garden Suite",
            ]:
                if tier.lower() in lo:
                    fields["room_tier"] = tier
                    break
            if "penthouse" in lo and "room_tier" not in fields:
                fields["room_tier"] = "Two-Bedroom Oceanfront Penthouse Villa"
            elif "king suite" in lo and "room_tier" not in fields:
                fields["room_tier"] = "Oceanfront King Suite"
            elif "shared" in lo and "room_tier" not in fields:
                fields["room_tier"] = "Shared Ocean Pavilion"
            if "medical freeze" in lo or "medical hold" in lo:
                fields["status"] = "MEDICAL_FREEZE"
            else:
                for st in ("CONFIRMED", "DEPOSIT_PAID", "WAITLIST", "CANCELLED"):
                    if st.lower().replace("_", " ") in lo or st.lower() in lo:
                        fields["status"] = st
                        break
            if len(fields) > 3 or (len(fields) > 2 and "trip_id" not in fields):
                return {"tool_name": "update_trip", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Update Trip — {g['client'].full_name}", "fields": fields}
            if is_question:
                return None
            cohort = _cohort_row(g["trip"].sanctuary_slug or "", db) if g["trip"] else None
            rooms = [str(t["name"]) for t in (cohort.room_tiers if cohort else None) or [] if isinstance(t, dict) and t.get("name")]
            named = next((room for room in rooms if room.lower() in lo), None)
            if named:
                return {"tool_name": "update_trip", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Update Trip — {g['client'].full_name}", "fields": {**fields, "room_tier": named}}
            return _ask_for(
                f"What should I change on **{g['client'].full_name}**'s trip? Name the room, retreat, flight, host or status.",
                [{"label": room, "reply_text": f"Change room for {g['client'].full_name} to {room}"} for room in rooms[:5]],
            )

    return None


# =============================================================================
# 6. UNIFIED EXECUTION & PLANNING ENTRY POINTS
# =============================================================================

_FIELD_LABELS = {
    "full_name": "Name", "email": "Email", "phone": "Phone", "dietary_requirements": "Food and allergies",
    "health_notes": "Health notes", "notes": "Private note", "seeking_roommate": "Wants a roommate",
    "roommate_preferences": "Roommate wishes", "referred_by": "Referred by", "passport_expiry": "Passport expires",
    "companion_name": "Travels with", "tags": "Tags", "alumni_cohorts": "Past retreats",
    "waiver_signed": "Waiver", "medical_cleared": "Medical clearance",
    "room_tier": "Room", "status": "Booking status", "dates": "Dates", "sanctuary_slug": "Retreat",
    "assigned_host": "Looked after by", "flight_airline": "Airline", "flight_number": "Flight", "arrival_time": "Arrives",
    "amount": "Amount", "payment_method": "Paid by", "total_investment": "Price", "amount_paid": "Paid so far",
    "title": "Task", "due_date": "Due", "assigned_to": "For", "activity_type": "Kind", "summary": "Note",
}
_ANSWERS = {("waiver_signed", True): "Signed", ("waiver_signed", False): "Not signed",
            ("medical_cleared", True): "Cleared", ("medical_cleared", False): "Needs review", (None, True): "Yes", (None, False): "No"}
_KINDS = {"CALL": "Call", "WHATSAPP": "WhatsApp", "EMAIL": "Email", "MEETING": "Meeting", "CLINICAL": "Health note", "NOTE": "Note"}


def describe_step(tool_name: str, fields: Dict[str, Any], db: Session) -> List[Dict[str, str]]:
    """What a step would save, line by line, with the value on file when it replaces one. Staff read this before approving."""
    client, trip = _find_client_and_trip(fields, db) if fields.get("client_id") or fields.get("trip_id") else (None, None)
    flight = trip.smart_flight if trip and isinstance(trip.smart_flight, dict) else {}
    on_file = {
        **({k: getattr(client, k) for k in ("full_name", "email", "phone", "dietary_requirements", "referred_by", "passport_expiry", "companion_name")} if client and tool_name == "upsert_client" else {}),
        **({"room_tier": trip.room_tier, "dates": trip.dates, "flight_airline": flight.get("airline"),
            "flight_number": flight.get("flight_number"), "arrival_time": flight.get("arrival_time")} if trip and tool_name == "update_trip" else {}),
    }
    lines = []
    for name, label in _FIELD_LABELS.items():
        value = fields.get(name)
        if value in (None, "", []) or (name == "full_name" and client and value == client.full_name):
            continue
        if isinstance(value, bool):
            text = _ANSWERS.get((name, value)) or _ANSWERS[(None, value)]
        elif name in ("amount", "total_investment", "amount_paid"):
            text = f"{float(value):,.2f} {fields.get('currency') or 'USD'}"
        elif name == "activity_type":
            text = _KINDS.get(str(value).upper(), str(value))
        elif name in ("due_date", "passport_expiry") and parse_date(value):
            day = parse_date(value)
            text = f"{day:%A}, {day:%B} {day.day}, {day.year}" if name == "due_date" else f"{day:%B} {day.day}, {day.year}"
        elif isinstance(value, list):
            text = ", ".join(map(str, value))
        elif name in ("status", "sanctuary_slug"):
            text = re.sub(r"[_-]", " ", str(value)).capitalize() if name == "status" else str(value).replace("-", " ").title()
        else:
            text = str(value)
        line = {"label": label, "value": text}
        before = str(on_file.get(name) or "").strip()
        if before and before != text and not (name == "email" and is_placeholder_email(before)):
            kept = name == "dietary_requirements" and (fields.get("append_dietary") or allergy_level(before))
            line["added_to" if kept else "replaces"] = before
        lines.append(line)
    return lines


def execute_universal_action(
    tool_name: str,
    fields: Dict[str, Any],
    db: Session,
    admin: Optional[Any] = None,
) -> Dict[str, Any]:
    tool = UNIVERSAL_TOOLKIT.get(tool_name)
    if not tool or not tool.handler:
        return {"success": False, "error": f"Unknown universal tool: {tool_name}"}

    # Looking something up needs no name against it; a change does.
    principal = admin if tool.tier == ToolTier.TIER_A_READ_NAV and admin is None else _ensure_admin(admin)
    if tool.tier == ToolTier.TIER_C_EXTERNAL_DRAFT:
        fields = dict(fields)
        fields["send_immediately"] = False

    try:
        result = tool.handler(dict(fields), db, principal)
        if not result.get("success"):
            result.setdefault("summary", result.get("error"))
        result.setdefault("tool_name", tool_name)
        result.setdefault("safety_tier", tool.tier.value)
        return result
    except HTTPException as exc:  # A CRM rule refused it; the reason is written for the advisor.
        db.rollback()
        return {**_failure(str(exc.detail)), "tool_name": tool_name}
    except Exception as exc:
        db.rollback()
        logger.error(f"Universal tool error ({tool_name}): {exc}", exc_info=True)
        return {**_failure(str(exc)), "tool_name": tool_name}


def execute_action_chain(
    steps: List[Dict[str, Any]],
    db: Session,
    admin: Optional[Any] = None,
) -> Dict[str, Any]:
    """Runs steps in order and stops at the first that fails. When all of it can be taken back, `undo_id` says how."""
    from backend.sidecar.services.undo import keep, recording

    changes_records = any(
        (tool := UNIVERSAL_TOOLKIT.get(str(s.get("tool_name") or s.get("action_type") or ""))) and tool.tier == ToolTier.TIER_B_CRM_WRITE
        and tool.name != "undo_change" for s in steps
    )
    if not changes_records:
        return _run_chain(steps, db, admin)
    principal = _ensure_admin(admin)
    with recording(db) as recorder:
        result = _run_chain(steps, db, principal)
        db.flush()
    title = "; ".join(str(r.get("title")) for r in result["step_results"] if r.get("success"))
    result["undo_id"] = keep(db, recorder, title, principal) if title else None
    return result


def _run_chain(steps: List[Dict[str, Any]], db: Session, admin: Optional[Any]) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    all_ok = True
    summaries: List[str] = []
    combined_changes: Dict[str, Any] = {}
    target_url: Optional[str] = None

    for idx, step in enumerate(steps):
        t_name = str(step.get("tool_name") or step.get("action_type") or "")
        s_fields = dict(step.get("fields") or step.get("payload") or {})
        res = execute_universal_action(t_name, s_fields, db=db, admin=admin)
        results.append(res)
        if res.get("summary"):
            summaries.append(f"{idx + 1}. {res['summary']}" if len(steps) > 1 else res["summary"])
        if not res.get("success"):
            # Later steps were approved on the understanding that this one worked.
            all_ok = False
            waiting = len(steps) - idx - 1
            if waiting:
                summaries.append(f"Stopped there. {waiting} later step{'s were' if waiting > 1 else ' was'} not run.")
            break
        if res.get("changes") and isinstance(res["changes"], dict):
            combined_changes[f"step_{idx + 1}_{t_name}"] = res["changes"]
        if res.get("target_url"):
            target_url = res["target_url"]

    errors = [r["error"] for r in results if not r.get("success") and r.get("error")]
    return {
        "success": all_ok,
        **({"error": " ".join(errors)} if errors else {}),
        "entity_type": results[-1].get("entity_type") if results else "crm",
        "record_id": results[-1].get("record_id") if results else None,
        "title": f"{len(results)} changes made" if len(results) > 1 else (results[0].get("title") if results else "Done"),
        "summary": "\n".join(summaries) if summaries else "Actions completed.",
        "step_results": results,
        "changes": results[0].get("changes") if len(results) == 1 else combined_changes,
        "target_url": target_url,
    }


def ask_which(disambiguation: Dict[str, Any], normalized: str) -> Dict[str, Any]:
    """A question back to the operator, with the answers to choose from."""
    prompt = disambiguation["prompt"]
    return {
        "handled": True,
        "normalized_message": normalized,
        "safety_tier": ToolTier.TIER_A_READ_NAV.value,
        "disambiguation": disambiguation,
        "response_text": prompt,
        "form_fill_proposal": {
            "form_type": "disambiguation",
            "action_type": "disambiguation",
            "form_title": "Clarify Before Running",
            "action_title": "Clarify Before Running",
            "fields": disambiguation,
            "summary": prompt,
            "requires_approval": False,
            "executed": False,
            "safety_tier": ToolTier.TIER_A_READ_NAV.value,
            "disambiguation": disambiguation,
        },
    }


def present_steps(
    planned_steps: List[Dict[str, Any]],
    normalized: str,
    db: Session,
    admin: Optional[Any] = None,
    auto_run_low_risk: bool = False,
    skipped: str = "",
) -> Dict[str, Any]:
    """Runs steps that change nothing in the CRM. Everything else comes back described, for the operator to approve."""
    tiers = {s["tier"] for s in planned_steps}
    all_tier_a = tiers == {ToolTier.TIER_A_READ_NAV}
    all_tier_c = tiers == {ToolTier.TIER_C_EXTERNAL_DRAFT}
    all_low_risk_write = all(
        s["tier"] in (ToolTier.TIER_A_READ_NAV, ToolTier.TIER_B_CRM_WRITE) and s.get("low_risk")
        for s in planned_steps
    )

    if all_tier_a:
        exec_res = execute_action_chain(planned_steps, db=db, admin=admin)
        first_step = planned_steps[0]
        first_res = (exec_res.get("step_results") or [{}])[0]
        ui_cmd = first_res.get("ui_command")
        proposal = None
        if ui_cmd or first_step["tool_name"] == "crm_ui_command":
            proposal = {
                "form_type": "crm_ui_command",
                "action_type": "crm_ui_command",
                "form_title": exec_res["title"],
                "action_title": exec_res["title"],
                "target_tab": (ui_cmd or first_step["fields"]).get("crm_tab", "attendees"),
                "target_url": (ui_cmd or first_step["fields"]).get("route") or "/portal/crm",
                "fields": ui_cmd or first_step["fields"],
                "summary": exec_res["summary"],
                "requires_approval": False,
                "approval_required": False,
                "executed": True,
                "safety_tier": ToolTier.TIER_A_READ_NAV.value,
            }
        return {
            "handled": True,
            "normalized_message": normalized,
            "safety_tier": ToolTier.TIER_A_READ_NAV.value,
            "executed": True,
            "steps": planned_steps,
            "result": exec_res,
            "response_text": exec_res["summary"] + skipped,
            "form_fill_proposal": proposal,
        }

    if all_tier_c:
        exec_res = execute_action_chain(planned_steps, db=db, admin=admin)
        return {
            "handled": True,
            "normalized_message": normalized,
            "safety_tier": ToolTier.TIER_C_EXTERNAL_DRAFT.value,
            "executed": exec_res["success"],
            "steps": planned_steps,
            "result": exec_res,
            "response_text": exec_res["summary"] + skipped,
            "form_fill_proposal": None if not exec_res["success"] else {
                "form_type": "staged_draft_review",
                "action_type": planned_steps[0]["tool_name"],
                "form_title": exec_res["title"],
                "action_title": exec_res["title"],
                "target_url": "/portal/drafts",
                "target_tab": "drafts",
                "fields": planned_steps[0]["fields"],
                "changes": exec_res.get("changes"),
                "summary": exec_res["summary"],
                "requires_approval": False,
                "approval_required": False,
                "executed": True,
                "safety_tier": ToolTier.TIER_C_EXTERNAL_DRAFT.value,
            },
        }

    serialized_steps = [
        {
            "tool_name": s["tool_name"],
            "title": s["title"],
            "tier": s["tier"].value,
            "low_risk": bool(s.get("low_risk")),
            "fields": s["fields"],
            "details": describe_step(s["tool_name"], s["fields"], db),
        }
        for s in planned_steps
    ]

    if auto_run_low_risk and all_low_risk_write:
        exec_res = execute_action_chain(planned_steps, db=db, admin=admin)
        return {
            "handled": True,
            "normalized_message": normalized,
            "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
            "executed": exec_res["success"],
            "steps": serialized_steps,
            "result": exec_res,
            "response_text": exec_res["summary"] + skipped,
            "form_fill_proposal": None if not exec_res["success"] else {
                "form_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
                "action_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
                "form_title": exec_res["title"],
                "action_title": exec_res["title"],
                "target_url": exec_res.get("target_url") or "/portal/crm",
                "fields": serialized_steps[0]["fields"],
                "changes": exec_res.get("changes"),
                "summary": exec_res["summary"],
                "requires_approval": False,
                "approval_required": False,
                "executed": True,
                "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
                "steps": serialized_steps,
            },
        }

    step_lines = [f"{i + 1}. **{s['title']}**" for i, s in enumerate(serialized_steps)]
    title = (
        f"Run {len(serialized_steps)} Actions"
        if len(serialized_steps) > 1
        else serialized_steps[0]["title"]
    )
    summary_text = (
        ("Ready to save:\n" if len(serialized_steps) == 1 else f"Ready to save these {len(serialized_steps)} things:\n")
        + "\n".join(step_lines)
        + "\n\nNothing is saved until you press **Approve**."
    )
    return {
        "handled": True,
        "normalized_message": normalized,
        "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
        "executed": False,
        "steps": serialized_steps,
        "response_text": summary_text + skipped,
        "form_fill_proposal": {
            "form_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
            "action_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
            "form_title": title,
            "action_title": title,
            "target_url": "/portal/drafts" if ToolTier.TIER_C_EXTERNAL_DRAFT in tiers else "/portal/crm",
            "target_tab": "attendees",
            "fields": serialized_steps[0]["fields"],
            "summary": summary_text + skipped,
            "requires_approval": True,
            "approval_required": True,
            "executed": False,
            "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
            "steps": serialized_steps,
        },
    }


def plan_universal_actions(
    message: str,
    db: Optional[Session],
    guest_context: Optional[Dict[str, Any]] = None,
    sanctuary_slug: Optional[str] = None,
    auto_run_low_risk: bool = False,
    admin: Optional[Any] = None,
    today: Optional[date] = None,
) -> Optional[Dict[str, Any]]:
    if db is None or not message or not message.strip():
        return None

    normalized = normalize_voice_transcript(message, today=today)
    normalized = re.sub(rf"^\W*(?:please\s+)?{_REMINDER}\s*", "", normalized, flags=re.IGNORECASE) or normalized
    clauses = _split_compound_clauses(normalized)
    if not clauses:
        return None

    shared_slug = resolve_cohort_slug(normalized, db=db, default=sanctuary_slug)
    shared_guest: Optional[Dict[str, Any]] = None
    planned_steps: List[Dict[str, Any]] = []
    not_understood: List[str] = []
    nothing_to_record: List[str] = []

    for clause in clauses:
        parsed = _parse_single_clause(clause, db, shared_guest, shared_slug, guest_context)
        about_facts = parsed and (parsed.get("tool_name") in _FACT_TOOLS or parsed.get("denied_payment") or parsed.get("compliance_question"))
        facts = _parse_facts(clause, parsed, db, shared_guest, shared_slug, guest_context) if about_facts else None
        if facts and "steps" in facts:
            nothing_to_record += facts["nothing_to_record"]
            not_understood += facts["unread"]
            parsed_clauses = [(clause, step) for step in facts["steps"]]
        else:
            parsed_clauses = [(clause, facts or parsed)]
        for clause, parsed in parsed_clauses:
            if not parsed:
                not_understood.append(clause)
                continue
            if "disambiguation" in parsed:
                return ask_which(parsed["disambiguation"], normalized)

            f = parsed["fields"]
            if not shared_guest and f.get("client_id"):
                cl_obj, tr_obj = _find_client_and_trip({"client_id": f["client_id"]}, db)
                if cl_obj:
                    shared_guest = {"client": cl_obj, "trip": tr_obj, "candidates": []}
            if f.get("sanctuary_slug"):
                shared_slug = f["sanctuary_slug"]
            planned_steps.append(parsed)

    if not planned_steps:
        return None

    # A part of the request that no tool handles is named, so it is not taken as done.
    skipped = "".join(f"\n\nNo payment to record for: \"{c}\"" for c in nothing_to_record)
    skipped += "".join(f"\n\nNot done, because I did not understand it: \"{c}\"" for c in not_understood)
    return present_steps(planned_steps, normalized, db, admin, auto_run_low_risk, skipped)
