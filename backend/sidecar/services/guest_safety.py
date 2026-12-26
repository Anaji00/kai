"""
Allergy and health-note screening for kitchens and nurse triage.

Guests describe the same risk in many ways, so these rules fail towards review: wording that cannot be
understood is sent to a person, and is never reported as safe.
"""
from typing import Dict, List, Optional, Tuple
import re

RED_ALERT = "RED_ALERT_ANAPHYLAXIS"
CONFIRM_ALLERGY = "ALLERGY_CONFIRM_WITH_GUEST"

MEDICAL_CLEARANCE_STATUSES = frozenset({
    "PENDING_REVIEW", "CLEARED", "ACTION_REQUIRED", "CONTRAINDICATED", "MEDICAL_HOLD", "MEDICAL_FREEZE",
    "ATTENTION_NEEDED", "NEEDS_PHYSICIAN_CLEARANCE", "BLOCKED",
})
# Only the clinical workflow may lift one of these.
CLINICAL_HOLD_STATUSES = MEDICAL_CLEARANCE_STATUSES - {"PENDING_REVIEW", "CLEARED"}

_CLAUSE = re.compile(r"[.;!?\n]+")
_ALLERGY = r"(?:al+[eé]rg\w*|anaphyla\w*|epi[\s-]?pens?|auto[\s-]?injectors?|epinephrine)"
_ALLERGY_WORD = re.compile(rf"\b{_ALLERGY}\b")

# "No known allergies", "not allergic", "denies food allergies". The words allowed between the denial and the
# allergy are listed, so "No nuts, severe allergy" is not read as a denial.
_DENIED_ALLERGY = re.compile(
    rf"\b(?:no|not|never|denies|denied|without|zero|nil|non)\b(?:\s+|-)"
    rf"(?:(?:a|an|any|been|carry|carrying|current|diagnosed|drug|environmental|food|for|had|have|history|known|life-threatening|medication|"
    rf"major|need|needed|of|or|other|really|require|seasonal|serious|severe|with|and|the)(?:\s*[/&]\s*|\s+|-))*"
    rf"(?:(?:tree[\s-]?nut|nut|peanut|shellfish|seafood|gluten|dairy|egg|fish|soy|sesame)[\s-]+)?"
    rf"{_ALLERGY}\b(?:\s+to\s+(?:any\s+)?(?:food|foods|anything|medications?|drugs?)\b)?"
)
_NONE_ALLERGY = re.compile(
    r"\ballerg(?:y|ies|ens?)\s*[:=?–—-]*\s*(?:none(?:\s+(?:known|reported|noted))?|no|nil|n/?a|nka|nkda|nothing)\s*(?=$|[,)\]|])"
)
_EXCEPTION = re.compile(r"\b(?:but|except|excluding|other than|besides|apart from|aside from|only|just|however)\b")

_SEVERE_REACTION = re.compile(
    r"\b(?:anaphyla\w*|epi[\s-]?pens?|auto[\s-]?injectors?|epinephrine)\b"
    r"|\b(?:throat|tongue|airway|lips?|face)\b[^.;\n]{0,25}\b(?:swell\w*|swollen|clos\w*|tight\w*|constrict\w*)"
    r"|\b(?:swell\w*|swollen|clos\w*|tight\w*)\b[^.;\n]{0,15}\b(?:throat|tongue|airway)\b"
    r"|\b(?:can'?t|cannot|stops?|trouble|difficulty)\s+breath\w*"
)
_FOOD = re.compile(
    r"\b(?:(?:pea|ground|tree|hazel|wal|chest|pine|brazil)?[\s-]?nuts?|almonds?|cashews?|pecans?|pistachios?|macadamias?|filberts?|"
    r"shellfish|shrimps?|prawns?|lobsters?|crabs?|crustaceans?|mollus[ck]s?|clams?|mussels?|oysters?|scallops?|squid|"
    r"fish|seafood|sesame|tahini|soya?|soybeans?|eggs?|milk|dairy|lactose|wheat|gluten|mustard|celery|lupin|sulphites?|sulfites?|"
    r"legumes?|kiwis?|bananas?|avocados?|strawberr(?:y|ies)|citrus|mangos?|mangoes|coconuts?|corn|garlic|onions?|"
    r"cacahuates?|nueces|mariscos|camar[oó]n(?:es)?)\b"
)
_MAJOR_FOOD = re.compile(
    r"\b(?:(?:pea|ground|tree|hazel|wal)?[\s-]?nuts?|almonds?|cashews?|pecans?|pistachios?|macadamias?|"
    r"shellfish|shrimps?|prawns?|lobsters?|crabs?|sesame)\b"
)
_AVOIDS = re.compile(r"\b(?:no|avoids?|avoiding|can'?t (?:eat|have)|cannot (?:eat|have)|intoleran\w*|sensitiv\w*|free|without|react\w*|hives|swell\w*)\b")
_FREE_FROM_DIET = re.compile(r"\b(?:gluten|dairy|lactose)[\s-]?free\b")  # a menu type, handled by the diet flags
_SEVERE_ALLERGY = re.compile(rf"\b(?:severe|serious|life[\s-]?threatening|deadly|fatal)\b[^.;\n]{{0,40}}\b{_ALLERGY}\b")
_ENJOYS = re.compile(r"\b(?:loves?|likes?|enjoys?|prefers?|favou?rites?|fine with|ok(?:ay)? with|eats?)\b")


