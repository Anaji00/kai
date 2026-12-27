import os
import re
import zlib
from typing import Any, Dict, Iterator, List, Optional
from sqlalchemy.orm import Session
from backend.sidecar.models import UploadedDocumentRecord, generate_uuid_str
from backend.models import ActionDraft
from backend.services.auth_service import AdminPrincipal, record_audit, record_clinical_access
from backend.sidecar.services.clinical_governance_engine import DeterministicClinicalEngine
from backend.sidecar.services.guest_safety import allergy_level, triage_flags

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB limit
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".csv", ".json", ".png", ".jpg", ".jpeg"}


# A small PDF can unpack to gigabytes, so the amount read from each one is capped.
MAX_PDF_PAGES = 100
MAX_PDF_TEXT_CHARS = 500_000
MAX_PDF_STREAMS = 200
MAX_STREAM_OUTPUT_BYTES = 256 * 1024


def _pdf_streams(raw_bytes: bytes) -> Iterator[bytes]:
    """The packed streams of a PDF, found in one pass over the file."""
    position = 0
    for _ in range(MAX_PDF_STREAMS):
        start = raw_bytes.find(b"stream", position)
        if start == -1:
            return
        start += len(b"stream")
        end = raw_bytes.find(b"endstream", start)
        if end == -1:
            return
        yield raw_bytes[start:end].strip(b"\r\n")
        position = end + len(b"endstream")


def sanitize_filename(filename: str) -> str:
    """A name that is safe to store and show. Folders are dropped and the extension survives shortening."""
    base = re.split(r"[\\/]", filename or "")[-1]
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", base)
    stem, ext = os.path.splitext(cleaned)
    if not stem.strip("._-"):  # "", "." and ".." name no file
        return "uploaded_document" + (ext if ext.lower() in ALLOWED_EXTENSIONS else "")
    ext = ext[:12]
    return stem[:120 - len(ext)] + ext


def _contents_match(ext: str, raw_bytes: bytes) -> bool:
    """Whether the bytes are what the extension says. A renamed program or archive is refused."""
    if ext == ".pdf":
        return b"%PDF-" in raw_bytes[:1024]
    if ext == ".png":
        return raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return raw_bytes.startswith(b"\xff\xd8\xff")
    return raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" not in raw_bytes[:8192]


# Airlines whose code is plainly an airline. Codes that are also words or vitamins need flight wording nearby.
_AIRLINES = "AA|AC|AF|AV|BA|CM|DL|EK|EY|FI|HA|JL|KE|KL|LA|LH|LO|LX|MU|NH|NK|NZ|OS|QF|QR|SK|SQ|SY|TK|TP|UA|UX|VA|VB|VS|VY|WN|WS|XP"
_AMBIGUOUS_AIRLINES = "AM|AS|AZ|B6|DM|F9|G4|IB|PD|SN|TS|Y4|4O"
_FLIGHT = re.compile(rf"\b(?:{_AIRLINES}|{_AMBIGUOUS_AIRLINES})\s?\d{{2,4}}\b")
_FLIGHT_CONTEXT = re.compile(r"\b(?:flights?|flt|airlines?|airport|arriv\w*|depart\w*|itinerary|boarding|terminal|vuelo)\b", re.IGNORECASE)

# Words that make a file a medical one even when no listed condition was recognised in it.
_MEDICAL_DOCUMENT = re.compile(
    r"\b(?:medical|medications?|physician|doctor|dr|clinic\w*|hospital|diagnos\w*|prescri\w*|patient|treatment|clearance|"
    r"symptoms?|allerg\w*|surgeon|health|nurse|dosage|mg)\b", re.IGNORECASE,
)

NEEDS_READING = "PENDING_RN_REVIEW"


def _flight_numbers(text: str) -> List[str]:
    found = []
    for match in _FLIGHT.finditer(text):
        number = match.group(0)
        nearby = text[max(0, match.start() - 60):match.end() + 60]
        if not re.match(_AMBIGUOUS_AIRLINES, number) or _FLIGHT_CONTEXT.search(nearby):
            found.append(number)
    return list(dict.fromkeys(found))[:3]


