import re
import logging
import unicodedata
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.orm import Session
from rapidfuzz import fuzz
from backend.sidecar.models import StagedVoucherDiff, StagingIntake, CRMTrip
from backend.models import ActionDraft

logger = logging.getLogger("kai_reconciliation")

_HONORIFIC_RE = re.compile(r"\b(mr|mrs|ms|miss|dr|prof|sir|madam)\.?\b", re.IGNORECASE)


def _normalize_manifest_name(raw: Optional[str]) -> str:
    """Normalizes resort rooming-list names ('ROSTOVA, ELENA MS.' / 'José García') to clean lowercase ASCII tokens."""
    if not raw or not isinstance(raw, str):
        return ""
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", raw).replace("\xa0", " ").strip()
    if not s:
        return ""
    # Fold diacritics (José -> Jose)
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    # Strip honorifics (Mr., Mrs., Ms., Dr.)
    s = _HONORIFIC_RE.sub(" ", s)
    # Handle "LAST, FIRST" -> "FIRST LAST"
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) == 2:
            s = f"{parts[1]} {parts[0]}"
    s = re.sub(r"[^a-zA-Z0-9\s\-']", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


MAX_VOUCHER_CHARS = 200_000
# Each separator can match in only one way, so a failed match costs no backtracking.
_LABELLED_REFERENCE = re.compile(
    r"\b(?:confirmation|voucher|folio|booking ?id|vax(?: ?(?:booking|reservation))?|ref)\b"
    r"(?:\s?(?:number|no\b\.?))?\s?[:#-]?\s?#?\s?([A-Z0-9_-]{4,32})(?![A-Z0-9_-])",
    re.IGNORECASE,
)
_HASH_REFERENCE = re.compile(r"#\s?([A-Z0-9_-]{5,32})(?![A-Z0-9_-])", re.IGNORECASE)


_DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-](?:\d{4}|\d{2})"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]{0,6}\.?\s\d{1,2}(?:st|nd|rd|th)?,?\s\d{4}"
    r"|\d{1,2}\s(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]{0,6}\.?,?\s\d{4})\b",
    re.IGNORECASE,
)
_CHECK_IN_LABEL = re.compile(r"\b(?:check[ -]?in|arrival|arrive[sd]?)\b", re.IGNORECASE)
_CHECK_OUT_LABEL = re.compile(r"\b(?:check[ -]?out|departure|depart(?:s|ed)?)\b", re.IGNORECASE)
# Dates that are about the paperwork, not the stay.
_OTHER_DATE = re.compile(r"\b(?:issued|issue date|booked|booking date|printed|due|deadline|date of birth|dob|born)\b[^\n\d]{0,25}" + _DATE.pattern[2:], re.IGNORECASE)
# "CA$" and "MX$" must be tried before a plain "$".
_CURRENCIES = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "MX$": "MXN", "$": "USD", "€": "EUR", "£": "GBP"}
_CODES = "USD|EUR|GBP|MXN|CAD|CHF"
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?![\d,])|\d{1,9}(?:\.\d{1,2})?(?!\d)"
_MONEY = re.compile(
    rf"(?:\b(?P<code>{_CODES})\s?)?(?P<sign>US\$|CA\$|C\$|MX\$|[$€£])?\s?(?P<amount>{_NUMBER})(?:\s?(?P<after>{_CODES})\b)?",
    re.IGNORECASE,
)
_TOTAL_LABEL = re.compile(r"(?<!sub)(?<!sub[ -])\b(?:grand total|total)\b", re.IGNORECASE)
_PART_TOTAL = re.compile(r"^\s?(?:nights?|guests?|adults?|rooms?|tax(?:es)?|paid|savings?|discount|due)\b", re.IGNORECASE)


def _labelled_date(label: "re.Pattern[str]", text: str) -> Optional[str]:
    """The first date shortly after the label, on the same line or the next."""
    for found in label.finditer(text):
        date = _DATE.search(text[found.end():found.end() + 60])
        if date:
            return date.group(0)
    return None


def _money_in(text: str) -> Optional[Tuple[float, str]]:
    """The first amount in `text` that has a currency."""
    for m in _MONEY.finditer(text):
        # The code says more than the sign: "$8,000 MXN" is pesos.
        code = (m.group("after") or m.group("code") or "").upper() or _CURRENCIES.get((m.group("sign") or "").upper())
        if code:
            return float(m.group("amount").replace(",", "")), code
    return None


def _voucher_total(text: str) -> Tuple[Optional[float], Optional[str]]:
    """The amount labelled as the total, or the first amount when none is labelled."""
    labelled = []
    for m in _TOTAL_LABEL.finditer(text):
        rest = text[m.end():m.end() + 60].split("\n")[0]
        money = None if _PART_TOTAL.match(rest) else _money_in(rest)
        if money:
            labelled.append((not m.group(0).lower().startswith("grand"), money))
    if labelled:
        return min(labelled, key=lambda item: item[0])[1]
    return _money_in(text) or (None, None)