def allergy_level(dietary: Optional[str], health: Optional[str] = None) -> Optional[str]:
    """RED_ALERT for a disclosed food allergy or severe reaction, CONFIRM_ALLERGY when it is unclear, else None."""
    level = None
    for is_diet_field, field in ((True, dietary), (False, health)):
        for clause in _CLAUSE.split((field or "").lower().replace("’", "'")):
            stated = clause
            if not _EXCEPTION.search(clause):
                stated = _NONE_ALLERGY.sub(" ", _DENIED_ALLERGY.sub(" ", clause))

            stated = _FREE_FROM_DIET.sub(" ", stated)
            if _SEVERE_REACTION.search(stated) or _SEVERE_ALLERGY.search(stated):
                return RED_ALERT
            if _ALLERGY_WORD.search(stated):
                if _FOOD.search(stated):
                    return RED_ALERT
                level = CONFIRM_ALLERGY
            elif _FOOD.search(stated) and _AVOIDS.search(stated) and (is_diet_field or _MAJOR_FOOD.search(stated)):
                level = CONFIRM_ALLERGY
            elif is_diet_field and _MAJOR_FOOD.search(stated) and not _ENJOYS.search(stated):
                level = CONFIRM_ALLERGY  # a bare "peanuts" in the dietary field
    return level


_DENIED_ALLERGEN = re.compile(r"^\s*to\s+(?:[a-z]+[\s-]){0,2}[a-z]+(?:\s*(?:/|\bor\b)\s*[a-z]+)*")
_AUTO_INJECTOR = re.compile(r"\b(?:anaphyla\w*|epi[\s-]?pens?|auto[\s-]?injectors?|epinephrine)\b")


def allergy_statements(allergy_field: str, notes: str) -> Tuple[str, bool]:
    """
    What a guest says about allergies, with denied allergies removed: every line of the allergy answer, plus the
    sentences about allergies elsewhere ("I love shrimp" is not one). The flag is True for a severe reaction.
    """
    kept, severe = [], False
    for is_allergy_field, field in ((True, allergy_field), (False, notes)):
        for clause in _CLAUSE.split((field or "").lower().replace("’", "'")):
            stated = clause
            if not _EXCEPTION.search(clause):
                pieces, last = [], 0
                for denied in _DENIED_ALLERGY.finditer(clause):
                    pieces.append(clause[last:denied.start()])
                    last = denied.end()
                    allergen = _DENIED_ALLERGEN.match(clause[last:])
                    last += allergen.end() if allergen else 0
                stated = _NONE_ALLERGY.sub(" ", " ".join([*pieces, clause[last:]]))
            if is_allergy_field or _ALLERGY_WORD.search(stated):
                kept.append(stated)
                severe = severe or bool(_AUTO_INJECTOR.search(stated) or _SEVERE_ALLERGY.search(stated))
    return " . ".join(kept), severe


# ──── Nurse triage ────