def parse_document_content(
    filename: str,
    raw_bytes: bytes,
    guest_name: str = None,
    intake_id: str = None
) -> Dict[str, Any]:
    """
    Parses document contents and extracts clinical health notes and travel details.
    Language is structured to be warm, clear, and serene for the client.
    """
    ext = os.path.splitext(filename)[1].lower()
    file_size = len(raw_bytes)
    unreadable = False

    if file_size == 0:
        raise ValueError("Uploaded file is empty (0 bytes).")
    if file_size > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"File size exceeds 10MB limit ({round(file_size / (1024 * 1024), 2)} MB).")
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("That file type is not supported. Use PDF, PNG, JPG, TXT, CSV or JSON.")
    if not _contents_match(ext, raw_bytes):
        raise ValueError(f"This file's contents are not a real {ext.lstrip('.').upper()} file. Nothing was saved.")

    # Decode text if text-based
    text_content = ""
    if ext in [".txt", ".csv", ".json"]:
        encoding = "utf-16" if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text_content = raw_bytes.decode(encoding, errors="ignore")
    elif ext == ".pdf":
        text_content = ""
        try:
            import io
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages_text = []
            for number, page in enumerate(reader.pages):
                if number >= MAX_PDF_PAGES or sum(map(len, pages_text)) >= MAX_PDF_TEXT_CHARS:
                    break
                extracted = page.extract_text()
                if extracted:
                    pages_text.append(extracted)
            text_content = "\n".join(pages_text).strip()
        except Exception as pdf_err:
            import logging
            logging.getLogger("kai_document_parser").warning(f"pypdf extraction notice: {pdf_err}. Attempting raw stream fallback.")

        # Fallback to zlib & ascii extraction if pypdf produced empty output
        if not text_content:
            unreadable = True  # scraps of a damaged or scanned file: a warning in them counts, their silence does not
            extracted_chunks = []
            for stream_data in _pdf_streams(raw_bytes):
                try:
                    decompressed = zlib.decompressobj().decompress(stream_data, MAX_STREAM_OUTPUT_BYTES)
                    text_matches = re.findall(rb"\(([^\)]+)\)", decompressed)
                    if text_matches and len(extracted_chunks) < 600:
                        extracted_chunks.extend([t.decode("latin1", errors="ignore") for t in text_matches[:100]])
                except Exception:
                    pass

            ascii_matches = re.findall(rb"[a-zA-Z0-9\s.,;:'\"()\-@/]{4,}", raw_bytes)
            extracted_chunks.extend([m.decode("latin1", errors="ignore") for m in ascii_matches[:500]])
            text_content = " ".join(extracted_chunks[:600])
    else:
        text_content = ""
        unreadable = True  # a photo or scan: nobody has read it yet

    # Clinical screening
    clinical_flags = []
    contraindication_keywords = {
        "pregnancy": "Pregnancy noted - Gentle modifications for deep heat and breath retention.",
        "hypertension": "Elevated blood pressure mentioned - Emphasizing parasympathetic slow breathing and avoiding intense thermal shock.",
        "cardiac": "Cardiovascular history - Clearance noted for gentle restorative movement only.",
        "pacemaker": "Implanted pacemaker - Avoid electromagnetic/intense contrast thermal therapy; RN clearance required.",
        "blood thinner": "Anticoagulant / blood thinner use noted - Gentle bodywork & RN safety review required.",
        "warfarin": "Anticoagulant (Warfarin) noted - RN safety review and gentle bodywork modifications.",
        "eliquis": "Anticoagulant (Eliquis) noted - RN safety review and gentle bodywork modifications.",
        "surgery": "Recent surgical procedure - Gentle pacing and restorative props prioritized.",
        "asthma": "Respiratory sensitivity - Humid ocean air and eucalyptus mist prepared.",
        "celiac": "Celiac disease - Strict zero-cross-contamination gluten-free kitchen protocol.",
        "gluten": "Gluten sensitivity - 100% dedicated gluten-free meal prep coordinated with chef.",
        "dairy": "Dairy sensitivity - Coconut and almond plant elixirs prepared.",
        "seizure": "Neurological history - Gentle soothing sound baths with no rapid flashing lighting.",
        "anaphylaxis": "History of anaphylaxis - Emergency EpiPen protocol & strict allergen-free dining verified with RN.",
        "epipen": "Guest carries EpiPen - Allergen emergency action plan logged with on-site RN.",
        "peanut": "Severe nut allergy - Strictly allergen-free dining kitchen notified.",
        "tree nut": "Tree nut allergy - Strictly allergen-free dining kitchen notified.",
        "shellfish": "Shellfish allergy - Coastal catch menus customized with private chef.",
    }

    lower_text = text_content.lower()
    for kw, note in contraindication_keywords.items():
        if kw in lower_text:
            clinical_flags.append(note)

    # The keyword list above words the notes; these are the checks used on every guest record.
    if not clinical_flags:
        report = DeterministicClinicalEngine.evaluate(guest_name or "", "", {"health_notes": text_content})
        clinical_flags = [f.trigger for f in report.findings]
    if not clinical_flags and (triage_flags(text_content) or allergy_level(None, text_content)):
        clinical_flags = ["The text mentions a health condition or allergy. A nurse needs to read it."]

    # Travel detail extraction
    travel_details = []
    flight_matches = _flight_numbers(text_content)
    if flight_matches:
        travel_details.append(f"Detected flight itinerary: {', '.join(flight_matches)}")

    airport_matches = re.findall(r"\b(PVR|CZM|SJD|LIR|SJO|NAP|FCO|DPS|CUN|MBJ|PUJ)\b", text_content)
    if airport_matches:
        travel_details.append(f"Arrival airport detected: {', '.join(set(airport_matches))}")

    # Safety status. Only a readable file with nothing medical in it is cleared without a person reading it.
    if clinical_flags:
        safety_status = "ATTENTION_NEEDED"
        summary = f"{len(clinical_flags)} health note(s) found. A nurse needs to read this document."
    elif unreadable or not text_content.strip():
        safety_status = NEEDS_READING
        summary = "The text in this file could not be read (a photo, scan or damaged file). A person needs to open it."
    elif _MEDICAL_DOCUMENT.search(f"{filename} {text_content}".replace("_", " ")):
        safety_status = NEEDS_READING
        summary = "This looks like a medical document. No listed condition was recognised, so a nurse needs to read it."
    else:
        safety_status = "CLEARED"
        summary = "No health information was found in this document."

    return {
        "filename": filename,
        "file_type": ext.replace(".", "").upper() if ext else "FILE",
        "file_size_bytes": file_size,
        "extracted_summary": summary,
        "clinical_notes_found": clinical_flags,
        "travel_details_found": travel_details,
        "safety_clearance_status": safety_status
    }


