import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.config import settings
from backend.sidecar.services.guest_safety import kitchen_notes

logger = logging.getLogger("kai_crm_client")


def _arrival_airport(db: Session, slug: Optional[str]) -> str:
    """The retreat's airport, also for the short names older inquiries use, such as "nosara". Empty when unknown."""
    from backend.database import RETREAT_AIRPORTS
    from backend.sidecar.services.cohort_capacity import find_cohort

    cohort = find_cohort(db, slug)
    if cohort and cohort.gateway_airport:
        return cohort.gateway_airport
    return next((code for known, code in RETREAT_AIRPORTS.items() if slug and known.startswith(slug.lower())), "")


class KaiTravelCRMClient:
    """
    KAI Native Travel CRM Client (Replacing 3rd-party SaaS) & Native Database Engine.
    Stores all client profiles, trips, itinerary blocks, and supplier registries directly
    in the local database (SQLite/PostgreSQL) ready for staff querying and automation.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES TO PRODUCTION EXTERNAL CHANNELS.
    """

    def __init__(self, api_key: str = None, api_url: str = None):
        self.api_key = None
        self.api_url = None

    def sync_intake_to_crm(
        self,
        intake_id: str,
        client_name: str,
        email: str,
        phone: str | None,
        sanctuary_slug: str | None,
        room_tier: str | None,
        clinical_profile: Dict[str, Any],
        consultation_thesis: Dict[str, Any] | None,
        flight_request: Dict[str, Any] | None = None,
        operator_name: str = "Kareena Islam",
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        """
        Synchronizes an approved intake natively into the local Travel CRM database:
        1. Creates or updates the native CRMClient contact record.
        2. Creates or updates the native CRMTrip itinerary and financial record.
        3. Applies operational tags only; clinical flags stay on the intake and never become CRM tags.
        4. Generates native portal deep-links for instant advisor access.

        With `db`, the guest and the trip join the caller's transaction, so both are saved with the intake or not at all.
        A failure is raised: an intake must never be marked as synced to a record that does not exist.
        """
        if db is None:
            from backend.database import SessionLocal

            with SessionLocal() as own:
                result = self.sync_intake_to_crm(
                    intake_id, client_name, email, phone, sanctuary_slug, room_tier, clinical_profile,
                    consultation_thesis, flight_request, operator_name, db=own,
                )
                own.commit()
                return result
        from backend.sidecar.models import CRMClient, CRMTrip
        from backend.sidecar.services.cohort_capacity import find_cohort, lock_cohort, refresh_spots, require_place
        from backend.sidecar.services.crm_ledger import refresh_client_totals

        clinical_profile = clinical_profile or {}
        thesis = consultation_thesis or {}
        slug = sanctuary_slug or "puerto-vallarta-2027"

        logger.info(f"Operator '{operator_name}' authorized native Travel CRM sync for intake: {intake_id}")

        # Standard tags for KAI Sanctuary Travel CRM
        tags = ["KAI_GUEST", "COHORT_2026_2027", "VIP_RETREAT", "BLUE_ZONE_DIET", "ORGANIC_NUTRITION"]
        if flight_request and flight_request.get("departure_airport"):
            tags.append("LIE_FLAT_AIR")


        tags = sorted(list(set(tags)))

        # Kitchens and hotels see the diet field, so only food and allergy details may go in it.
        diet = (clinical_profile.get("dietary_notes") or "").strip() or kitchen_notes(clinical_profile.get("health_notes"))

        clean_email = email.strip().lower()
        lock_cohort(db, slug)
        require_place(db, slug, clean_email, guest=client_name)

        # 1. UPSERT CRMClient in native database
        crm_client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()
        if not crm_client:
            contact_id = f"kai_cnt_{uuid.uuid4().hex[:12]}"
            contact_matching_status = "CREATED_NEW_CONTACT"
            crm_client = CRMClient(
                crm_contact_id=contact_id,
                full_name=client_name,
                email=clean_email,
                phone=phone,
                dietary_requirements=diet or None,
                health_notes=clinical_profile.get("health_notes"),
                movement_experience=clinical_profile.get("movement_experience", "all-levels"),
                intentions=clinical_profile.get("intentions"),
                tags=tags,
                passport_valid_6mo=True if "yes" in str(clinical_profile.get("passport_valid", "yes")).lower() else False,
                total_lifetime_spend=0.0,
                total_trips_count=0,
                source="WEBSITE_INTAKE"
            )
            db.add(crm_client)
        else:
            contact_id = crm_client.crm_contact_id
            contact_matching_status = "MATCHED_EXISTING_CONTACT"
            crm_client.full_name = client_name
            crm_client.phone = phone or crm_client.phone
            existing_tags = set(crm_client.tags or [])
            existing_tags.update(tags)
            crm_client.tags = sorted(list(existing_tags))
            if clinical_profile.get("health_notes"):
                crm_client.health_notes = clinical_profile.get("health_notes")
            if diet:
                crm_client.dietary_requirements = diet
            if clinical_profile.get("movement_experience"):
                crm_client.movement_experience = clinical_profile.get("movement_experience")
            if clinical_profile.get("intentions"):
                crm_client.intentions = clinical_profile.get("intentions")

        db.flush()

        # 2. Smart Flight block
        flight_block = None
        activities = list(thesis.get("itinerary_draft") or [])
        if flight_request and flight_request.get("departure_airport"):
            dep_code = flight_request["departure_airport"].upper()
            arr_code = _arrival_airport(db, sanctuary_slug)
            flight_block = {
                "type": "FLIGHT",
                "airline": flight_request.get("preferred_airline") or "",
                "flight_number": flight_request.get("flight_number") or "",
                "departure_airport": dep_code,
                "arrival_airport": arr_code,
                "cabin_class": flight_request.get("cabin_class") or "not chosen yet",
                "smart_tracking": "PENDING_TICKET_NUMBER",
                "live_status": "AWAITING_FLIGHT_DETAILS",
                "meet_and_greet": "Airport pickup to be arranged"
            }
            activities.insert(0, {
                "type": "FLIGHT",
                "day": 1,
                "title": f"Flight {flight_block['departure_airport']} to {flight_block['arrival_airport']}" + (f" with {flight_block['airline']}" if flight_block["airline"] else ""),
                "description": f"Cabin: {flight_block['cabin_class']}"
            })

        # 3. UPSERT CRMTrip in native database
        sanctuary_title = (sanctuary_slug or "puerto-vallarta-2027").replace("-", " ").title()
        trip_id = f"kai_trp_{uuid.uuid4().hex[:12]}"
        cohort = find_cohort(db, slug)
        dates_label = (cohort.dates if cohort else None) or "Dates to be confirmed"
        trip_title = cohort.title if cohort else f"KAI Retreat: {sanctuary_title}"

        crm_trip = CRMTrip(
            crm_trip_id=trip_id,
            client_id=crm_client.id,
            client_name=client_name,
            client_email=clean_email,
            sanctuary_slug=sanctuary_slug or "puerto-vallarta-2027",
            title=trip_title,
            dates=dates_label,
            room_tier=room_tier or "Private Luxury Suite",
            status="PROPOSED_ITINERARY",
            total_investment=4850.0,
            deposit_amount=1455.0,
            deposit_status="PENDING_CLIENT_AUTHORIZATION",
            final_balance=3395.0,
            final_balance_status="SCHEDULED",
            smart_flight=flight_block,
            clinical_thesis=consultation_thesis,
            suggested_plan=thesis.get("llm_suggested_plan"),
            itinerary_blocks=activities,
            proposal_url=f"/my-retreat?ref={trip_id}",
            deep_link=f"/portal?tab=crm&trip_id={trip_id}",
            created_by=operator_name
        )
        db.add(crm_trip)
        refresh_client_totals(db, crm_client)
        refresh_spots(db, slug)
        db.flush()

        # Build payload responses compatible with both frontend and downstream automations
        contact_payload = {
            "id": contact_id,
            "full_name": client_name,
            "email": clean_email,
            "phone": phone,
            "matching_status": contact_matching_status,
            "tags": tags,
            "custom_fields": {
                "clinical_notes": clinical_profile.get("health_notes", ""),
                "movement_experience": clinical_profile.get("movement_experience", ""),
                "intentions": clinical_profile.get("intentions", ""),
                "host_partner": settings.HOST_AGENCY_NAME,
                "host_status": settings.HOST_AGENCY_STATUS,
                "intake_ref": intake_id
            }
        }

        # Native deep links into KAI Portal
        trip_url = f"/portal?tab=crm&trip_id={trip_id}"
        payments_url = f"/portal?tab=crm&section=payments&trip_id={trip_id}"
        contact_url = f"/portal?tab=crm&contact_id={contact_id}"
        proposal_url = f"/portal?tab=crm&section=proposal&trip_id={trip_id}"

        trip_payload = {
            "id": trip_id,
            "title": trip_title,
            "contact_id": contact_id,
            "room_tier": room_tier or "Private Luxury Suite",
            "capacity_limit": 14,
            "status": "PROPOSED_ITINERARY",
            "created_by": operator_name,
            "deep_links": {
                "trip_url": trip_url,
                "payments_url": payments_url,
                "contact_url": contact_url,
                "proposal_url": proposal_url,
            },
            "payment_authorization": {
                "status": "PENDING_CLIENT_AUTHORIZATION",
                "managed_by": "KAI_NATIVE_CRM",
                "description": "Deposit and payments are recorded in the CRM.",
            },
            "smart_flights": [flight_block] if flight_block else [],
            "activities": activities
        }

        logger.info(f"Successfully synchronized native Travel CRM database: Trip={trip_id}, Contact={contact_id}")

        return {
            "success": True,
            "crm_contact_id": contact_id,
            "crm_trip_id": trip_id,
            "applied_tags": tags,
            "contact_matching_status": contact_matching_status,
            "deep_links": {
                "trip_url": trip_url,
                "payments_url": payments_url,
                "contact_url": contact_url,
                "proposal_url": proposal_url,
            },
            "payment_auth_status": "PENDING_CLIENT_AUTHORIZATION",
            "contact_payload": contact_payload,
            "trip_payload": trip_payload,
            "synced_at": datetime.now(timezone.utc).isoformat(),
            "operator_authorized": operator_name
        }

    def sync_supplier_to_crm(
        self,
        name: str,
        category: str,
        sanctuary_slug: str,
        contact_name: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        website: str | None = None,
        commission_rate: float = 10.0,
        commission_type: str = "PERCENTAGE",
        payment_terms: str = "KAI Native Card Authorization",
        lead_time_days: int = 7,
        preferred_tier: str = "PREFERRED_PARTNER",
        service_description: str = "",
        clinical_relevance: str | None = None,
        operator_name: str = "Kareena Islam",
        *,
        db: Session,
    ) -> Dict[str, Any]:
        """
        Creates or updates one supplier in the caller's transaction, and returns it as `record`.
        A supplier already in the registry keeps its code and link.
        """
        from backend.sidecar.models import VendorSupplierRecord

        logger.info(f"Operator '{operator_name}' authorized native Supplier Registry sync for: {name} ({category})")
        values = {
            "category": category,
            "sanctuary_slug": sanctuary_slug,
            "contact_name": contact_name,
            "email": email,
            "phone": phone,
            "website": website,
            "commission_rate": commission_rate,
            "commission_type": commission_type,
            "payment_terms": payment_terms,
            "lead_time_days": lead_time_days,
            "preferred_tier": preferred_tier,
            "service_description": service_description,
            "clinical_relevance": clinical_relevance,
            "status": "ACTIVE",
        }
        record = db.query(VendorSupplierRecord).filter(
            VendorSupplierRecord.name == name, VendorSupplierRecord.status != "SAMPLE"
        ).order_by(VendorSupplierRecord.created_at).first()
        if record is None:
            record = VendorSupplierRecord(name=name, **values)
            db.add(record)
        else:
            for field, value in values.items():
                if value is not None:  # a detail left out of this sync is not a request to erase it
                    setattr(record, field, value)
        record.supplier_code = record.supplier_code or f"kai_sup_{uuid.uuid4().hex[:12]}"
        record.dossier_url = record.dossier_url or f"/portal/vendors?supplier_id={record.supplier_code}"
        record.last_synced_at = datetime.now(timezone.utc)
        db.flush()
        kai_sup_id, deep_link = record.supplier_code, record.dossier_url

        supplier_payload = {
            "id": kai_sup_id,
            "name": name,
            "category": category,
            "sanctuary": sanctuary_slug,
            "contact": {
                "name": contact_name,
                "email": email,
                "phone": phone,
                "website": website
            },
            "commission": {
                "rate": commission_rate,
                "type": commission_type,
                "rule_status": "ACTIVE_AGENCY_RULE"
            },
            "payout": {
                "terms": payment_terms,
                "lead_time_days": lead_time_days
            },
            "status": "PREFERRED_SUPPLIER" if preferred_tier == "PREFERRED_PARTNER" else "ACTIVE",
            "notes": {
                "service_description": service_description,
                "clinical_somatic_relevance": clinical_relevance,
                "authorized_by": operator_name
            }
        }

        return {
            "success": True,
            "record": record,
            "supplier_code": kai_sup_id,
            "dossier_url": deep_link,
            "supplier_payload": supplier_payload,
            "synced_at": datetime.now(timezone.utc).isoformat(),
            "operator_authorized": operator_name
        }


kai_crm_client = KaiTravelCRMClient()

crm_client = kai_crm_client