# A denial covers a condition only when nothing but these words stands between them. "No sauna, pregnant",
# "no massage due to blood clots" and "no issues but pregnant" all say no to something else.
_DENIAL = re.compile(
    r"\b(?:no|not|never|denies|denied|without|negative for|free of|(?:do|does|did|have|has|am|is|are|was)n't)\b(?P<gap>[^.;:!?()\n]{0,90})$"
)
_CLAUSE_DASH = re.compile(r"\s[-–—/]\s|[–—]")
_DENIAL_FILLER = frozenset(
    "a an any the known history of prior previous past current currently active diagnosed diagnosis diagnoses family "
    "personal medical chronic serious severe significant major real other been being ever had have has having get gets suffer suffers "
    "suffered from experienced experience take takes taking taken use uses using on prescribed prescription i am is are "
    "was me my to with recent new".split()
)
_DENIED_ITEM = re.compile(
    r"allerg\w*|asthma|seizures?|epilep\w*|convulsions?|stroke|strokes|heart|cardiac|cardiovascular|blood|pressure|clots?|"
    r"thinners?|hypertension|high|low|pregnan\w*|surger(?:y|ies)|diabetes|medications?|medicines?|meds|drugs?|conditions?|"
    r"problems?|issues?|concerns?|disease|disorders?|attacks?|murmurs?|palpitations?|arr?h?ythmias?|pacemakers?|"
    r"aneurysms?|migraines?|cancer|injur(?:y|ies)|illness(?:es)?|fainting|neurological|respiratory"
)
# "No seizures since 2019" and "not on warfarin any more" describe a history, not its absence.
_PAST_HISTORY = re.compile(
    r"^[^.;:!?\n]{0,40}?\b(?:since|until|till|any\s?more|any longer|lately|recently|"
    r"(?:for|in|over)\s+(?:about |almost |nearly |over |the )?(?:last |past )?(?:\w+\s+)?(?:days?|weeks?|months?|years?))\b"
)


# "Pregnant: no", "Seizures? None"
_ANSWERED_NO = re.compile(r"^\s*[:=?]\s*(?:no|none|nil|never|negative|n/a)\s*(?=$|[.;,\n])")


def is_denied(text: str, start: int, end: int) -> bool:
    """
    True when the lowercase words text[start:end] name something the guest says they do not have.
    Anything unclear counts as disclosed, because a missed condition is worse than an extra nurse review.
    """
    if _ANSWERED_NO.match(text[end:]):
        return True
    denial = _DENIAL.search(text[max(0, start - 110):start])
    if not denial or _PAST_HISTORY.match(text[end:]):
        return False
    gap = denial.group("gap")
    if _CLAUSE_DASH.search(gap):
        return False
    # "no heart disease, seizures or epilepsy": a list joined by "or" shares one denial. Without it a comma ends the denial.
    if "," in gap and not (re.search(r"\b(?:or|nor)\s+(?:\w+\s+){0,2}$", gap) or re.match(r"[\w\s]*(?:,[\w\s]+)*,?\s+(?:or|nor)\b", text[end:])):
        return False
    *listed, direct = re.split(r",|/|\b(?:or|nor)\b", gap)
    if any(word not in _DENIAL_FILLER for word in re.findall(r"[a-z']+|\d+", direct)):
        return False
    return all(
        word in _DENIAL_FILLER or _DENIED_ITEM.fullmatch(word)
        for part in listed for word in re.findall(r"[a-z']+|\d+", part)
    )


TRIAGE_PATTERNS: Dict[str, re.Pattern] = {
    "CARDIO_VASCULAR_RISK": re.compile(
        r"\b(?:pacemaker|defibrillator|icd|arr?h?ythmia|a[\s-]?fib|atrial fibrillation|tachycardia|svt|palpitations?|cardiac|cardiomyopathy|"
        r"hypertension|high blood pressure|heart|angina|chest pains?|stents?|bypass|valve|myocardial|aneurysms?|strokes?|tia|"
        r"blood clots?|dvt|embolism|thrombosis|fainting|syncope)\b"
    ),
    "ANTICOAGULANT_BLEEDING_RISK": re.compile(
        r"\b(?:blood[\s-]?thinners?|anti[\s-]?coagulants?|warfarin|coumadin|eliquis|apixaban|xarelto|rivaroxaban|pradaxa|dabigatran|"
        r"heparin|lovenox|enoxaparin|plavix|clopidogrel|brilinta|ticagrelor|h(?:a)?emophilia|bleeding disorder)\b"
    ),
    "PREGNANCY_MODIFIED_SOMATICS": re.compile(r"\b(?:pregnan\w*|prenatal|trimester|expecting a (?:baby|child)|weeks along)\b"),
    "NEUROLOGICAL_SEIZURE_PRECAUTION": re.compile(r"\b(?:epilep\w*|seizures?|convulsions?)\b"),
    "COLD_EXPOSURE_CONTRAINDICATION": re.compile(r"\b(?:raynaud\w*|cold urticaria|peripheral neuropathy)\b"),
    "ORTHOPEDIC_RESTRICTED": re.compile(
        r"\b(?:acl|meniscus|dis[ck]s?|herniat\w*|sciatica|post[\s-]?op\w*|surgery|fractur\w*|(?:hip|knee|joint) replacement|"
        r"wheelchair|crutches|walker|cane)\b"
    ),
}

