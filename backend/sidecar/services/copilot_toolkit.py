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
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.services.auth_service import AdminPrincipal, record_audit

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
    if isinstance(admin, AdminPrincipal):
        return admin
    return AdminPrincipal(
        id=str(getattr(admin, "id", None) or "op_copilot"),
        email=str(getattr(admin, "email", None) or "kareena@grandtravelcruise.com"),
        full_name=str(getattr(admin, "full_name", None) or "Kareena Islam, BSN, RN"),
        role=str(getattr(admin, "role", None) or "ADMIN"),
        session_id=str(getattr(admin, "session_id", None) or "copilot_session"),
    )


def _audit_copilot(
    db: Session,
    admin: AdminPrincipal,
    action: str,
    entity_type: str,
    entity_id: Any,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        record_audit(
            db,
            admin,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details or {},
            commit=False,
        )
    except Exception as exc:
        logger.warning(f"Copilot audit skipped ({action}): {exc}")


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
    ref = today or datetime.now(timezone.utc).date()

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

    text = re.sub(rf"\b(next|this|on|by|before)?\s*({wd_alt})\b", _wd_repl, text, flags=re.IGNORECASE)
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


def resolve_cohort_slug(text: str, db: Optional[Session] = None, default: Optional[str] = None) -> Optional[str]:
    t = (text or "").lower().strip()
    if not t:
        return default

    if db is not None:
        from backend.models import SanctuaryCohort
        for c in db.query(SanctuaryCohort).all():
            slug = (c.slug or "").lower()
            title = (c.title or "").lower()
            resort = (getattr(c, "resort_name", "") or "").lower()
            airport = (getattr(c, "gateway_airport", "") or "").lower()
            if slug and slug in t:
                return c.slug
            if title and len(title) >= 4 and title in t:
                return c.slug
            if resort and len(resort) >= 4 and resort in t:
                return c.slug
            if airport and len(airport) == 3 and re.search(rf"\b{re.escape(airport)}\b", t):
                return c.slug
            for tok in re.split(r"[\-_\s]+", slug):
                if len(tok) >= 4 and not tok.isdigit() and re.search(rf"\b{re.escape(tok)}\b", t):
                    return c.slug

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
            tr = (trips_by_client.get(cl.id) or [None])[0]
            return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 1.0)]}

    # 3. Phone digits match (>=7 digits, or explicit 4-digit suffix fallback)
    if len(q_digits) >= 7:
        phone_hits = [c for c in clients if len(_digits_only(c.phone)) >= 7 and q_digits[-7:] in _digits_only(c.phone)]
        if len(phone_hits) == 1:
            cl = phone_hits[0]
            tr = (trips_by_client.get(cl.id) or [None])[0]
            return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.98)]}
        if len(phone_hits) > 1:
            return {
                "status": "ambiguous",
                "client": None,
                "trip": None,
                "candidates": [_client_candidate_dict(c, (trips_by_client.get(c.id) or [None])[0], 0.95) for c in phone_hits],
            }
    else:
        four_digit_tokens = [
            d for d in re.findall(r"(?<![A-Za-z$])\b(\d{4})\b", q_raw)
            if not (2020 <= int(d) <= 2035)
        ]
        if len(four_digit_tokens) == 1:
            d4 = four_digit_tokens[0]
            phone_hits = [c for c in clients if len(_digits_only(c.phone)) >= 4 and _digits_only(c.phone).endswith(d4)]
            if len(phone_hits) == 1:
                cl = phone_hits[0]
                tr = (trips_by_client.get(cl.id) or [None])[0]
                return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.94)]}
            if len(phone_hits) > 1:
                return {
                    "status": "ambiguous",
                    "client": None,
                    "trip": None,
                    "candidates": [_client_candidate_dict(c, (trips_by_client.get(c.id) or [None])[0], 0.92) for c in phone_hits],
                }

    # 4. Name & partial email scoring (Unicode/diacritic & curly-quote normalized)
    q_norm = _fold_accents(_clean_messy_text(q_lower)).lower()
    q_norm = re.sub(r"'s\b", "", q_norm)
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z\-]{1,}", q_norm) if w not in _NAME_STOPWORDS]

    scored: List[Tuple[float, CRMClient]] = []
    for cl in clients:
        full_lower = _fold_accents((cl.full_name or "").lower().strip())
        if not full_lower:
            continue
        parts = [p for p in re.split(r"[\s\-]+", full_lower) if len(p) >= 2]
        first = parts[0] if parts else ""
        last = parts[-1] if len(parts) > 1 else ""
        email_local = _fold_accents(((cl.email or "").split("@")[0]).lower())

        best = 0.0
        if full_lower in q_norm:
            best = 1.0
        elif email_local and len(email_local) >= 4 and re.search(rf"\b{re.escape(email_local)}\b", q_norm):
            best = 0.96
        elif first and last and re.search(rf"\b{re.escape(first)}\b", q_norm) and re.search(rf"\b{re.escape(last)}\b", q_norm):
            best = 0.97
        elif first and len(first) >= 3 and re.search(rf"\b{re.escape(first)}\b", q_norm):
            best = 0.88
        elif last and len(last) >= 4 and re.search(rf"\b{re.escape(last)}\b", q_norm):
            best = 0.86
        else:
            for w in words:
                if len(w) < 3:
                    continue
                if first and len(first) >= 3:
                    r = difflib.SequenceMatcher(None, w, first).ratio()
                    if r >= 0.78:
                        best = max(best, round(r * 0.88, 3))
                if last and len(last) >= 4:
                    r = difflib.SequenceMatcher(None, w, last).ratio()
                    if r >= 0.82:
                        best = max(best, round(r * 0.86, 3))

        if best >= 0.68:
            scored.append((best, cl))

    if not scored and guest_context:
        ctx_id = str(guest_context.get("client_id") or guest_context.get("id") or "").strip()
        if ctx_id:
            for cl in clients:
                if cl.id == ctx_id or cl.crm_contact_id == ctx_id:
                    tr = (trips_by_client.get(cl.id) or [None])[0]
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
                    tr = (trips_by_client.get(cl.id) or [None])[0]
                    return {"status": "matched", "client": cl, "trip": tr, "candidates": [_client_candidate_dict(cl, tr, 0.92)]}

    if not scored:
        return {"status": "not_found", "client": None, "trip": None, "candidates": []}

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score, top_client = scored[0]

    close_matches = [pair for pair in scored if top_score - pair[0] <= 0.04 and pair[0] >= 0.72]
    if len(close_matches) > 1 and top_score < 0.97:
        return {
            "status": "ambiguous",
            "client": None,
            "trip": None,
            "candidates": [
                _client_candidate_dict(cl, (trips_by_client.get(cl.id) or [None])[0], sc)
                for sc, cl in close_matches[:5]
            ],
        }

    tr = (trips_by_client.get(top_client.id) or [None])[0]
    return {"status": "matched", "client": top_client, "trip": tr, "candidates": [_client_candidate_dict(top_client, tr, top_score)]}


def _find_client_and_trip(fields: Dict[str, Any], db: Session) -> Tuple[Optional[Any], Optional[Any]]:
    from backend.sidecar.models import CRMClient, CRMTrip

    client = None
    trip = None

    if fields.get("trip_id"):
        trip = db.query(CRMTrip).filter(CRMTrip.id == str(fields["trip_id"])).first()
        if trip:
            client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

    if not client and fields.get("client_id"):
        client = db.query(CRMClient).filter(CRMClient.id == str(fields["client_id"])).first()

    if not client and (fields.get("client_name") or fields.get("guest_name") or fields.get("full_name")):
        res = resolve_guest_candidates(
            str(fields.get("client_name") or fields.get("guest_name") or fields.get("full_name")),
            db,
        )
        if res["status"] == "matched":
            client = res["client"]
            trip = trip or res["trip"]

    if client and not trip:
        q = db.query(CRMTrip).filter(CRMTrip.client_id == client.id)
        if fields.get("sanctuary_slug"):
            s_trip = q.filter(CRMTrip.sanctuary_slug == str(fields["sanctuary_slug"])).first()
            trip = s_trip or q.order_by(CRMTrip.updated_at.desc()).first()
        else:
            trip = q.order_by(CRMTrip.updated_at.desc()).first()

    return client, trip


# =============================================================================
# 3. UNIVERSAL TOOL HANDLERS (Aligned 1:1 with CRM models & crm_enhancements.py)
# =============================================================================