def store_uploaded_document(
    db: Session,
    parsed_info: Dict[str, Any],
    guest_name: str = None,
    intake_id: str = None,
    admin: Optional[AdminPrincipal] = None,
) -> UploadedDocumentRecord:
    """
    Saves parsed document record in the database.
    """
    record = UploadedDocumentRecord(
        id=generate_uuid_str(),
        filename=parsed_info["filename"],
        file_type=parsed_info["file_type"],
        file_size_bytes=parsed_info["file_size_bytes"],
        associated_guest_name=guest_name,
        associated_intake_id=intake_id,
        extracted_summary=parsed_info["extracted_summary"],
        clinical_notes_found=parsed_info["clinical_notes_found"],
        travel_details_found=parsed_info["travel_details_found"],
        safety_clearance_status=parsed_info["safety_clearance_status"]
    )
    db.add(record)

    status = parsed_info["safety_clearance_status"]
    if status != "CLEARED":
        flag_summary = "; ".join(parsed_info.get("clinical_notes_found") or []) or "None recognised"
        db.add(ActionDraft(
            type="clinical_document_review",
            guest_name=guest_name or "Guest Document",
            content=(
                f"Document to read: {parsed_info['filename']}\n"
                f"Guest: {guest_name or 'not named'} | Status: {status}\n"
                f"Health notes found: {flag_summary}\n"
                f"Summary: {parsed_info['extracted_summary']}\n\n"
                f"Approving this records that you have read this document. It does not change the guest's medical clearance."
            ),
            status="pending_review",
            target_entity_type="uploaded_document_records",
            target_entity_id=record.id,
        ))
    if admin:
        record_audit(db, admin, "document.uploaded", "uploaded_document_records", record.id, {"file": record.filename, "status": status}, commit=False)
        if status != "CLEARED":
            record_clinical_access(db, admin, guest_name, "UPLOAD_DOCUMENT", f"Document {record.id}", intake_id)

    db.commit()
    db.refresh(record)
    return record