_NOTHING_DISCLOSED = re.compile(
    r"^(?:none(?: (?:known|reported|noted|specified))?|no|nil|n/?a|nothing(?: to report)?|healthy|good health|"
    r"no (?:known )?(?:health |medical )?(?:concerns|conditions|issues|problems|notes)|all good|cleared|[-—.])$"
)
_WAIVER_STAMP = re.compile(r"\[waiver e-signed by:[^\]]*\]", re.IGNORECASE)


def triage_flags(notes: str) -> List[str]:
    """Risk categories named in free text. A denial only counts when it directly governs the condition."""
    text = notes.lower().replace("’", "'")
    flags = []
    for flag, pattern in TRIAGE_PATTERNS.items():
        for match in pattern.finditer(text):
            if not is_denied(text, match.start(), match.end()):
                flags.append(flag)
                break
    return flags


_DIET_WORDS = re.compile(
    r"\b(?:diet\w*|vegan|vegetarian|pescatarian|plant[\s-]?based|kosher|halal|keto|paleo|ayurvedic|sattvic|coeliac|celiac|"
    r"fodmap|histamine|nightshades?|anti[\s-]?inflammatory|sugar|caffeine|meat|beef|pork|poultry|chicken|lamb|alcohol)\b"
)


def kitchen_notes(notes: Optional[str]) -> str:
    """
    The food and allergy parts of a guest's health notes, in their own words. The website has one box for health
    and diet together, and kitchens and hotels must not be shown the rest of it.
    """
    kept = []
    for part in re.split(r"[.;,!?\n]+", _WAIVER_STAMP.sub("", notes or "")):
        folded = part.lower().replace("’", "'")
        if any(p.search(folded) for p in (_ALLERGY_WORD, _SEVERE_REACTION, _FOOD, _DIET_WORDS)):
            kept.append(part.strip())
    return "; ".join(kept)


def allergy_words(notes: Optional[str]) -> str:
    """Only the sentences of a guest's health notes that raise an allergy, for lists that leave the nurse's hands."""
    sentences = [s.strip() for s in _CLAUSE.split(_WAIVER_STAMP.sub("", notes or "")) if allergy_level(None, s)]
    return "; ".join(filter(None, (kitchen_notes(s) or s for s in sentences)))


_MEDICAL_WORDS = re.compile(
    r"\b(?:diabet\w*|insulin|chemo\w*|cancer|tumou?r|surger(?:y|ies)|surgical|medications?|prescri\w*|disorder|disease|"
    r"syndrome|diagnos\w*|asthma\w*|injur(?:y|ies|ed)|miscarriage|postpartum|transplant|dialysis|addiction|recovery from)\b"
)


def names_a_medical_condition(text: str) -> bool:
    """Medical wording in a field meant for goals or diet, which a nurse should read before clearing a guest."""
    folded = (text or "").lower()
    return any(not is_denied(folded, m.start(), m.end()) for m in _MEDICAL_WORDS.finditer(folded))


def discloses_nothing(notes: str) -> bool:
    """True only for blank notes or a plain statement that there is nothing to disclose."""
    text = _WAIVER_STAMP.sub("", notes or "").lower().strip()
    parts = [p.strip() for p in _CLAUSE.split(text) if p.strip()]
    return all(_NOTHING_DISCLOSED.match(p) for p in parts)
