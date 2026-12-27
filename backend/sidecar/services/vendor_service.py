import time
import logging
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from backend.sidecar.models import VendorSupplierRecord
from backend.sidecar.services.crm_client import crm_client

logger = logging.getLogger("kai_vendor_service")

# -----------------------------------------------------------------------------
# Tier 1: In-Memory TTL Cache (10-minute TTL)
# -----------------------------------------------------------------------------
_VENDOR_CACHE: Dict[str, Any] = {}
_VENDOR_CACHE_TIMESTAMP: float = 0
CACHE_TTL_SECONDS = 600  # 10 minutes


def invalidate_vendor_cache():
    """Invalidate in-memory vendor cache upon write/update."""
    global _VENDOR_CACHE_TIMESTAMP
    _VENDOR_CACHE.clear()
    _VENDOR_CACHE_TIMESTAMP = 0
    logger.debug("Vendor in-memory cache invalidated.")


def list_vendors(
    db: Session,
    sanctuary_slug: Optional[str] = None,
    category: Optional[str] = None
) -> List[VendorSupplierRecord]:
    """
    Retrieves vendors using tiered caching:
    Checks in-memory cache first; falls back to SQLite dual-storage persistent cache.
    """
    global _VENDOR_CACHE_TIMESTAMP

    cache_key = f"{sanctuary_slug or 'all'}:{category or 'all'}"
    now = time.time()

    if now - _VENDOR_CACHE_TIMESTAMP < CACHE_TTL_SECONDS and cache_key in _VENDOR_CACHE:
        logger.debug(f"Returning {len(_VENDOR_CACHE[cache_key])} vendors from in-memory cache ({cache_key})")
        return _VENDOR_CACHE[cache_key]

    query = db.query(VendorSupplierRecord).filter(VendorSupplierRecord.status == "ACTIVE")
    if sanctuary_slug and sanctuary_slug.lower() != "all":
        query = query.filter(
            (VendorSupplierRecord.sanctuary_slug == sanctuary_slug.lower()) |
            (VendorSupplierRecord.sanctuary_slug == "all")
        )
    if category and category.upper() != "ALL":
        query = query.filter(VendorSupplierRecord.category == category.upper())

    results = query.order_by(VendorSupplierRecord.preferred_tier.asc(), VendorSupplierRecord.name.asc()).all()

    # Update cache
    _VENDOR_CACHE[cache_key] = results
    _VENDOR_CACHE_TIMESTAMP = now
    return results


def get_vendor(db: Session, vendor_id: str) -> Optional[VendorSupplierRecord]:
    """Fetch single vendor by UUID."""
    return db.query(VendorSupplierRecord).filter(VendorSupplierRecord.id == vendor_id).first()


import math
import re


def _clean_vendor_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


def _validate_and_clean_vendor_data(data: Dict[str, Any], partial: bool = False) -> Dict[str, Any]:
    cleaned = dict(data)
    if "name" in cleaned and cleaned["name"] is not None:
        cleaned["name"] = _clean_vendor_text(cleaned["name"])
        if not cleaned["name"]:
            raise ValueError("Vendor name cannot be blank.")
    elif not partial:
        raise ValueError("Vendor name is required.")

    if "category" in cleaned and cleaned["category"] is not None:
        cleaned["category"] = _clean_vendor_text(cleaned["category"]).upper()
    if "sanctuary_slug" in cleaned and cleaned["sanctuary_slug"] is not None:
        cleaned["sanctuary_slug"] = _clean_vendor_text(cleaned["sanctuary_slug"]).lower() or "all"
    if "email" in cleaned and cleaned["email"] is not None:
        cleaned["email"] = _clean_vendor_text(cleaned["email"]).lower() or None
    for text_key in ("contact_name", "phone", "payment_terms", "service_description", "clinical_relevance"):
        if text_key in cleaned and cleaned[text_key] is not None:
            cleaned[text_key] = _clean_vendor_text(cleaned[text_key])

    if "website" in cleaned and cleaned["website"] is not None:
        site = _clean_vendor_text(cleaned["website"])
        if site:
            low = site.lower()
            if low.startswith(("javascript:", "data:", "vbscript:")) or not low.startswith(("http://", "https://")):
                raise ValueError("Vendor website must be a valid http:// or https:// URL.")
            cleaned["website"] = site
        else:
            cleaned["website"] = None

    if "booking_url_or_code" in cleaned and cleaned["booking_url_or_code"] is not None:
        burl = _clean_vendor_text(cleaned["booking_url_or_code"])
        if burl and burl.lower().startswith(("javascript:", "data:", "vbscript:")):
            raise ValueError("Invalid booking URL scheme.")
        cleaned["booking_url_or_code"] = burl or None

    if "commission_rate" in cleaned and cleaned["commission_rate"] is not None:
        rate = float(cleaned["commission_rate"])
        if not math.isfinite(rate) or rate < 0.0 or rate > 100.0:
            raise ValueError("commission_rate must be between 0 and 100.")
        cleaned["commission_rate"] = round(rate, 2)

    if "lead_time_days" in cleaned and cleaned["lead_time_days"] is not None:
        ltd = int(cleaned["lead_time_days"])
        if ltd < 0 or ltd > 365:
            raise ValueError("lead_time_days must be between 0 and 365.")
        cleaned["lead_time_days"] = ltd

    return cleaned


def create_vendor(db: Session, data: Dict[str, Any]) -> VendorSupplierRecord:
    """
    Creates vendor in SQLite local persistent storage AND syncs to KAI Sanctuary CRM Registry.
    """
    data = _validate_and_clean_vendor_data(data, partial=False)
    name = data["name"]
    category = data["category"]
    sanctuary_slug = data.get("sanctuary_slug", "all").lower()

    # One row per supplier: a name already in the registry is updated.
    sync_res = crm_client.sync_supplier_to_crm(
        name=name,
        category=category,
        sanctuary_slug=sanctuary_slug,
        contact_name=data.get("contact_name"),
        email=data.get("email"),
        phone=data.get("phone"),
        website=data.get("website"),
        commission_rate=data.get("commission_rate", 10.0),
        commission_type=data.get("commission_type", "PERCENTAGE"),
        payment_terms=data.get("payment_terms", "Direct Client Card Authorization"),
        lead_time_days=data.get("lead_time_days", 7),
        preferred_tier=data.get("preferred_tier", "PREFERRED_PARTNER"),
        service_description=data["service_description"],
        clinical_relevance=data.get("clinical_relevance"),
        operator_name="Kareena Islam",
        db=db,
    )

    rec = sync_res["record"]
    if data.get("booking_url_or_code"):
        rec.booking_url_or_code = data["booking_url_or_code"]
    db.commit()
    db.refresh(rec)
    invalidate_vendor_cache()
    return rec


def update_vendor(db: Session, vendor_id: str, data: Dict[str, Any]) -> Optional[VendorSupplierRecord]:
    """Updates vendor record and invalidates cache."""
    rec = get_vendor(db, vendor_id)
    if not rec:
        return None

    cleaned = _validate_and_clean_vendor_data(data, partial=True)
    for k, v in cleaned.items():
        if hasattr(rec, k) and v is not None:
            setattr(rec, k, v)

    rec.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(rec)
    invalidate_vendor_cache()
    return rec


def delete_vendor(db: Session, vendor_id: str) -> bool:
    """Soft-deletes/archives vendor."""
    rec = get_vendor(db, vendor_id)
    if not rec:
        return False
    rec.status = "INACTIVE"
    rec.updated_at = datetime.now(timezone.utc)
    db.commit()
    invalidate_vendor_cache()
    return True
