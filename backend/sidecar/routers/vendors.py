import logging
from typing import List, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.sidecar.schemas import (
    VendorSupplierCreateRequest,
    VendorSupplierUpdateRequest,
    VendorSupplierResponse
)
from backend.sidecar.services.vendor_service import (
    list_vendors,
    get_vendor,
    create_vendor,
    update_vendor,
    delete_vendor,
    invalidate_vendor_cache
)
from backend.sidecar.services.crm_client import crm_client

logger = logging.getLogger("kai_vendors_router")

router = APIRouter(prefix="/vendors", tags=["Sanctuary Preferred Suppliers"])


@router.get("", response_model=List[VendorSupplierResponse])
def get_vendors(
    sanctuary_slug: Optional[str] = Query(None, description="Sanctuary slug filter (nosara, amalfi, bali, riviera-maya, all)"),
    category: Optional[str] = Query(None, description="Category filter (e.g. TRANSPORTATION_CHAUFFEUR, ORGANIC_CATERING)"),
    db: Session = Depends(get_db)
):
    """
    Retrieves preferred retreat suppliers aligned with KAI Sanctuary CRM.
    Uses tiered caching (in-memory TTL cache + SQLite dual-storage persistence).
    """
    return list_vendors(db=db, sanctuary_slug=sanctuary_slug, category=category)


@router.get("/{vendor_id}", response_model=VendorSupplierResponse)
def get_single_vendor(
    vendor_id: str,
    db: Session = Depends(get_db)
):
    """
    Retrieves a single vendor supplier record.
    """
    vendor = get_vendor(db, vendor_id)
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor supplier record not found.")
    return vendor


@router.post("", response_model=VendorSupplierResponse)
def add_vendor(
    req: VendorSupplierCreateRequest,
    db: Session = Depends(get_db)
):
    """
    Registers a new vendor/supplier in SQLite local storage AND commits to Sanctuary CRM Registry.
    """
    try:
        new_vendor = create_vendor(db=db, data=req.model_dump())
        return new_vendor
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))
    except Exception as e:
        logger.error(f"Error creating vendor: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to register supplier: {str(e)}")


@router.put("/{vendor_id}", response_model=VendorSupplierResponse)
def modify_vendor(
    vendor_id: str,
    req: VendorSupplierUpdateRequest,
    db: Session = Depends(get_db)
):
    """
    Updates vendor details, contract terms, or commission rates.
    """
    try:
        updated = update_vendor(db=db, vendor_id=vendor_id, data=req.model_dump(exclude_unset=True))
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))
    if not updated:
        raise HTTPException(status_code=404, detail="Vendor supplier record not found.")
    return updated


@router.delete("/{vendor_id}")
def remove_vendor(
    vendor_id: str,
    db: Session = Depends(get_db)
):
    """
    Archives a vendor supplier record.
    """
    success = delete_vendor(db=db, vendor_id=vendor_id)
    if not success:
        raise HTTPException(status_code=404, detail="Vendor supplier record not found.")
    return {"success": True, "vendor_id": vendor_id, "status": "INACTIVE"}


@router.post("/{vendor_id}/sync-crm", response_model=VendorSupplierResponse)
def force_sync_vendor_to_crm(
    vendor_id: str,
    db: Session = Depends(get_db)
):
    """
    Forces an explicit re-verification of a supplier with Sanctuary CRM,
    re-generating deep links and updating last_synced_at.
    """
    vendor = get_vendor(db, vendor_id)
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor supplier record not found.")

    sync_res = crm_client.sync_supplier_to_crm(
        name=vendor.name,
        category=vendor.category,
        sanctuary_slug=vendor.sanctuary_slug,
        contact_name=vendor.contact_name,
        email=vendor.email,
        phone=vendor.phone,
        website=vendor.website,
        commission_rate=vendor.commission_rate,
        commission_type=vendor.commission_type,
        payment_terms=vendor.payment_terms,
        lead_time_days=vendor.lead_time_days,
        preferred_tier=vendor.preferred_tier,
        service_description=vendor.service_description,
        clinical_relevance=vendor.clinical_relevance,
        operator_name="Kareena Islam",
        db=db,
    )

    vendor.supplier_code = vendor.supplier_code or sync_res["supplier_code"]
    vendor.dossier_url = vendor.dossier_url or sync_res["dossier_url"]
    vendor.status = "ACTIVE"
    vendor.last_synced_at = datetime.now(timezone.utc)
    vendor.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(vendor)
    invalidate_vendor_cache()

    return vendor