def parse_voucher_text(document_text: Optional[str], sanctuary_slug: str = "nosara") -> Dict[str, Any]:
    """
    Extracts dates, confirmation numbers, room tiers, and rate details
    from raw voucher or contract text.
    """
    clean_text = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", str(document_text or "")).replace("\xa0", " ")
    # Long runs of spaces and dots made the pattern below take minutes on a hostile file.
    clean_text = re.sub(r"[^\S\n]+", " ", clean_text[:MAX_VOUCHER_CHARS])

    # Confirmation / Voucher Number — require at least one digit so English labels like "Number" are never captured
    voucher_ref = "VOUCHER-UNKNOWN"
    for pattern in (_LABELLED_REFERENCE, _HASH_REFERENCE):
        found = next((m.group(1) for m in pattern.finditer(clean_text) if any(ch.isdigit() for ch in m.group(1))), None)
        if found:
            voucher_ref = found.upper()
            break

    # What the voucher does not say stays empty. A made-up date or price would be checked against real bookings.
    check_in = _labelled_date(_CHECK_IN_LABEL, clean_text)
    check_out = _labelled_date(_CHECK_OUT_LABEL, clean_text)
    if not check_in and not check_out:
        stay = [m.group(0) for m in _DATE.finditer(_OTHER_DATE.sub(" ", clean_text))][:2]
        check_in, check_out = (stay + [None, None])[:2]
    total_rate, currency = _voucher_total(clean_text)

    # Room codes
    room_codes = re.findall(r"\b(?:VILLA-\d{2}|PAVILION-[A-Z]|SUITE-\d{2}|ROOM-\d{2})\b", clean_text, re.IGNORECASE)

    return {
        "voucher_ref": voucher_ref,
        "sanctuary_slug": sanctuary_slug,
        "check_in": check_in,
        "check_out": check_out,
        "total_amount": total_rate,
        "currency": currency,
        "identified_room_codes": list(set(room_codes)),
        "raw_text_snippet": clean_text[:200]
    }