def _handle_upsert_client(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMClient

    def _strip_html(val: Any) -> str:
        s = re.sub(r"<script[^>]*>.*?</script>", "", str(val or ""), flags=re.IGNORECASE | re.DOTALL)
        s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
        return re.sub(r"\s{2,}", " ", s).strip()

    client, _ = _find_client_and_trip(fields, db)
    created = False
    if not client:
        full_name = _strip_html(fields.get("full_name") or fields.get("client_name") or fields.get("guest_name") or "")
        if not full_name:
            return {"success": False, "error": "Guest full_name is required to create a client."}
        raw_email = str(fields.get("email") or "").strip().lower()
        email = raw_email or f"{re.sub(r'[^a-z0-9]+', '.', full_name.lower()).strip('.')}.{uuid.uuid4().hex[:4]}@kai-guest.com"
        raw_tags = fields.get("tags")
        init_tags = list(raw_tags) if isinstance(raw_tags, list) else ([str(raw_tags)] if raw_tags else ["KAI_GUEST"])
        raw_alumni = fields.get("alumni_cohorts")
        init_alumni = list(raw_alumni) if isinstance(raw_alumni, list) else ([str(raw_alumni)] if raw_alumni else [])
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{uuid.uuid4().hex[:8]}",
            full_name=full_name,
            email=email,
            phone=str(fields.get("phone") or "").strip(),
            tags=init_tags,
            dietary_requirements=_strip_html(fields.get("dietary_requirements") or ""),
            health_notes=_strip_html(fields.get("health_notes") or ""),
            seeking_roommate=bool(fields.get("seeking_roommate", False)),
            roommate_preferences=_strip_html(fields.get("roommate_preferences") or ""),
            referred_by=_strip_html(fields["referred_by"]) if fields.get("referred_by") else None,
            alumni_cohorts=init_alumni,
        )
        db.add(client)
        created = True
    else:
        for attr in (
            "full_name", "phone",
            "health_notes", "notes", "roommate_preferences", "referred_by",
        ):
            if fields.get(attr) is not None and fields.get(attr) != "":
                cleaned = _strip_html(fields[attr])
                if cleaned:
                    setattr(client, attr, cleaned)
        if fields.get("email") is not None and str(fields.get("email")).strip() != "":
            client.email = str(fields["email"]).strip().lower()
        if fields.get("dietary_requirements") is not None and fields.get("dietary_requirements") != "":
            incoming_diet = _strip_html(fields["dietary_requirements"])
            existing_diet = (client.dietary_requirements or "").strip()
            if fields.get("append_dietary") and existing_diet and existing_diet.lower() != "standard":
                if incoming_diet and incoming_diet.lower() not in existing_diet.lower():
                    client.dietary_requirements = f"{existing_diet}; {incoming_diet}"
            elif incoming_diet:
                client.dietary_requirements = incoming_diet
        if fields.get("seeking_roommate") is not None:
            client.seeking_roommate = bool(fields["seeking_roommate"])
        if fields.get("passport_valid_6mo") is not None:
            client.passport_valid_6mo = bool(fields["passport_valid_6mo"])
        if fields.get("alumni_cohorts") is not None:
            existing = list(client.alumni_cohorts) if isinstance(client.alumni_cohorts, list) else []
            incoming = fields["alumni_cohorts"] if isinstance(fields["alumni_cohorts"], list) else [fields["alumni_cohorts"]]
            client.alumni_cohorts = list(dict.fromkeys(existing + [str(x) for x in incoming if x]))
        if fields.get("tags") is not None:
            existing_tags = list(client.tags) if isinstance(client.tags, list) else []
            incoming_tags = fields["tags"] if isinstance(fields["tags"], list) else [fields["tags"]]
            client.tags = list(dict.fromkeys(existing_tags + [str(x) for x in incoming_tags if x]))

    db.flush()
    _audit_copilot(
        db, admin,
        action="COPILOT_CREATE_CLIENT" if created else "COPILOT_UPDATE_CLIENT",
        entity_type="crm_clients",
        entity_id=client.id,
        details={"full_name": client.full_name, "seeking_roommate": client.seeking_roommate, "referred_by": client.referred_by},
    )
    db.commit()
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": client.id,
        "title": f"{'Created' if created else 'Updated'} Guest: {client.full_name}",
        "summary": f"{'Created' if created else 'Updated'} CRM profile for **{client.full_name}** ({client.email}).",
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
    client, trip = _find_client_and_trip(fields, db)
    if not client:
        return {"success": False, "error": "Could not locate guest for compliance update."}

    changes: Dict[str, Any] = {"client_name": client.full_name}
    if fields.get("waiver_signed") is not None:
        signed = bool(fields["waiver_signed"])
        client.waiver_status = "SIGNED" if signed else "PENDING"
        client.waiver_signed_at = datetime.now(timezone.utc) if signed else None
        changes["waiver_status"] = client.waiver_status
    if fields.get("medical_cleared") is not None:
        cleared = bool(fields["medical_cleared"])
        client.medical_clearance_status = "CLEARED" if cleared else "PENDING_REVIEW"
        changes["medical_clearance_status"] = client.medical_clearance_status

    if trip:
        tl = list(trip.activity_timeline) if isinstance(trip.activity_timeline, list) else []
        tl.append({
            "event": "COMPLIANCE_UPDATED",
            "title": "Compliance Updated via Copilot",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operator": admin.full_name,
            "notes": ", ".join(f"{k}={v}" for k, v in changes.items() if k != "client_name"),
        })
        trip.activity_timeline = tl

    db.flush()
    _audit_copilot(db, admin, "COPILOT_UPDATE_COMPLIANCE", "crm_clients", client.id, changes)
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
        "title": f"Compliance Updated — {client.full_name}",
        "summary": f"{client.full_name}: {', '.join(parts) or 'Compliance updated'}.",
        "changes": changes,
    }