def audit_manifest_diff(
    db: Session,
    sanctuary_slug: str,
    external_guest_records: List[Dict[str, Any]],
    document_name: str = "operator_manifest.csv"
) -> StagedVoucherDiff:
    """
    Reconciles external ground operator guest lists against KAI's Sanctuary CRM staging records.
    Uses RapidFuzz for name matching and Polars for manifest validation.
    Strictly audits KAI's 12–14 guest maximum capacity constraint!
    """
    logger.info(f"Auditing manifest diff for sanctuary '{sanctuary_slug}' with {len(external_guest_records)} external records")

    # Fetch staged or synced intakes PLUS active native CRMTrip records (deduped by email)
    db_intakes = db.query(StagingIntake).filter(
        StagingIntake.sanctuary_slug == sanctuary_slug,
        StagingIntake.status.in_(["PENDING_APPROVAL", "APPROVED", "CONFIRMED_IN_CRM"])
    ).all()

    crm_records = [
        {
            "id": i.id,
            "client_name": i.client_name,
            "email": (i.email or "").strip().lower(),
            "room_tier": i.room_tier or "Private Villa Sanctuary",
            "source_ref": i.source_ref or ""
        }
        for i in db_intakes
    ]
    seen_emails = {r["email"] for r in crm_records if r["email"]}
    active_trips = db.query(CRMTrip).filter(
        CRMTrip.sanctuary_slug == sanctuary_slug,
        CRMTrip.status.notin_(["CANCELLED", "MEDICAL_FREEZE", "CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED", "WAITLIST", "WAITLIST_PRIORITY"]),
    ).all()
    for t in active_trips:
        e_norm = (t.client_email or "").strip().lower()
        if e_norm and e_norm in seen_emails:
            continue
        if e_norm:
            seen_emails.add(e_norm)
        crm_records.append({
            "id": t.id,
            "client_name": t.client_name,
            "email": e_norm,
            "room_tier": t.room_tier or "Private Villa Sanctuary",
            "source_ref": t.crm_trip_id or "",
        })

    discrepancies: List[Dict[str, Any]] = []

    # Filter out blank/null rows from messy resort CSV exports
    def _ext_name(g: Dict[str, Any]) -> Any:
        return g.get("name") or g.get("client_name") or g.get("guest_name") or g.get("full_name")

    valid_ext_records = [
        g for g in (external_guest_records or [])
        if isinstance(g, dict) and _normalize_manifest_name(_ext_name(g))
    ]

    # Polars manifest validation
    ext_count = len(valid_ext_records)
    crm_count = len(crm_records)
    confirmed_crm_count = crm_count
    cohort_cap = 14

    # Capacity Check
    over_capacity = "YES" if ext_count > cohort_cap or confirmed_crm_count > cohort_cap else "NO"
    if over_capacity == "YES":
        discrepancies.append({
            "type": "CAPACITY_VIOLATION",
            "severity": "CRITICAL",
            "message": f"Sanctuary cohort limit of {cohort_cap} exceeded. External manifest contains {ext_count} guests (Sanctuary CRM staging: {confirmed_crm_count})."
        })

    # Bidirectional RapidFuzz Name Matching (External -> CRM AND CRM -> External)
    matched_crm_ids = set()
    for ext_guest in valid_ext_records:
        ext_name_raw = str(_ext_name(ext_guest) or "").strip()
        ext_name_norm = _normalize_manifest_name(ext_name_raw)
        ext_room = str(ext_guest.get("room") or ext_guest.get("room_tier") or "Unassigned").strip() or "Unassigned"

        best_score = 0
        best_match = None

        for crm_guest in crm_records:
            crm_name_norm = _normalize_manifest_name(crm_guest.get("client_name"))
            if not crm_name_norm:
                continue
            score = fuzz.token_sort_ratio(ext_name_norm, crm_name_norm)
            if score > best_score:
                best_score = score
                best_match = crm_guest

        if best_score >= 80 and best_match:
            matched_crm_ids.add(best_match["id"])
            # Check room tier alignment
            crm_room = str(best_match.get("room_tier") or "")
            if ext_room != "Unassigned" and ext_room.lower() not in crm_room.lower():
                discrepancies.append({
                    "type": "ROOM_TIER_MISMATCH",
                    "severity": "MEDIUM",
                    "external_name": ext_name_raw,
                    "matched_crm_name": best_match["client_name"],
                    "external_room": ext_room,
                    "crm_room": best_match["room_tier"],
                    "message": f"Room discrepancy for {ext_name_raw}: External listed as '{ext_room}', Sanctuary CRM as '{best_match['room_tier']}'."
                })
        else:
            discrepancies.append({
                "type": "UNREGISTERED_MANIFEST_GUEST",
                "severity": "HIGH",
                "external_name": ext_name_raw,
                "external_room": ext_room,
                "message": f"Guest '{ext_name_raw}' appears on external ground manifest but does not match any Sanctuary CRM cohort record (best score: {best_score}%)."
            })

    # Reverse audit: Flag active CRM guests MISSING from the external hotel/ground-operator manifest!
    for crm_guest in crm_records:
        if crm_guest["id"] not in matched_crm_ids:
            discrepancies.append({
                "type": "MISSING_FROM_EXTERNAL_MANIFEST",
                "severity": "HIGH",
                "crm_name": crm_guest["client_name"],
                "crm_room": crm_guest["room_tier"],
                "message": f"Active KAI CRM guest '{crm_guest['client_name']}' ({crm_guest['room_tier']}) is MISSING from the external operator manifest!",
            })

    # Summary notes
    reconciliation_notes = (
        f"Manifest diff complete. External count: {ext_count}, Sanctuary CRM staging count: {confirmed_crm_count}. "
        f"Cohort cap: {cohort_cap}. Discrepancies flagged: {len(discrepancies)}."
    )

    diff_record = StagedVoucherDiff(
        sanctuary_slug=sanctuary_slug,
        document_name=document_name,
        external_count=ext_count,
        crm_cohort_count=crm_count,
        cohort_cap=cohort_cap,
        over_capacity=over_capacity,
        discrepancies=discrepancies,
        reconciliation_notes=reconciliation_notes,
        status="PENDING_APPROVAL"
    )
    db.add(diff_record)

    # Stage ActionDraft if discrepancies or over-capacity conditions exist
    if discrepancies or over_capacity == "YES":
        disc_summary = "\n".join([f"• [{d.get('severity', 'WARN')}] {d.get('message', '')}" for d in discrepancies[:3]])
        draft = ActionDraft(
            type="manifest_discrepancy",
            guest_name=f"{sanctuary_slug.title()} Ground Manifest",
            content=(
                f"Manifest Reconciliation Discrepancy ({sanctuary_slug.title()}):\n"
                f"Document: {document_name} | Over Capacity: {over_capacity}\n"
                f"External Count: {ext_count} | Sanctuary CRM Count: {confirmed_crm_count} (Cap: {cohort_cap})\n"
                f"Issues Flagged:\n{disc_summary}\n\n"
                f"Approving this draft acknowledges and resolves the discrepancy in the audit log."
            ),
            status="pending_review"
        )
        db.add(draft)

    db.commit()
    db.refresh(diff_record)

    return diff_record