def _handle_log_activity(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    client, _ = _find_client_and_trip(fields, db)
    if not client:
        return {"success": False, "error": "Could not locate guest for activity log."}

    act_type = str(fields.get("activity_type") or "NOTE").upper()
    if act_type not in ("CALL", "WHATSAPP", "EMAIL", "NOTE", "MEETING"):
        act_type = "NOTE"
    summary_text = str(fields.get("summary") or fields.get("note") or "Advisor note logged via Copilot.").strip()

    entry = {
        "id": f"act_{uuid.uuid4().hex[:8]}",
        "category": act_type,
        "summary": summary_text,
        "operator_name": admin.full_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    log_list = list(client.activity_log) if isinstance(client.activity_log, list) else []
    log_list.insert(0, entry)
    client.activity_log = log_list

    db.flush()
    _audit_copilot(db, admin, "COPILOT_LOG_ACTIVITY", "crm_clients", client.id, entry)
    db.commit()
    return {
        "success": True,
        "entity_type": "crm_clients",
        "record_id": entry["id"],
        "title": f"Logged {act_type} — {client.full_name}",
        "summary": f"Logged **{act_type}** for **{client.full_name}**: {summary_text}",
        "changes": {"client_name": client.full_name, "activity_type": act_type, "summary": summary_text},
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


def _handle_merge_duplicates(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import merge_duplicate_clients, MergeClientsRequest

    primary_id = fields.get("primary_client_id")
    duplicate_id = fields.get("duplicate_client_id")
    if not primary_id and fields.get("primary_name"):
        r = resolve_guest_candidates(str(fields["primary_name"]), db)
        if r["client"]:
            primary_id = r["client"].id
    if not duplicate_id and fields.get("duplicate_name"):
        r = resolve_guest_candidates(str(fields["duplicate_name"]), db)
        if r["client"]:
            duplicate_id = r["client"].id

    if not primary_id or not duplicate_id:
        return {"success": False, "error": "Both primary_client_id and duplicate_client_id are required to merge."}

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


def _handle_create_trip(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMClient, CRMTrip

    client, _ = _find_client_and_trip(fields, db)
    if not client:
        full_name = str(fields.get("client_name") or fields.get("guest_name") or "").strip()
        if not full_name:
            return {"success": False, "error": "Guest name is required to create a reservation."}
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{uuid.uuid4().hex[:8]}",
            full_name=full_name,
            email=str(fields.get("email") or f"{re.sub(r'[^a-z0-9]+', '.', full_name.lower()).strip('.')}.{uuid.uuid4().hex[:4]}@kai-guest.com"),
            phone=str(fields.get("phone") or ""),
        )
        db.add(client)
        db.flush()

    import math
    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
    raw_inv = fields.get("total_investment")
    if raw_inv is None or raw_inv == "":
        total_inv = 4850.0
    else:
        try:
            total_inv = float(str(raw_inv).replace("$", "").replace(",", "").strip())
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid total_investment: '{raw_inv}'."}
        if not math.isfinite(total_inv) or total_inv <= 0 or total_inv > 1_000_000:
            return {"success": False, "error": "total_investment must be a finite number greater than zero."}

    raw_paid = fields.get("amount_paid")
    if raw_paid is None or raw_paid == "":
        amount_paid = 0.0
    else:
        try:
            amount_paid = float(str(raw_paid).replace("$", "").replace(",", "").strip())
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid amount_paid: '{raw_paid}'."}
        if not math.isfinite(amount_paid) or amount_paid < 0 or amount_paid > 1_000_000:
            return {"success": False, "error": "amount_paid must be a finite non-negative number."}

    raw_dep = fields.get("deposit_amount")
    if raw_dep is None or raw_dep == "":
        deposit_amt = round(total_inv * 0.30, 2)
    else:
        try:
            deposit_amt = float(str(raw_dep).replace("$", "").replace(",", "").strip())
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid deposit_amount: '{raw_dep}'."}
        if not math.isfinite(deposit_amt) or deposit_amt < 0 or deposit_amt > 1_000_000:
            return {"success": False, "error": "deposit_amount must be a finite non-negative number."}

    trip_status = str(fields.get("status") or ("DEPOSIT_PAID" if amount_paid > 0 else "INQUIRY")).strip().upper()
    if trip_status not in _ALLOWED_TRIP_STATUSES:
        return {"success": False, "error": f"Invalid trip status '{trip_status}'. Allowed: {sorted(_ALLOWED_TRIP_STATUSES)}"}

    balance = max(0.0, round(total_inv - amount_paid, 2))
    history = []
    if amount_paid > 0:
        history.append({
            "date": datetime.now(timezone.utc).date().isoformat(),
            "amount": amount_paid,
            "currency": "USD",
            "method": "Initial Deposit",
            "note": "Created via KAI Copilot",
        })

    trip = CRMTrip(
        id=str(uuid.uuid4()),
        crm_trip_id=f"kai_trp_{uuid.uuid4().hex[:8]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug=slug,
        title=str(fields.get("title") or f"KAI {slug.replace('-', ' ').title()}"),
        dates=str(fields.get("dates") or "Dates Flexible / TBA"),
        room_tier=str(fields.get("room_tier") or "Oceanfront King Suite"),
        status=trip_status,
        total_investment=total_inv,
        deposit_amount=deposit_amt,
        deposit_status="PAID" if amount_paid >= deposit_amt * 0.95 and amount_paid > 0 else "PENDING_CLIENT_AUTHORIZATION",
        final_balance=balance,
        final_balance_status="PAID" if balance <= 0.01 else "SCHEDULED",
        payment_history=history,
        created_by=str(fields.get("assigned_host") or admin.full_name),
    )
    db.add(trip)
    db.flush()
    _audit_copilot(
        db, admin, "COPILOT_CREATE_TRIP", "crm_trips", trip.id,
        {"client_name": client.full_name, "sanctuary_slug": slug, "room_tier": trip.room_tier, "status": trip.status},
    )
    db.commit()
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Created Trip — {client.full_name}",
        "summary": f"Created **{trip.status}** reservation for **{client.full_name}** in `{slug}` ({trip.room_tier}, ${trip.total_investment:,.2f} total).",
        "changes": {
            "trip_id": trip.id,
            "client_name": client.full_name,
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
    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return {"success": False, "error": "Could not locate guest trip to update."}

    changes: Dict[str, Any] = {"client_name": client.full_name, "trip_id": trip.id}
    if fields.get("status"):
        st = str(fields["status"]).strip().upper()
        if st not in _ALLOWED_TRIP_STATUSES:
            return {"success": False, "error": f"Invalid trip status '{st}'. Allowed: {sorted(_ALLOWED_TRIP_STATUSES)}"}
        trip.status = st
        changes["status"] = trip.status
    if fields.get("room_tier"):
        trip.room_tier = str(fields["room_tier"])
        changes["room_tier"] = trip.room_tier
    if fields.get("dates"):
        trip.dates = str(fields["dates"])
        changes["dates"] = trip.dates
    if fields.get("assigned_host"):
        host = str(fields["assigned_host"]).strip()
        if host.lower() == "armaan":
            host = "Armaan Islam"
        elif host.lower() == "kareena":
            host = "Kareena Islam"
        trip.created_by = host
        changes["assigned_host"] = host
    if fields.get("sanctuary_slug"):
        slug = resolve_cohort_slug(str(fields["sanctuary_slug"]), db=db, default=str(fields["sanctuary_slug"]))
        if slug:
            trip.sanctuary_slug = slug
            changes["sanctuary_slug"] = slug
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

    tl = list(trip.activity_timeline) if isinstance(trip.activity_timeline, list) else []
    tl.append({
        "event": "COPILOT_TRIP_UPDATE",
        "title": "Trip Updated via KAI Copilot",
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

    action = str(fields.get("action") or "assign_host").strip().lower()
    trip_ids = list(fields.get("trip_ids") or [])
    if not trip_ids:
        slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db)
        all_trips = db.query(CRMTrip).all()
        if slug:
            candidates = [t for t in all_trips if _slug_matches(t.sanctuary_slug, slug)]
        else:
            candidates = list(all_trips)
        if action == "stage_broadcast":
            _excluded_broadcast_statuses = {
                "CANCELLED",
                "MEDICAL_FREEZE",
                "CANCELLED_WITH_REFUND",
                "CANCELLED_FORFEITED",
            }
            candidates = [
                t for t in candidates
                if str(t.status or "").strip().upper() not in _excluded_broadcast_statuses
            ]
        trip_ids = [t.id for t in candidates]

    if not trip_ids:
        return {"success": False, "error": "No matching trips found for bulk action."}

    val = fields.get("value") or fields.get("assigned_host") or fields.get("status")
    if action == "assign_host" and val:
        if str(val).lower() == "armaan":
            val = "Armaan Islam"
        elif str(val).lower() == "kareena":
            val = "Kareena Islam"

    res = execute_bulk_trip_action(
        BulkTripActionRequest(
            trip_ids=trip_ids,
            action=action,
            value=str(val) if val is not None else None,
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
            "title": f"Staged Group Broadcast ({n_drafts} drafts)",
            "summary": f"Staged **{n_drafts}** broadcast draft(s) in Review Queue (/portal/drafts). Zero messages were sent automatically.",
            "target_url": "/portal/drafts",
            "changes": res,
        }
    return {
        "success": True,
        "entity_type": "crm_trips",
        "title": f"Bulk {action.replace('_', ' ').title()} ({res.get('affected_count', 0)} trips)",
        "summary": f"Updated **{res.get('affected_count', 0)}** trip(s) via bulk `{action}`.",
        "changes": res,
    }


def _handle_export_manifest(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMClient, CRMTrip
    from backend.sidecar.routers.crm_enhancements import _slug_matches

    manifest_type = str(fields.get("manifest_type") or "rooming_list").lower()
    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db)
    _excluded_manifest_statuses = {
        "CANCELLED",
        "MEDICAL_FREEZE",
        "CANCELLED_WITH_REFUND",
        "CANCELLED_FORFEITED",
    }
    trips = [
        t for t in db.query(CRMTrip).all()
        if str(t.status or "").strip().upper() not in _excluded_manifest_statuses
    ]
    if slug:
        trips = [t for t in trips if _slug_matches(t.sanctuary_slug, slug)]
    clients_by_id = {c.id: c for c in db.query(CRMClient).all()}

    rows = []
    for t in trips:
        c = clients_by_id.get(t.client_id)
        if manifest_type == "kitchen":
            diet = (c.dietary_requirements if c else None) or "No dietary restrictions noted"
            rows.append(f"• **{t.client_name}** ({t.room_tier}): {diet}")
        elif manifest_type == "driver":
            sf = t.smart_flight if isinstance(t.smart_flight, dict) else {}
            flt = f"{sf.get('airline', '')} {sf.get('flight_number', '')}".strip() or "Flight TBD"
            rows.append(f"• **{t.client_name}** — {flt} (Arr: {sf.get('arrival_time') or 'TBD'})")
        else:
            rm = f" · Roommate: {c.companion_name}" if (c and c.companion_name) else ""
            rows.append(f"• **{t.client_name}** — {t.room_tier} [{t.status}]{rm}")

    label_map = {
        "kitchen": "Private Chef & Dietary Manifest",
        "driver": "Airport Chauffeur Transfer Manifest",
        "rooming_list": "Resort Rooming List",
    }
    title = f"{label_map.get(manifest_type, 'Resort Manifest')} ({slug or 'All Cohorts'})"
    body = "\n".join(rows) if rows else "No guests currently booked for this cohort."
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
        return {"success": False, "error": "A cohort slug or title is required."}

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
            "title": f"Updated Cohort — {c['title']}",
            "summary": f"Updated cohort **{c['title']}** (`{slug}`, cap {c['capacity_limit']}).",
            "changes": c,
        }

    res = create_crm_cohort(
        CohortCreateRequest(
            slug=slug,
            title=title or slug.replace("-", " ").title(),
            destination=str(fields.get("destination") or title or slug.replace("-", " ").title()),
            country=str(fields.get("country") or "Mexico"),
            resort_name=fields.get("resort_name"),
            gateway_airport=str(fields.get("gateway_airport") or "PVR"),
            dates=str(fields.get("dates") or "Dates TBA"),
            capacity_limit=int(fields.get("capacity_limit") or 12),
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
        "title": f"Created Cohort — {c['title']}",
        "summary": f"Created cohort **{c['title']}** (`{c['slug']}`, cap {c['capacity_limit']}).",
        "changes": c,
    }


def _handle_check_cohort_readiness(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_cohort_readiness

    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
    res = get_cohort_readiness(slug, db=db)
    total = res.get("guest_count", 0)
    avg = res.get("avg_readiness_pct", 100)
    incomplete = res.get("incomplete_count", 0)
    guest_lines = [
        f"• **{g['client_name']}** ({g['readiness_score']}%): missing {', '.join(g['missing_items'])}"
        for g in (res.get("guests") or [])
        if g.get("missing_items")
    ][:6]
    detail = ("\n" + "\n".join(guest_lines)) if guest_lines else " All guests are 100% ready."
    return {
        "success": True,
        "entity_type": "sanctuary_cohorts",
        "record_id": slug,
        "title": f"Cohort Readiness — {slug}",
        "summary": f"**{slug}** readiness is **{avg}%** across {total} guest(s) ({incomplete} with missing items).{detail}",
        "data": res,
        "changes": {"sanctuary_slug": slug, "avg_readiness_pct": avg, "incomplete_count": incomplete},
    }


def _handle_stage_cohort_chasers(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import stage_cohort_chaser_batch, ChaserBatchRequest

    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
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
        "title": f"Staged {milestone} Chasers ({staged} drafts)",
        "summary": f"Staged **{staged}** `{milestone}` missing-items chaser draft(s) for `{slug}` in Review Queue (/portal/drafts). Zero messages were sent automatically.",
        "target_url": "/portal/drafts",
        "changes": {"sanctuary_slug": slug, "milestone": milestone, "staged_count": staged},
    }


def _handle_promote_waitlist(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import promote_waitlist_guest, WaitlistPromoteRequest

    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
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
        "title": f"Promoted Waitlist Guest — {res.get('guest_name')}",
        "summary": f"Promoted **{res.get('guest_name')}** from waitlist in `{slug}` with a {hold_hours}h hold and staged offer draft in /portal/drafts.",
        "target_url": "/portal/drafts",
        "changes": res,
    }


def _handle_find_roommate_matches(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_cohort_roommate_matches

    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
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
        return {"success": False, "error": "Both guests must have active trips to pair as roommates."}

    slug = resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db, default="puerto-vallarta-2027") or "puerto-vallarta-2027"
    split = bool(fields.get("split_folio_evenly", fields.get("split_folio_50_50", True)))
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
        "summary": f"Paired **{names}** as shared roommates in `{slug}`" + (" with 50/50 folio split" if split else "") + " and staged intro draft in /portal/drafts.",
        "target_url": "/portal/drafts",
        "changes": res,
    }


def _handle_record_payment(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import get_live_fx_rates, _compute_trip_paid
    from backend.sidecar.services.crm_ledger import refresh_client_totals

    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return {"success": False, "error": "Could not locate guest trip to record payment."}

    settle = bool(fields.get("settle_balance", False))
    currency = str(fields.get("currency") or "USD").upper()
    raw_amount = fields.get("amount")
    already_paid = _compute_trip_paid(trip)
    total = float(trip.total_investment or 0.0)

    if settle:
        amount_usd = max(0.0, round(total - already_paid, 2))
        if amount_usd <= 0:
            return {"success": False, "error": f"{client.full_name} has no remaining balance to settle."}
    else:
        if raw_amount is None:
            return {"success": False, "error": "Payment amount is required."}
        import math
        try:
            amt_float = float(str(raw_amount).replace("$", "").replace(",", "").strip())
        except (TypeError, ValueError):
            return {"success": False, "error": f"Invalid payment amount: '{raw_amount}'."}
        if not math.isfinite(amt_float) or amt_float <= 0:
            return {"success": False, "error": "Payment amount must be greater than zero."}
        if currency != "USD":
            fx = get_live_fx_rates()
            rate_to_usd = float((fx.get("rates") or {}).get(currency, 1.0))
            amount_usd = round(amt_float * rate_to_usd, 2)
        else:
            amount_usd = round(amt_float, 2)

    history = list(trip.payment_history) if isinstance(trip.payment_history, list) else []
    history.append({
        "date": datetime.now(timezone.utc).date().isoformat(),
        "amount": amount_usd,
        "currency": currency,
        "original_amount": amt_float if not settle else amount_usd,
        "method": str(fields.get("payment_method") or "Wire / Card"),
        "note": str(fields.get("note") or ("Settled remaining balance" if settle else "Logged via KAI Copilot")),
    })
    trip.payment_history = history

    new_paid = round(already_paid + amount_usd, 2)
    new_balance = max(0.0, round(total - new_paid, 2))
    trip.final_balance = new_balance
    current_status = str(trip.status or "").strip().upper()
    _protected_statuses = {"MEDICAL_FREEZE", "CANCELLED", "CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED"}
    if new_balance <= 0.01:
        if current_status not in _protected_statuses:
            trip.status = "CONFIRMED"
        trip.deposit_status = "PAID"
        trip.final_balance_status = "PAID_IN_FULL"
    elif new_paid > 0:
        trip.deposit_status = "PAID"
        if current_status in ("INQUIRY", "PROPOSED_ITINERARY"):
            trip.status = "DEPOSIT_PAID"

    refresh_client_totals(db, client)

    db.flush()
    _audit_copilot(
        db, admin, "COPILOT_RECORD_PAYMENT", "crm_trips", trip.id,
        {"client_name": client.full_name, "amount_usd": amount_usd, "currency": currency, "remaining_balance": new_balance},
    )
    db.commit()
    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Recorded Payment — {client.full_name}",
        "summary": f"Recorded **${amount_usd:,.2f} USD** for **{client.full_name}**" + (f" ({raw_amount} {currency})" if currency != "USD" else "") + f". Total paid: **${new_paid:,.2f}** · Balance due: **${new_balance:,.2f}**.",
        "changes": {
            "client_name": client.full_name,
            "payment_recorded": f"${amount_usd:,.2f}",
            "total_paid": new_paid,
            "remaining_balance": new_balance,
            "status": trip.status,
        },
    }


def _handle_cancellation_policy(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import _compute_trip_paid

    client, trip = _find_client_and_trip(fields, db)
    if not client or not trip:
        return {"success": False, "error": "Could not locate guest trip to calculate cancellation policy."}

    paid = _compute_trip_paid(trip)
    total = float(trip.total_investment or 0.0)
    days_out = 60
    m_date = re.search(r"(20\d{2}-\d{2}-\d{2})", str(trip.dates or ""))
    if m_date:
        try:
            days_out = (date.fromisoformat(m_date.group(1)) - datetime.now(timezone.utc).date()).days
        except ValueError:
            pass

    deposit_nonrefundable = round(total * 0.30, 2)
    if days_out >= 60:
        refundable = max(0.0, round(paid - deposit_nonrefundable, 2))
        tier_label = "60+ days prior (30% deposit non-refundable; excess refunded)"
    elif days_out >= 30:
        refundable = round(max(0.0, (paid - deposit_nonrefundable) * 0.50), 2)
        tier_label = "30–59 days prior (30% deposit retained + 50% of excess refunded)"
    else:
        refundable = 0.0
        tier_label = "Under 30 days prior (non-refundable; credit transfer subject to Founder review)"
    retained = round(max(0.0, paid - refundable), 2)

    return {
        "success": True,
        "entity_type": "crm_trips",
        "record_id": trip.id,
        "title": f"Cancellation Calculation — {client.full_name}",
        "summary": (
            f"**{client.full_name}** ({days_out} days before arrival): {tier_label}. "
            f"Paid: **${paid:,.2f}** · Refundable: **${refundable:,.2f}** · Retained: **${retained:,.2f}**."
        ),
        "changes": {
            "client_name": client.full_name,
            "days_before_arrival": days_out,
            "amount_paid": paid,
            "refundable_usd": refundable,
            "retained_usd": retained,
        },
    }


def _handle_upsert_commission(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMCommissionEntry
    from backend.sidecar.routers.crm_enhancements import (
        create_crm_commission, update_crm_commission, CommissionCreateRequest, CommissionUpdateRequest,
    )

    existing = None
    if fields.get("commission_id"):
        existing = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.id == str(fields["commission_id"])).first()
    elif fields.get("vax_reservation_number"):
        existing = db.query(CRMCommissionEntry).filter(
            CRMCommissionEntry.vax_reservation_number == str(fields["vax_reservation_number"])
        ).first()
    elif fields.get("client_name") or fields.get("supplier_name"):
        client, trip = _find_client_and_trip(fields, db)
        if trip:
            existing = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.trip_id == trip.id).first()
        if not existing and client:
            existing = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.client_name.ilike(f"%{client.full_name}%")).first()

    if existing and fields.get("status"):
        res = update_crm_commission(
            existing.id,
            CommissionUpdateRequest(
                status=str(fields["status"]).upper(),
                notes=fields.get("notes"),
            ),
            db=db,
            admin=admin,
        )
        e = res["entry"]
        return {
            "success": True,
            "entity_type": "crm_commission_entries",
            "record_id": e["id"],
            "title": f"Commission {e['status']} — {e['supplier_name']}",
            "summary": f"Updated commission for **{e['client_name']}** ({e['supplier_name']}, ${e['expected_commission']:,.2f}) to **{e['status']}**.",
            "changes": e,
        }

    client, trip = _find_client_and_trip(fields, db)
    import math
    try:
        gross = float(fields.get("gross_booking_amount") if fields.get("gross_booking_amount") is not None else ((trip.total_investment if trip else 0.0) or 0.0))
        rate = float(fields.get("commission_rate_pct") if fields.get("commission_rate_pct") is not None else 12.0)
    except (TypeError, ValueError):
        return {"success": False, "error": "Invalid numeric gross_booking_amount or commission_rate_pct."}
    if not math.isfinite(gross) or gross < 0:
        return {"success": False, "error": "gross_booking_amount must be zero or positive."}
    if not math.isfinite(rate) or rate < 0 or rate > 100:
        return {"success": False, "error": "commission_rate_pct must be between 0 and 100."}
    raw_expected = fields.get("expected_commission")
    if raw_expected is None:
        raw_expected = fields.get("expected_amount_usd")
    if raw_expected is not None:
        try:
            expected = float(raw_expected)
        except (TypeError, ValueError):
            return {"success": False, "error": "Invalid numeric expected_commission."}
    else:
        expected = round(gross * rate / 100.0, 2)
    if not math.isfinite(expected) or expected < 0 or expected > 1_000_000:
        return {"success": False, "error": "expected_commission must be between 0 and 1,000,000."}
    res = create_crm_commission(
        CommissionCreateRequest(
            trip_id=trip.id if trip else None,
            sanctuary_slug=resolve_cohort_slug(str(fields.get("sanctuary_slug") or ""), db=db) or (trip.sanctuary_slug if trip else "puerto-vallarta-2027"),
            client_name=client.full_name if client else str(fields.get("client_name") or "Retreat Guest"),
            vax_reservation_number=fields.get("vax_reservation_number"),
            supplier_name=str(fields.get("supplier_name") or "ALGV / VAX VacationAccess"),
            gross_booking_amount=gross,
            commission_rate_pct=rate,
            expected_commission=expected,
            status=str(fields.get("status") or "EXPECTED").upper(),
            notes=fields.get("notes"),
        ),
        db=db,
        admin=admin,
    )
    e = res["entry"]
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
        "title": "Live FX Rates (USD Base)",
        "summary": f"**FX Rates** ({res.get('source', 'live')}): {pairs}.",
        "data": res,
        "changes": rates,
    }


def _handle_create_task(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import create_crm_task, AdvisorTaskCreateRequest

    client, trip = _find_client_and_trip(fields, db)
    title = str(fields.get("title") or "").strip() or (f"Follow up with {client.full_name}" if client else "Advisor follow-up task")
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
        "title": f"Task Created — {t['title']}",
        "summary": f"Added task **{t['title']}** assigned to **{t['assigned_to']}**{due_note}.",
        "changes": t,
    }


def _handle_update_task(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.models import CRMAdvisorTask
    from backend.sidecar.routers.crm_enhancements import update_crm_task, AdvisorTaskUpdateRequest

    task = None
    explicit_client_ref = bool(fields.get("client_id") or fields.get("client_name"))
    explicit_title_ref = bool(fields.get("title"))
    if fields.get("task_id"):
        task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == str(fields["task_id"])).first()
    if not task and not fields.get("task_id"):
        client, _ = _find_client_and_trip(fields, db)
        q = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.status != "DONE")
        if client:
            client_q = q.filter(CRMAdvisorTask.client_id == client.id)
            if explicit_title_ref:
                kw = str(fields["title"]).lower()
                task = next((t for t in client_q.all() if kw in (t.title or "").lower()), None)
            if not task:
                task = client_q.order_by(CRMAdvisorTask.created_at.desc()).first()
            if not task:
                return {"success": False, "error": f"No open advisor task found for {client.full_name}."}
        elif explicit_client_ref:
            return {"success": False, "error": f"No matching client found for '{fields.get('client_name') or fields.get('client_id')}'."}
        elif explicit_title_ref:
            kw = str(fields["title"]).lower()
            task = next((t for t in q.all() if kw in (t.title or "").lower()), None)
            if not task:
                return {"success": False, "error": f"No open advisor task matching '{fields['title']}'."}
        else:
            task = q.order_by(CRMAdvisorTask.created_at.desc()).first()

    if not task:
        return {"success": False, "error": "No matching open advisor task found."}

    host = fields.get("assigned_to")
    if host and str(host).lower() == "armaan":
        host = "Armaan Islam"
    elif host and str(host).lower() == "kareena":
        host = "Kareena Islam"

    res = update_crm_task(
        task.id,
        AdvisorTaskUpdateRequest(
            status=str(fields["status"]).upper() if fields.get("status") else None,
            due_date=fields.get("due_date"),
            assigned_to=host,
            priority=str(fields["priority"]).upper() if fields.get("priority") else None,
        ),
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
    overdue_only = bool(fields.get("overdue_only", False))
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
        "title": f"Staff Audit Log ({len(items)} events)",
        "summary": summary,
        "data": items,
        "changes": {"events_count": len(items)},
    }


def _handle_stage_communication(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.models import ActionDraft

    client, _ = _find_client_and_trip(fields, db)
    guest_name = client.full_name if client else str(fields.get("client_name") or fields.get("guest_name") or "Retreat Guest")
    channel = str(fields.get("channel") or "email").lower()
    draft_type = "whatsapp_reply" if ("whatsapp" in channel or "sms" in channel) else "email_reply"
    subject_raw = str(fields.get("subject") or f"KAI Wellness Retreat — Personal Follow-Up for {guest_name}")
    # Strip CRLF/newlines (prevents email header injection) and script/HTML tags
    subject_clean = re.sub(r"<script[^>]*>.*?</script>", " ", subject_raw, flags=re.IGNORECASE | re.DOTALL)
    subject_clean = re.sub(r"<[^>]+>", " ", subject_clean)
    subject = re.sub(r"[\r\n]+", " ", subject_clean).strip()
    subject = re.sub(r"\s{2,}", " ", subject) or f"KAI Wellness Retreat — Personal Follow-Up for {guest_name}"

    first_name = (guest_name.strip().split()[0]) if guest_name.strip() else "Guest"
    body_raw = str(fields.get("body") or (
        f"Warmly {first_name},\n\n"
        f"Checking in from Kareena & Armaan at KAI Wellness Retreats regarding your upcoming stay. "
        f"Please let us know if you need any assistance with flights, wellness check-in, or suite preferences.\n\n"
        f"With warmth,\nKAI Concierge Desk"
    ))
    body_clean = re.sub(r"<script[^>]*>.*?</script>", "", body_raw, flags=re.IGNORECASE | re.DOTALL)
    body_clean = re.sub(r"<[^>]+>", "", body_clean)
    body = body_clean.replace("\r\n", "\n").replace("\r", "\n").strip()
    content = f"Subject: {subject}\n\n{body}" if draft_type == "email_reply" else body

    draft = ActionDraft(
        type=draft_type,
        guest_name=guest_name,
        recipient_email=client.email if client else None,
        recipient_phone=client.phone if client else None,
        content=content,
        status="pending_review",
    )
    db.add(draft)
    db.flush()
    _audit_copilot(db, admin, "COPILOT_STAGE_DRAFT", "action_drafts", draft.id, {"guest_name": guest_name, "channel": channel})
    db.commit()
    return {
        "success": True,
        "entity_type": "action_drafts",
        "record_id": str(draft.id),
        "title": f"Staged {channel.title()} Draft — {guest_name}",
        "summary": f"Staged {channel} draft for **{guest_name}** in Review Queue (/portal/drafts). External guest messages never send without human approval.",
        "target_url": "/portal/drafts",
        "changes": {"draft_id": draft.id, "guest_name": guest_name, "channel": channel, "status": "pending_review"},
    }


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
        dry_run=bool(fields.get("dry_run", False)),
        target_slug=fields.get("sanctuary_slug") or None,
    )
    staged = res.get("staged_count", 0)
    skipped = res.get("skipped_duplicates", 0)
    cohorts = res.get("matched_cohorts") or []
    cohort_names = ", ".join(f"{c['slug']} ({c['milestone']})" for c in cohorts) or "none in T-60/30/14/7 window today"
    return {
        "success": True,
        "entity_type": "action_drafts",
        "title": "Pre-Departure Milestone Sweep",
        "summary": (
            f"Milestone sweep complete ({res['date']}): matched cohorts **{cohort_names}** — "
            f"staged **{staged}** chaser draft(s) in `/portal/drafts` ({skipped} duplicate(s) skipped). "
            "No external emails were sent autonomously."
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
        "title": "Communications & SMTP Fallback Status",
        "summary": (
            f"**Email Mode:** {status['email_mode']} · "
            f"**Resend:** {'Ready' if status['resend_configured'] else 'Not set'} · "
            f"**SMTP Fallback:** {'Ready' if status['smtp_fallback_configured'] else 'Not set'} · "
            f"**WhatsApp Live:** {'Yes' if status['whatsapp_live'] else 'Simulated'} · "
            f"**Daily Cron Secret:** {'Configured' if status['cron_secret_configured'] else 'Dev default'}"
        ),
        "target_url": "/portal/drafts",
        "changes": status,
    }


def _handle_query_guest_summary(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    from backend.sidecar.routers.crm_enhancements import _compute_trip_paid, compute_trip_readiness

    client, trip = _find_client_and_trip(fields, db)
    if not client:
        return {"success": False, "error": "Could not locate guest profile."}

    if trip:
        paid = _compute_trip_paid(trip)
        total = float(trip.total_investment or 0.0)
        balance = max(0.0, round(total - paid, 2))
        readiness = compute_trip_readiness(trip, client)
        sf = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
        flt = sf.get("flight_number") or "Not yet on file"
        missing = ", ".join(readiness.get("missing_items") or []) or "All gates complete"
        summary = (
            f"**{client.full_name}** (`{trip.sanctuary_slug}` · {trip.room_tier} · {trip.status}):\n"
            f"• **Investment:** ${total:,.2f} | **Paid:** ${paid:,.2f} | **Balance Due:** ${balance:,.2f}\n"
            f"• **Readiness:** {readiness['readiness_score']}% | **Waiver:** {client.waiver_status} | **Medical:** {client.medical_clearance_status}\n"
            f"• **Flight:** {flt} | **Missing:** {missing}"
        )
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
        "summary": f"**{client.full_name}** ({client.email}) — No active retreat trip on file yet. Waiver: {client.waiver_status}, Medical: {client.medical_clearance_status}.",
        "changes": {"client_name": client.full_name},
    }


def _handle_ui_command(fields: Dict[str, Any], db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    cmd = dict(fields)
    if cmd.get("open_guest_name") and not cmd.get("open_guest_id"):
        r = resolve_guest_candidates(str(cmd["open_guest_name"]), db)
        if r["client"]:
            cmd["open_guest_id"] = r["client"].id
            cmd["open_guest_name"] = r["client"].full_name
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
            ToolDefinition("merge_duplicate_clients", "Merge Duplicate Guests", "clients_hygiene", ToolTier.TIER_B_CRM_WRITE, "Atomically merge a duplicate guest into the primary profile.", handler=_handle_merge_duplicates),
            ToolDefinition("create_trip", "Create Reservation", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Create a new CRMTrip reservation.", handler=_handle_create_trip),
            ToolDefinition("update_trip", "Update Trip / Host / Flight", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Update trip status, room, dates, flight, host advisor, or itinerary blocks.", handler=_handle_update_trip),
            ToolDefinition("bulk_trip_action", "Bulk Trip Action", "trips_bulk", ToolTier.TIER_B_CRM_WRITE, "Bulk assign host, update status, or stage group broadcast drafts.", handler=_handle_bulk_trip_action),
            ToolDefinition("export_manifest", "Export Manifest", "trips_bulk", ToolTier.TIER_A_READ_NAV, "Compile rooming list, kitchen dietary sheet, or airport driver manifest.", target_tab="cohorts", handler=_handle_export_manifest),
            ToolDefinition("upsert_cohort", "Create / Update Cohort", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Create or update a dynamic retreat cohort.", target_tab="cohorts", handler=_handle_upsert_cohort),
            ToolDefinition("check_cohort_readiness", "Check Cohort Readiness", "cohorts_waitlist", ToolTier.TIER_A_READ_NAV, "Check cohort readiness scores and missing items.", target_tab="cohorts", handler=_handle_check_cohort_readiness),
            ToolDefinition("stage_cohort_chasers", "Stage Chaser Batch", "cohorts_waitlist", ToolTier.TIER_C_EXTERNAL_DRAFT, "Stage T-60/T-30/T-14/T-7 missing-items chaser drafts into /portal/drafts.", target_url="/portal/drafts", target_tab="cohorts", handler=_handle_stage_cohort_chasers),
            ToolDefinition("promote_waitlist_guest", "Promote Waitlist Guest", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Promote top waitlisted guest with 48h hold and stage offer draft.", target_tab="cohorts", handler=_handle_promote_waitlist),
            ToolDefinition("find_roommate_matches", "Find Roommate Matches", "cohorts_waitlist", ToolTier.TIER_A_READ_NAV, "Find compatible solo guests seeking roommates.", target_tab="cohorts", handler=_handle_find_roommate_matches),
            ToolDefinition("pair_roommates", "Pair Solo Roommates", "cohorts_waitlist", ToolTier.TIER_B_CRM_WRITE, "Pair two solo guests into a shared room with optional 50/50 split.", target_tab="cohorts", handler=_handle_pair_roommates),
            ToolDefinition("record_payment", "Record Payment / Settle Balance", "billing_commissions", ToolTier.TIER_B_CRM_WRITE, "Record USD/FX payment or settle remaining balance.", target_tab="billing", handler=_handle_record_payment),
            ToolDefinition("calculate_cancellation_policy", "Cancellation Policy Calculation", "billing_commissions", ToolTier.TIER_A_READ_NAV, "Calculate refund/forfeiture under 60/30-day policy.", target_tab="billing", handler=_handle_cancellation_policy),
            ToolDefinition("upsert_commission", "Log / Update VAX Commission", "billing_commissions", ToolTier.TIER_B_CRM_WRITE, "Log commission or transition EXPECTED -> INVOICED -> PAID.", target_tab="billing", handler=_handle_upsert_commission),
            ToolDefinition("query_fx_rates", "Query Live FX Rates", "billing_commissions", ToolTier.TIER_A_READ_NAV, "Query live/fallback USD exchange rates.", target_tab="billing", handler=_handle_query_fx_rates),
            ToolDefinition("create_advisor_task", "Create Advisor Task", "tasks_audit", ToolTier.TIER_B_CRM_WRITE, "Create a follow-up task assigned to Kareena or Armaan.", low_risk=True, handler=_handle_create_task),
            ToolDefinition("update_advisor_task", "Update Advisor Task", "tasks_audit", ToolTier.TIER_B_CRM_WRITE, "Complete, snooze, or reassign an advisor task.", low_risk=True, handler=_handle_update_task),
            ToolDefinition("query_advisor_tasks", "Query Advisor Tasks", "tasks_audit", ToolTier.TIER_A_READ_NAV, "List open or overdue advisor tasks.", handler=_handle_query_tasks),
            ToolDefinition("inspect_audit_log", "Inspect Staff Audit Log", "tasks_audit", ToolTier.TIER_A_READ_NAV, "Inspect recent staff AuditEvent mutations.", handler=_handle_inspect_audit_log),
            ToolDefinition("stage_guest_communication", "Stage Guest Draft", "external_comms", ToolTier.TIER_C_EXTERNAL_DRAFT, "Stage email or WhatsApp draft into /portal/drafts (never sends autonomously).", target_url="/portal/drafts", handler=_handle_stage_communication),
            ToolDefinition("run_milestone_sweep", "Run Pre-Departure Milestone Sweep", "cohorts_waitlist", ToolTier.TIER_C_EXTERNAL_DRAFT, "Sweep active cohorts for T-60/T-30/T-14/T-7 windows and idempotently stage missing-item chasers.", target_url="/portal/drafts", handler=_handle_run_milestone_sweep),
            ToolDefinition("check_communications_health", "Check Email & SMTP Status", "system_ops", ToolTier.TIER_A_READ_NAV, "Inspect Resend, SMTP fallback, WhatsApp, and milestone cron readiness.", target_url="/portal/drafts", handler=_handle_check_comms_health),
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
        reply = re.sub(rf"\b{re.escape(first)}(?:'s)?\b", c["full_name"], original_clause, count=1, flags=re.IGNORECASE)
        if c["full_name"].lower() not in reply.lower():
            reply = f"{original_clause} ({c['full_name']})"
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


def _parse_single_clause(
    clause: str,
    db: Session,
    shared_guest: Optional[Dict[str, Any]],
    shared_slug: Optional[str],
    guest_context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    cl = clause.strip()
    lo = cl.lower()
    slug = resolve_cohort_slug(cl, db=db, default=shared_slug)

    def _resolve_target_guest() -> Dict[str, Any]:
        res = resolve_guest_candidates(cl, db, guest_context=guest_context)
        if res["status"] == "not_found" and shared_guest:
            return {"status": "matched", **shared_guest}
        return res

    # 1. UI Navigation, Tabs, Lenses, Modals & Guest Drawer (Tier A)
    for route, kws in [
        ("/portal/drafts", ["open drafts", "go to drafts", "review queue", "open review queue", "show drafts"]),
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
                "title": f"Open {route}",
                "fields": {"route": route, "title": f"Open {route}"},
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
        ("cohorts", ["cohorts tab", "switch to cohorts", "open cohorts", "villas tab", "switch to villas"]),
        ("attendees", ["attendees tab", "switch to attendees", "roster tab", "all guests table"]),
    ]:
        if any(k in lo for k in kws):
            return {
                "tool_name": "crm_ui_command",
                "tier": ToolTier.TIER_A_READ_NAV,
                "low_risk": True,
                "title": f"Switch to {tab_key.title()}",
                "fields": {"route": "/portal/crm", "crm_tab": tab_key, "title": f"Switch to {tab_key.title()} Tab"},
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
    ) and not any(k in lo for k in ["settle", "record", "log", "pay ", "paid "]):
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
        return {"tool_name": "check_communications_health", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Check Email & SMTP Status", "fields": {}}

    if any(k in lo for k in ["milestone sweep", "run milestone", "departure sweep", "run t-60", "run t-30", "scheduled reminders"]):
        return {
            "tool_name": "run_milestone_sweep",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": "Run Pre-Departure Milestone Sweep",
            "fields": {"sanctuary_slug": slug} if slug else {},
        }

    if any(k in lo for k in ["fx rate", "exchange rate", "live fx", "currency rate", "mxn rate", "eur rate"]):
        return {"tool_name": "query_fx_rates", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Query Live FX Rates", "fields": {}}

    # 3. Audit Log (Tier A)
    if any(k in lo for k in ["audit log", "audit events", "recent staff", "staff activity", "who changed"]):
        return {"tool_name": "inspect_audit_log", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Inspect Staff Audit Log", "fields": {"limit": 10}}

    # 4. Duplicate Detection & Merge
    if any(k in lo for k in ["detect duplicate", "find duplicate", "check duplicate", "duplicate guest", "duplicate client", "scan duplicate"]):
        return {"tool_name": "detect_duplicate_clients", "tier": ToolTier.TIER_A_READ_NAV, "low_risk": True, "title": "Detect Duplicate Guests", "fields": {}}

    if "merge" in lo and any(k in lo for k in ["duplicate", "profile", "client", "guest", "into"]):
        m_pair = re.search(r"merge\s+(.+?)\s+(?:into|with)\s+(.+)$", cl, re.IGNORECASE)
        fields: Dict[str, Any] = {}
        if m_pair:
            dup_res = resolve_guest_candidates(m_pair.group(1), db)
            pri_res = resolve_guest_candidates(m_pair.group(2), db)
            if pri_res["client"] and dup_res["client"]:
                fields["primary_client_id"] = pri_res["client"].id
                fields["primary_name"] = pri_res["client"].full_name
                fields["duplicate_client_id"] = dup_res["client"].id
                fields["duplicate_name"] = dup_res["client"].full_name
        return {"tool_name": "merge_duplicate_clients", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": "Merge Duplicate Profiles", "fields": fields}

    # 5. Cohort Readiness / Chasers / Waitlist / Roommates
    if any(k in lo for k in ["readiness", "cohort ready", "missing items"]) and "chaser" not in lo and "stage" not in lo:
        return {
            "tool_name": "check_cohort_readiness",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": f"Cohort Readiness ({slug or 'puerto-vallarta-2027'})",
            "fields": {"sanctuary_slug": slug or "puerto-vallarta-2027"},
        }

    if any(k in lo for k in ["chaser", "chase missing", "t-60", "t-30", "t-14", "t-7", "t60", "t30", "t14", "t7"]):
        ms_m = re.search(r"\bt[\-\s]?(60|30|14|7)\b", lo)
        milestone = f"T-{ms_m.group(1)}" if ms_m else "T-30"
        return {
            "tool_name": "stage_cohort_chasers",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": f"Stage {milestone} Chasers ({slug or 'puerto-vallarta-2027'})",
            "fields": {"sanctuary_slug": slug or "puerto-vallarta-2027", "milestone": milestone},
        }

    if ("promote" in lo and "waitlist" in lo) or any(k in lo for k in ["promote waitlist", "promote top waitlist", "waitlist guest", "48h hold", "48-hour hold", "72h hold", "72-hour hold", "promote from waitlist"]):
        hold_m = re.search(r"\b(\d{2,3})\s*(?:h|hr|hrs|hour|hours|\-hour)\b", lo)
        hold_hours = max(12, min(168, int(hold_m.group(1)))) if hold_m else 48
        fields: Dict[str, Any] = {"sanctuary_slug": slug or "puerto-vallarta-2027", "hold_hours": hold_hours}
        g = _resolve_target_guest()
        if g["status"] == "matched" and g.get("trip"):
            fields["trip_id"] = g["trip"].id
            fields["client_name"] = g["client"].full_name
            if g["trip"].sanctuary_slug:
                fields["sanctuary_slug"] = g["trip"].sanctuary_slug
        return {
            "tool_name": "promote_waitlist_guest",
            "tier": ToolTier.TIER_B_CRM_WRITE,
            "low_risk": False,
            "title": f"Promote Waitlist ({fields.get('client_name') or fields['sanctuary_slug']})",
            "fields": fields,
        }

    if ("pair" in lo and "roommate" in lo) or re.search(r"\bpair\s+\S+.*\b(?:and|with)\b", lo):
        m_pair = re.search(r"pair\s+(.+?)\s+(?:and|with)\s+(.+?)(?:\s+(?:with|in|for|as|50/50|split|roommate)|$)", cl, re.IGNORECASE)
        fields = {
            "sanctuary_slug": slug or "puerto-vallarta-2027",
            "split_folio_evenly": ("50/50" in lo or "split" in lo or "half" in lo),
        }
        if m_pair:
            ga = resolve_guest_candidates(m_pair.group(1), db)
            gb = resolve_guest_candidates(m_pair.group(2), db)
            if ga["client"]:
                fields["guest_a"] = ga["client"].full_name
                if ga["trip"]:
                    fields["primary_trip_id"] = ga["trip"].id
            if gb["client"]:
                fields["guest_b"] = gb["client"].full_name
                if gb["trip"]:
                    fields["secondary_trip_id"] = gb["trip"].id
        return {"tool_name": "pair_roommates", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": "Pair Solo Roommates", "fields": fields}

    if any(k in lo for k in ["roommate match", "solo roommate", "find roommate", "seeking roommate", "who wants a roommate"]):
        return {
            "tool_name": "find_roommate_matches",
            "tier": ToolTier.TIER_A_READ_NAV,
            "low_risk": True,
            "title": f"Find Roommate Matches ({slug or 'puerto-vallarta-2027'})",
            "fields": {"sanctuary_slug": slug or "puerto-vallarta-2027"},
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
        c_title = title_m.group(1).strip() if title_m else (slug.replace("-", " ").title() if slug else "New Sanctuary Cohort")
        is_create = bool(re.search(r"\b(create|add|new)\b", lo))
        c_slug = re.sub(r"[^a-z0-9]+", "-", c_title.lower()).strip("-") if (is_create and title_m) else (slug or re.sub(r"[^a-z0-9]+", "-", c_title.lower()).strip("-"))
        fields = {
            "slug": c_slug,
            "title": c_title,
            "destination": c_title,
            "capacity_limit": int(cap_m.group(1)) if cap_m else 12,
            "dates": " to ".join(dates[:2]) if dates else "Dates TBA",
        }
        return {"tool_name": "upsert_cohort", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Upsert Cohort: {c_title}", "fields": fields}

    # 7. Bulk Trip Ops
    if "bulk" in lo or "everyone in" in lo or "all guests in" in lo or ("broadcast" in lo and any(k in lo for k in ["group", "cohort", "all", "bulk", "stage"])):
        if "broadcast" in lo or "message all" in lo or "email all" in lo:
            return {
                "tool_name": "bulk_trip_action",
                "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
                "low_risk": False,
                "title": f"Stage Group Broadcast ({slug or 'All'})",
                "fields": {"action": "stage_broadcast", "sanctuary_slug": slug, "message": cl},
            }
        host = _extract_host(cl)
        if host and ("assign" in lo or "host" in lo):
            return {
                "tool_name": "bulk_trip_action",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Bulk Assign Host: {host}",
                "fields": {"action": "assign_host", "sanctuary_slug": slug, "value": host},
            }
        for st in ("CONFIRMED", "DEPOSIT_PAID", "WAITLIST", "CANCELLED"):
            if st.lower().replace("_", " ") in lo or st.lower() in lo:
                return {
                    "tool_name": "bulk_trip_action",
                    "tier": ToolTier.TIER_B_CRM_WRITE,
                    "low_risk": False,
                    "title": f"Bulk Update Status: {st}",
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
        amt, _ = _extract_money_and_currency(cl)
        vax_m = re.search(r"\b(\d{7,10})\b", lo)
        status = "PAID" if "paid" in lo else ("INVOICED" if "invoiced" in lo else "EXPECTED")
        sup = "Funjet Vacations" if "funjet" in lo else ("Apple Vacations" if "apple" in lo else ("Travel Impressions" if "travel impressions" in lo else "ALGV / VAX VacationAccess"))
        g = _resolve_target_guest()
        fields = {"supplier_name": sup, "status": status, "sanctuary_slug": slug or "puerto-vallarta-2027"}
        if amt is not None:
            fields["expected_commission"] = amt
        if vax_m:
            fields["vax_reservation_number"] = vax_m.group(1)
        if g["status"] == "matched":
            fields["client_id"] = g["client"].id
            fields["client_name"] = g["client"].full_name
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
        return {"tool_name": "upsert_commission", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Commission ({status}) — {sup}", "fields": fields}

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
            "title": "Query Advisor Tasks",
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
            fields["due_date"] = _extract_iso_date(cl) or (datetime.now(timezone.utc).date() + timedelta(days=3)).isoformat()
        host = _extract_host(cl)
        if host:
            fields["assigned_to"] = host
        return {"tool_name": "update_advisor_task", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": True, "title": "Update Advisor Task", "fields": fields}

    if re.search(r"\b(add|create|new|remind|schedule)\b.*\b(task|follow[\-\s]?up|reminder|to[\-\s]?do)\b", lo) or lo.startswith("remind me"):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        due = _extract_iso_date(cl)
        host = _extract_host(cl) or "Kareena Islam"
        prio = "HIGH" if ("urgent" in lo or "high" in lo) else "NORMAL"
        task_title = re.sub(r"^(?:add|create|new)\s+(?:a\s+)?(?:advisor\s+)?(?:task|reminder|follow[\-\s]?up)\s*(?:to\s*)?", "", cl, flags=re.IGNORECASE).strip() or cl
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
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        amt, _ = _extract_money_and_currency(cl)
        trip_fields: Dict[str, Any] = {
            "sanctuary_slug": slug or "puerto-vallarta-2027",
        }
        if g["status"] == "matched":
            trip_fields["client_id"] = g["client"].id
            trip_fields["client_name"] = g["client"].full_name
        else:
            nm = re.search(r"\b(?:book|for)\s+([A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+(?:\s+[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'\-]+){1,2})", cl)
            if nm:
                trip_fields["client_name"] = nm.group(1).strip()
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
        if trip_fields.get("client_id") or trip_fields.get("client_name"):
            return {
                "tool_name": "create_trip",
                "tier": ToolTier.TIER_B_CRM_WRITE,
                "low_risk": False,
                "title": f"Book Trip — {trip_fields.get('client_name', 'Guest')}",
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
                    f"Warmly {guest_first},\n\n"
                    f"Reaching out from Kareena & Armaan at KAI Wellness Retreats regarding {advisor_msg}.\n\n"
                    f"Please reply directly to this note if you need anything at all.\n\n"
                    f"With warmth,\nKAI Concierge Desk"
                )
        return {
            "tool_name": "stage_guest_communication",
            "tier": ToolTier.TIER_C_EXTERNAL_DRAFT,
            "low_risk": False,
            "title": f"Stage {channel.title()} Draft" + (f" — {g['client'].full_name}" if g["status"] == "matched" else ""),
            "fields": fields,
        }

    # 13. Compliance Toggle (Waiver / Medical Clearance)
    if any(k in lo for k in ["waiver", "medical clear", "clinical clear", "health clear"]):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            fields = {"client_id": g["client"].id, "client_name": g["client"].full_name}
            if g["trip"]:
                fields["trip_id"] = g["trip"].id
            if "waiver" in lo:
                fields["waiver_signed"] = not any(neg in lo for neg in ["unsigned", "not signed", "uncheck", "pending"])
            if "medical" in lo or "clinical" in lo or "health" in lo:
                fields["medical_cleared"] = not any(neg in lo for neg in ["not cleared", "pending", "uncheck"])
            return {"tool_name": "toggle_client_compliance", "tier": ToolTier.TIER_B_CRM_WRITE, "low_risk": False, "title": f"Compliance — {g['client'].full_name}", "fields": fields}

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
    ):
        g = _resolve_target_guest()
        if g["status"] == "ambiguous":
            return {"disambiguation": _build_disambiguation(cl, g["candidates"])}
        if g["status"] == "matched":
            settle = any(k in lo for k in ["settle", "remaining balance", "paid in full", "full balance"])
            amt, cur = _extract_money_and_currency(cl)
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
                return {
                    "disambiguation": {
                        "reason": "missing_field",
                        "prompt": f"What payment amount should I record for **{g['client'].full_name}**?",
                        "options": [
                            {"label": "Settle remaining balance", "reply_text": f"Settle remaining balance for {g['client'].full_name}"},
                            {"label": "Record $1,500 USD", "reply_text": f"Record payment of $1,500 for {g['client'].full_name}"},
                            {"label": "Record $2,450 USD", "reply_text": f"Record payment of $2,450 for {g['client'].full_name}"},
                        ],
                    }
                }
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
                "title": f"Payment — {g['client'].full_name}",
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

    return None


# =============================================================================
# 6. UNIFIED EXECUTION & PLANNING ENTRY POINTS
# =============================================================================

def execute_universal_action(
    tool_name: str,
    fields: Dict[str, Any],
    db: Session,
    admin: Optional[Any] = None,
) -> Dict[str, Any]:
    tool = UNIVERSAL_TOOLKIT.get(tool_name)
    if not tool or not tool.handler:
        return {"success": False, "error": f"Unknown universal tool: {tool_name}"}

    principal = _ensure_admin(admin)
    if tool.tier == ToolTier.TIER_C_EXTERNAL_DRAFT:
        fields = dict(fields)
        fields["send_immediately"] = False

    try:
        result = tool.handler(dict(fields), db, principal)
        result.setdefault("tool_name", tool_name)
        result.setdefault("safety_tier", tool.tier.value)
        return result
    except Exception as exc:
        db.rollback()
        logger.error(f"Universal tool error ({tool_name}): {exc}", exc_info=True)
        return {"success": False, "tool_name": tool_name, "error": str(exc)}


def execute_action_chain(
    steps: List[Dict[str, Any]],
    db: Session,
    admin: Optional[Any] = None,
) -> Dict[str, Any]:
    principal = _ensure_admin(admin)
    results: List[Dict[str, Any]] = []
    all_ok = True
    summaries: List[str] = []
    combined_changes: Dict[str, Any] = {}
    target_url: Optional[str] = None

    for idx, step in enumerate(steps):
        t_name = str(step.get("tool_name") or step.get("action_type") or "")
        s_fields = dict(step.get("fields") or step.get("payload") or {})
        res = execute_universal_action(t_name, s_fields, db=db, admin=principal)
        results.append(res)
        if not res.get("success"):
            all_ok = False
        if res.get("summary"):
            summaries.append(f"{idx + 1}. {res['summary']}" if len(steps) > 1 else res["summary"])
        if res.get("changes") and isinstance(res["changes"], dict):
            combined_changes[f"step_{idx + 1}_{t_name}"] = res["changes"]
        if res.get("target_url"):
            target_url = res["target_url"]

    return {
        "success": all_ok,
        "entity_type": results[-1].get("entity_type") if results else "crm",
        "record_id": results[-1].get("record_id") if results else None,
        "title": f"Executed {len(results)} Actions" if len(results) > 1 else (results[0].get("title") if results else "Executed Action"),
        "summary": "\n".join(summaries) if summaries else "Actions completed.",
        "step_results": results,
        "changes": results[0].get("changes") if len(results) == 1 else combined_changes,
        "target_url": target_url,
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
    clauses = _split_compound_clauses(normalized)
    if not clauses:
        return None

    shared_slug = resolve_cohort_slug(normalized, db=db, default=sanctuary_slug)
    shared_guest: Optional[Dict[str, Any]] = None
    planned_steps: List[Dict[str, Any]] = []

    for clause in clauses:
        parsed = _parse_single_clause(clause, db, shared_guest, shared_slug, guest_context)
        if not parsed:
            continue
        if "disambiguation" in parsed:
            return {
                "handled": True,
                "normalized_message": normalized,
                "safety_tier": ToolTier.TIER_A_READ_NAV.value,
                "disambiguation": parsed["disambiguation"],
                "response_text": parsed["disambiguation"]["prompt"],
                "form_fill_proposal": {
                    "form_type": "disambiguation",
                    "action_type": "disambiguation",
                    "form_title": "Clarify Before Running",
                    "action_title": "Clarify Before Running",
                    "fields": parsed["disambiguation"],
                    "summary": parsed["disambiguation"]["prompt"],
                    "requires_approval": False,
                    "executed": False,
                    "safety_tier": ToolTier.TIER_A_READ_NAV.value,
                    "disambiguation": parsed["disambiguation"],
                },
            }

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
            "response_text": exec_res["summary"],
            "form_fill_proposal": proposal,
        }

    if all_tier_c:
        exec_res = execute_action_chain(planned_steps, db=db, admin=admin)
        return {
            "handled": True,
            "normalized_message": normalized,
            "safety_tier": ToolTier.TIER_C_EXTERNAL_DRAFT.value,
            "executed": True,
            "steps": planned_steps,
            "result": exec_res,
            "response_text": exec_res["summary"],
            "form_fill_proposal": {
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
        }
        for s in planned_steps
    ]

    if auto_run_low_risk and all_low_risk_write:
        exec_res = execute_action_chain(planned_steps, db=db, admin=admin)
        return {
            "handled": True,
            "normalized_message": normalized,
            "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
            "executed": True,
            "steps": serialized_steps,
            "result": exec_res,
            "response_text": exec_res["summary"],
            "form_fill_proposal": {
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
        f"Ready to apply **{len(serialized_steps)} action(s)**:\n"
        + "\n".join(step_lines)
        + "\n\nClick **Approve & Run** (or say *“confirm”*) to apply."
    )
    return {
        "handled": True,
        "normalized_message": normalized,
        "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
        "executed": False,
        "steps": serialized_steps,
        "response_text": summary_text,
        "form_fill_proposal": {
            "form_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
            "action_type": "universal_action_chain" if len(serialized_steps) > 1 else serialized_steps[0]["tool_name"],
            "form_title": title,
            "action_title": title,
            "target_url": "/portal/drafts" if ToolTier.TIER_C_EXTERNAL_DRAFT in tiers else "/portal/crm",
            "target_tab": "attendees",
            "fields": serialized_steps[0]["fields"],
            "summary": summary_text,
            "requires_approval": True,
            "approval_required": True,
            "executed": False,
            "safety_tier": ToolTier.TIER_B_CRM_WRITE.value,
            "steps": serialized_steps,
        },
    }
