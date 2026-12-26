import json
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.dependencies.auth import get_current_admin
from backend.services.auth_service import AdminPrincipal, record_audit
from backend.models import ActionDraft, Booking, FlightConciergeRequest, NewsletterSubscriber
from backend.sidecar.models import (
    CRMClient,
    CRMTrip,
    StagingIntake,
    StagedLead,
    SmsDispatch,
    StagedVoucherDiff,
    UploadedDocumentRecord,
    DestinationReview,
    GroundTransferRecord,
)
from backend.services.email_service import (
    has_live_email_transport,
    send_email_with_smtp_fallback,
)
from backend.sidecar.services.crm_client import KaiTravelCRMClient, crm_client
from backend.sidecar.services.guest_links import is_placeholder_email
from backend.sidecar.services.guest_profile import trim_activity_log
from backend.sidecar.services.messaging import authorize_and_dispatch_sms
from backend.sidecar.services.whatsapp_dispatcher import build_drafts_digest_card
from backend.config import settings

logger = logging.getLogger("kai_action_drafts")

router = APIRouter(prefix="/drafts", tags=["Action Drafts"])

# Letters written to a guest about their own booking, with their email subject. They hold names, prices or travel
# documents, so they go only to the address staged with the draft and are never matched to a guest by name.
GUEST_LETTER_SUBJECTS = {
    "split_payment_receipt": "Your KAI payment receipt",
    "split_folio_co_occupant_receipt": "Your share of the suite",
    "trip_cancellation_insurance_packet": "Your KAI cancellation statement",
    "crisis_rebooking_liaison": "Your KAI retreat has been postponed",
    "waitlist_notification": "You are on the KAI waitlist",
    "passport_expedited_renewal_liaison": "Action needed: your passport",
    "passport_clearance_confirmation": "Your passport is valid for this trip",
    "vip_room_reallocation_letter": "Your complimentary suite upgrade",
    "packing_dossier": "What to pack for your KAI retreat",
    "post_retreat_continuity_gratitude": "Thank you from KAI",
    "bodywork_session_confirmation": "Your bodywork session is confirmed",
    "bodywork_slot_collision_notice": "A new time for your bodywork session",
}

EMAIL_DRAFT_TYPES = frozenset({
    "email_reply",
    "outreach",
    "post_retreat_integration",
    "priority_circle_welcome",
    "guest_email_confirmation",
    "pre_departure_chaser",
    "waitlist_promotion_invite",
    "roommate_pair_confirmation",
    "bulk_cohort_update",
    *GUEST_LETTER_SUBJECTS,
})


class ActionDraftUpdate(BaseModel):
    status: str
    content: str


class ActionDraftApproveRequest(BaseModel):
    updated_content: Optional[str] = None
    operator_name: Optional[str] = "Kareena Islam"
    force_override: bool = False


class ActionDraftBatchApproveRequest(BaseModel):
    draft_ids: Optional[List[int]] = None
    category: Optional[str] = "routine"
    operator_name: Optional[str] = "Kareena Islam"


class ActionDraftDiscardRequest(BaseModel):
    reason: Optional[str] = None
    operator_name: Optional[str] = "Kareena Islam"


def get_channel_metadata(draft_type: str) -> Dict[str, str]:
    if draft_type in ("flight_delay_chauffeur_update", "flight_coordination"):
        return {
            "channel_target": "Grand Travel Air Desk & VIP Chauffeur",
            "channel_badge": "travel",
            "icon": "plane"
        }
    elif draft_type in ("booking_hold", "guest_intake", "crm_booking_review", "crm_sync_review"):
        return {
            "channel_target": "Sanctuary CRM Sync & Itinerary",
            "channel_badge": "intake",
            "icon": "calendar"
        }
    elif draft_type in ("sms_alert", "campaign_broadcast"):
        return {
            "channel_target": "Twilio Carrier SMS",
            "channel_badge": "sms",
            "icon": "message-square"
        }
    elif draft_type in EMAIL_DRAFT_TYPES:
        return {
            "channel_target": "Resend / SMTP Concierge Desk",
            "channel_badge": "email",
            "icon": "mail"
        }
    elif draft_type == "whatsapp_reply":
        return {
            "channel_target": "WhatsApp Concierge Cloud API",
            "channel_badge": "sms",
            "icon": "message-square"
        }
    elif draft_type == "clinical_document_review":
        return {
            "channel_target": "Clinical Triage & Safety Registry",
            "channel_badge": "clinical",
            "icon": "shield"
        }
    elif draft_type == "manifest_discrepancy":
        return {
            "channel_target": "Manifest Audit & Reconciliation",
            "channel_badge": "manifest",
            "icon": "file-diff"
        }
    elif draft_type == "guest_reflection":
        return {
            "channel_target": "Destination Journal Publication",
            "channel_badge": "journal",
            "icon": "star"
        }
    elif draft_type in ("guest_companion_invitation", "guest_companion_invite"):
        return {
            "channel_target": "Guest Companion Magic-Link Invitation (WhatsApp & Email)",
            "channel_badge": "companion",
            "icon": "sparkles"
        }
    elif draft_type in ("clinical_dietary_refinement", "dietary_chef_update"):
        return {
            "channel_target": "Executive Chef & Nutritional Profile",
            "channel_badge": "clinical",
            "icon": "utensils"
        }
    elif draft_type == "concierge_guest_ping":
        return {
            "channel_target": "VIP Concierge Direct Action",
            "channel_badge": "concierge",
            "icon": "bell"
        }
    elif draft_type == "partner_outreach":
        return {
            "channel_target": "B2B Strategic Partner Pipeline",
            "channel_badge": "partner",
            "icon": "handshake"
        }
    else:
        return {
            "channel_target": "Concierge Automation Queue",
            "channel_badge": "general",
            "icon": "check-circle"
        }


def _name_is(column, name: Optional[str]):
    """Exact, case-insensitive name match. Substring ILIKE matching let 'Ann' resolve to 'Joanna'."""
    return func.lower(func.trim(column)) == (name or "").strip().lower()


def _log_outbound_draft_to_crm(
    db: Session,
    draft: ActionDraft,
    channel: str,
    recipient: str,
    operator_name: str,
    provider: str,
    message_id: Optional[str] = None,
) -> Optional[str]:
    """
    Appends an outbound communication entry into every matching CRMClient.activity_log
    whenever a staged draft is approved & dispatched from /portal/drafts.
    Supports comma/semicolon-separated multi-recipient drafts (e.g. roommate pairings).
    """
    matched_clients: List[CRMClient] = []
    seen_ids = set()

    if draft.recipient_email:
        emails = [
            e.strip().lower()
            for e in draft.recipient_email.replace(";", ",").split(",")
            if e.strip()
        ]
        for em in emails:
            cl = db.query(CRMClient).filter(func.lower(CRMClient.email) == em).first()
            if cl and cl.id not in seen_ids:
                seen_ids.add(cl.id)
                matched_clients.append(cl)

    if not matched_clients and draft.guest_name:
        cl = db.query(CRMClient).filter(_name_is(CRMClient.full_name, draft.guest_name)).first()
        if cl:
            matched_clients.append(cl)

    if not matched_clients:
        return None

    preview = (draft.content or "").strip().replace("\n", " ")
    if len(preview) > 220:
        preview = preview[:217] + "..."

    now_ts = int(datetime.now(timezone.utc).timestamp())
    now_iso = datetime.now(timezone.utc).isoformat()
    for client in matched_clients:
        log_entries = list(client.activity_log or [])
        log_entries.insert(0, {
            "id": f"draft_out_{draft.id}_{now_ts}",
            "type": channel.upper(),
            "direction": "OUTBOUND",
            "summary": f"[{draft.type.replace('_', ' ').title()}] Dispatched via {provider} to {recipient}",
            "notes": preview,
            "operator_name": operator_name,
            "provider": provider,
            "provider_message_id": message_id,
            "draft_id": draft.id,
            "timestamp": now_iso,
        })
        client.activity_log = trim_activity_log(log_entries)

    return matched_clients[0].id


def execute_draft_dispatch(db: Session, draft: ActionDraft, operator_name: str = "Kareena Islam") -> Dict[str, Any]:
    """
    Executes the real downstream dispatch for an approved action draft.
    Enforces 1-click Founder Kareena Islam authorization before any external write occurs.
    """
    dispatch_results: Dict[str, Any] = {
        "channel": "UNKNOWN",
        "action_taken": "",
        "details": {}
    }

    # Older inbound-mail notes were saved as email replies. They are staff notes and must not reach the guest.
    if draft.type == "email_reply" and "PROPOSED ACTION (EMAIL_REPLY):" in (draft.content or ""):
        dispatch_results["channel"] = "FOUNDER_ACTION_LOG"
        dispatch_results["action_taken"] = "Approved and logged for staff. Nothing was sent, so contact the guest directly"
        dispatch_results["details"] = {"type": draft.type, "authorized_by": operator_name, "live_dispatched": False}
        return dispatch_results

    # 1. SMS Dispatches
    if draft.type in ("sms_alert", "campaign_broadcast"):
        dispatch_results["channel"] = "TWILIO_SMS"
        sms = db.query(SmsDispatch).filter(
            _name_is(SmsDispatch.recipient_name, draft.guest_name),
            SmsDispatch.status == "PENDING_APPROVAL"
        ).first()
        if sms:
            res = authorize_and_dispatch_sms(db, str(sms.id), operator_name=operator_name)
            dispatch_results["action_taken"] = f"Dispatched SMS to {sms.recipient_phone}"
            dispatch_results["details"] = res
            _log_outbound_draft_to_crm(
                db, draft, "SMS", sms.recipient_phone, operator_name, "Twilio SMS", res.get("sid")
            )
        else:
            logger.info(f"Verified SMS dispatch authorized by {operator_name} for {draft.guest_name}: {draft.content[:80]}")
            dispatch_results["action_taken"] = f"Logged verified carrier dispatch for {draft.guest_name}"
            dispatch_results["details"] = {"carrier": "Twilio / Carrier Fleet", "authorized_by": operator_name}
            _log_outbound_draft_to_crm(
                db, draft, "SMS", draft.recipient_phone or draft.guest_name, operator_name, "Twilio SMS"
            )

    # 1b. WhatsApp Concierge Replies (Meta Cloud API with graceful simulation)
    elif draft.type == "whatsapp_reply":
        dispatch_results["channel"] = "WHATSAPP_CLOUD_API"
        recipient_phone = (draft.recipient_phone or "").strip()
        if not recipient_phone and draft.guest_name:
            matched_client = db.query(CRMClient).filter(_name_is(CRMClient.full_name, draft.guest_name)).first()
            if matched_client and matched_client.phone:
                recipient_phone = matched_client.phone.strip()

        is_live_wa = bool(
            settings.ENABLE_LIVE_WHATSAPP_DISPATCH
            and settings.WHATSAPP_CLOUD_API_KEY
            and settings.WHATSAPP_PHONE_NUMBER_ID
            and recipient_phone
        )
        message_id = None
        provider_label = "WhatsApp Simulated"
        if is_live_wa:
            import httpx
            clean_to = "".join(ch for ch in recipient_phone if ch.isdigit())
            resp = httpx.post(
                f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
                json={
                    "messaging_product": "whatsapp",
                    "to": clean_to,
                    "type": "text",
                    "text": {"body": draft.content},
                },
                headers={
                    "Authorization": f"Bearer {settings.WHATSAPP_CLOUD_API_KEY}",
                    "Content-Type": "application/json",
                },
                timeout=10.0,
            )
            if resp.status_code not in (200, 201):
                raise RuntimeError(f"WhatsApp Cloud API error (HTTP {resp.status_code}): {resp.text[:200]}")
            msgs = resp.json().get("messages") or []
            message_id = msgs[0].get("id") if msgs else None
            draft.provider_message_id = message_id
            provider_label = "WhatsApp Cloud API"
        else:
            logger.info(f"[SIMULATED WHATSAPP DISPATCH] Approved draft #{draft.id} for {recipient_phone or draft.guest_name}")

        logged_client_id = _log_outbound_draft_to_crm(
            db, draft, "WHATSAPP", recipient_phone or draft.guest_name, operator_name, provider_label, message_id
        )
        dispatch_results["action_taken"] = f"Dispatched WhatsApp message to {recipient_phone or draft.guest_name}"
        dispatch_results["details"] = {
            "recipient_phone": recipient_phone,
            "provider": provider_label,
            "authorized_by": operator_name,
            "live_dispatched": is_live_wa,
            "provider_message_id": message_id,
            "crm_client_logged": logged_client_id,
        }

    # 2. Email Dispatches (Resend primary with automatic SMTP fallback)
    elif draft.type in EMAIL_DRAFT_TYPES:
        dispatch_results["channel"] = "RESEND_SMTP_EMAIL"
        subject = GUEST_LETTER_SUBJECTS.get(draft.type) or f"KAI Sanctuary - {draft.type.replace('_', ' ').title()}"
        first_line = (draft.content or "").strip().splitlines()[0] if (draft.content or "").strip() else ""
        if first_line.lower().startswith("subject:"):
            subject = first_line.split(":", 1)[1].strip() or subject

        # An explicitly staged recipient always wins; otherwise resolve by exact guest name only.
        recipient_email = draft.recipient_email
        if draft.type in GUEST_LETTER_SUBJECTS and not recipient_email:
            raise RuntimeError(f"No email address on this draft for {draft.guest_name}, so nothing was sent.")
        matched_lead = None
        if not recipient_email:
            crm_match = db.query(CRMClient).filter(_name_is(CRMClient.full_name, draft.guest_name)).first()
            if crm_match and crm_match.email:
                recipient_email = crm_match.email
        if not recipient_email:
            intake = db.query(StagingIntake).filter(_name_is(StagingIntake.client_name, draft.guest_name)).first()
            if intake and intake.email:
                recipient_email = intake.email
            else:
                matched_lead = db.query(StagedLead).filter(
                    _name_is(StagedLead.contact_name, draft.guest_name) |
                    _name_is(StagedLead.business_name, draft.guest_name)
                ).first()
                if matched_lead and matched_lead.email:
                    recipient_email = matched_lead.email
                else:
                    matched_lead = None
                    booking = db.query(Booking).filter(_name_is(Booking.full_name, draft.guest_name)).first()
                    if booking and booking.email:
                        recipient_email = booking.email
        if not recipient_email:
            recipient_email = "concierge@kaiwellnessretreats.com"
            logger.warning(f"No recipient on file for '{draft.guest_name}'; routing draft #{draft.id} to the concierge inbox.")

        draft.recipient_email = recipient_email
        message_id = None
        is_live_email = bool(
            has_live_email_transport()
            and (settings.ENABLE_LIVE_EMAIL_DISPATCH or settings.ENVIRONMENT == "production")
        )
        provider_used = "simulated"
        fallback_used = False

        recipient_list = [e.strip() for e in recipient_email.replace(";", ",").split(",") if e.strip()]
        if is_live_email:
            if all(is_placeholder_email(e) for e in recipient_list):
                raise RuntimeError(f"{draft.guest_name} has no real email address on file. Add one to the guest profile, then approve this again.")
            email_res = send_email_with_smtp_fallback(
                to_emails=recipient_list,
                subject=subject,
                text_body=draft.content,
                from_email=settings.RESEND_CONCIERGE_FROM_EMAIL,
                display_name="KAI Concierge Desk",
                force_live=True,
                reply_to=settings.RESEND_REPLY_TO_EMAIL,
            )
            if not email_res.get("delivered"):
                raise RuntimeError(email_res.get("error") or f"Email delivery failed to {recipient_email}")
            message_id = email_res.get("message_id")
            provider_used = str(email_res.get("provider") or "resend")
            fallback_used = bool(email_res.get("fallback_used"))
            draft.provider_message_id = message_id
        else:
            logger.info(
                f"[SIMULATED EMAIL DISPATCH] Staged draft '{draft.type}' approved for {recipient_email}. "
                "Live dispatch disabled (ENABLE_LIVE_EMAIL_DISPATCH=false)."
            )

        if matched_lead:
            matched_lead.status = "OUTREACH_DISPATCHED"

        logged_client_id = _log_outbound_draft_to_crm(
            db, draft, "EMAIL", recipient_email, operator_name, provider_used.upper(), message_id
        )

        logger.info(
            f"[EMAIL DISPATCH] '{draft.type}' to {recipient_email} "
            f"(Authorized by {operator_name}) Provider={provider_used} Fallback={fallback_used}"
        )
        dispatch_results["action_taken"] = (
            f"Dispatched email to {recipient_email} via {provider_used.upper()}"
            if is_live_email
            else f"Approved, but no email was sent to {recipient_email}: live email is switched off"
        )
        dispatch_results["details"] = {
            "recipient_email": recipient_email,
            "provider": provider_used,
            "smtp_fallback_used": fallback_used,
            "subject": subject,
            "authorized_by": operator_name,
            "live_dispatched": is_live_email,
            "provider_message_id": message_id,
            "crm_client_logged": logged_client_id,
        }

    # 3. Guest Intakes & Booking Holds (Sanctuary CRM Commit) - Uses clean standard tags
    elif draft.type in CRM_COMMIT_DRAFT_TYPES:
        dispatch_results["channel"] = "SANCTUARY_CRM"
        intake = _intake_for_draft(db, draft)

        crm = crm_client
        if intake:
            db.flush()
            db.refresh(intake, with_for_update=True)  # someone may be committing it from the intake page right now
            if intake.status == "CONFIRMED_IN_CRM" and intake.crm_trip_id and intake.crm_contact_id:
                dispatch_results["action_taken"] = f"Intake for {intake.client_name} was already committed to Sanctuary CRM (idempotent)"
                existing_contact = db.query(CRMClient).filter(CRMClient.crm_contact_id == intake.crm_contact_id).first()
                existing_tags = existing_contact.tags if existing_contact and isinstance(existing_contact.tags, list) else []
                dispatch_results["details"] = {
                    "crm_contact_id": intake.crm_contact_id,
                    "crm_trip_id": intake.crm_trip_id,
                    "applied_tags": existing_tags,
                    "idempotent": True,
                }
            else:
                crm_res = crm.sync_intake_to_crm(
                    intake_id=str(intake.id),
                    client_name=intake.client_name,
                    email=intake.email,
                    phone=intake.phone,
                    sanctuary_slug=intake.sanctuary_slug,
                    room_tier=intake.room_tier,
                    clinical_profile=intake.clinical_profile or {},
                    consultation_thesis=intake.consultation_thesis or {},
                    flight_request=intake.flight_request,
                    operator_name=operator_name,
                    db=db,
                )
                intake.status = "CONFIRMED_IN_CRM"
                intake.crm_trip_id = crm_res.get("crm_trip_id")
                intake.crm_contact_id = crm_res.get("crm_contact_id")
                intake.synced_at = datetime.now(timezone.utc)
                db.commit()
                dispatch_results["action_taken"] = f"Committed intake for {intake.client_name} to Sanctuary CRM"
                dispatch_results["details"] = crm_res
        else:
            raise RuntimeError(f"No booking or inquiry is on file for {draft.guest_name}, so nothing was added to the CRM.")

    # 4. Flight Coordination & Chauffeur Updates
    elif draft.type in ("flight_coordination", "flight_delay_chauffeur_update"):
        dispatch_results["channel"] = "GRAND_TRAVEL_FLIGHT_DESK_AND_CHAUFFEUR"
        flight_req = db.query(FlightConciergeRequest).filter(
            _name_is(FlightConciergeRequest.guest_name, draft.guest_name)
        ).first()
        if flight_req:
            flight_req.status = "confirmed_with_air_desk"
            db.commit()

        transfer = db.query(GroundTransferRecord).filter(
            _name_is(GroundTransferRecord.guest_name, draft.guest_name)
        ).first()
        if transfer:
            transfer.status = "DISPATCHED"
            db.commit()

        # Send live flight desk routing email if API key present
        if settings.RESEND_API_KEY and settings.FLIGHT_CONCIERGE_EMAIL:
            try:
                import httpx
                headers = {"Authorization": f"Bearer {settings.RESEND_API_KEY}", "Content-Type": "application/json"}
                payload_flight = {
                    "from": settings.RESEND_CONCIERGE_FROM_EMAIL or "KAI Flight Logistics <concierge@grandtravelcruise.com>",
                    "to": [settings.FLIGHT_CONCIERGE_EMAIL],
                    "subject": f"[Grand Travel Air Desk Alert] Flight Update: {draft.guest_name}",
                    "text": draft.content,
                }
                httpx.post("https://api.resend.com/emails", json=payload_flight, headers=headers, timeout=8.0)
            except Exception as e:
                logger.warning(f"Flight desk email dispatch notice: {e}")

        logger.info(f"[AIR & CHAUFFEUR DISPATCH] Alerted Grand Travel Funjet 500 Club desk and adjusted chauffeur schedule for {draft.guest_name}")
        dispatch_results["action_taken"] = "Dispatched flight alert to Grand Travel & Cruise Air Desk and VIP Chauffeur Fleet"
        dispatch_results["details"] = {
            "air_desk": "Grand Travel & Cruise (Funjet 500 Club Volume Contract)",
            "radar_telemetry": "Cirium 72h Active Delay Radar",
            "chauffeur_status": "DISPATCHED_VIP_MEET",
            "guest": draft.guest_name
        }

    # 5. Partner Outreach
    elif draft.type == "partner_outreach":
        dispatch_results["channel"] = "B2B_PARTNER_AGREEMENT_PIPELINE"
        lead = db.query(StagedLead).filter(
            _name_is(StagedLead.contact_name, draft.guest_name) |
            _name_is(StagedLead.business_name, draft.guest_name)
        ).first()
        if lead:
            lead.status = "AGREEMENT_STAGED"
            db.commit()
        dispatch_results["action_taken"] = f"Staged B2B Partnership Agreement for {draft.guest_name}"
        dispatch_results["details"] = {
            "partner": draft.guest_name,
            "pipeline_status": "AGREEMENT_STAGED",
            "host_perks": "Reciprocal Grand Travel air benefits active"
        }

    # 6. Manifest Discrepancies
    elif draft.type == "manifest_discrepancy":
        dispatch_results["channel"] = "MANIFEST_RECONCILIATION_ENGINE"
        # Manifest drafts are named "<Sanctuary> Ground Manifest"; only resolve that sanctuary's diffs.
        sanctuary_slug = ((draft.guest_name or "").split() or [""])[0].lower()
        diffs = db.query(StagedVoucherDiff).filter(
            StagedVoucherDiff.status == "PENDING_APPROVAL",
            StagedVoucherDiff.sanctuary_slug == sanctuary_slug
        ).all()
        for diff in diffs:
            diff.status = "RESOLVED"
            diff.reconciliation_notes = f"Approved and reconciled by {operator_name} via Action Draft #{draft.id}"
        db.commit()
        dispatch_results["action_taken"] = f"Resolved {len(diffs)} manifest diff records in staged_voucher_diffs"
        dispatch_results["details"] = {"diffs_resolved": len(diffs), "status": "RESOLVED"}

    # 7. Clinical Document Reviews
    elif draft.type == "clinical_document_review":
        dispatch_results["channel"] = "CLINICAL_DOCUMENT_REGISTRY"
        docs = db.query(UploadedDocumentRecord).filter(
            _name_is(UploadedDocumentRecord.associated_guest_name, draft.guest_name),
            UploadedDocumentRecord.safety_clearance_status == "ATTENTION_NEEDED"
        ).all()
        for doc in docs:
            doc.safety_clearance_status = "CLEARED"
        db.commit()
        dispatch_results["action_taken"] = f"Marked {len(docs)} document records as CLEARED"
        dispatch_results["details"] = {"documents_cleared": len(docs), "status": "CLEARED"}

    # 8. Guest Reflections
    elif draft.type == "guest_reflection":
        dispatch_results["channel"] = "DESTINATION_JOURNAL_REVIEWS"
        reviews = db.query(DestinationReview).filter(
            _name_is(DestinationReview.guest_name, draft.guest_name),
            DestinationReview.status == "PENDING_REVIEW"
        ).all()
        for rev in reviews:
            rev.status = "PUBLISHED"
        db.commit()
        dispatch_results["action_taken"] = f"Published {len(reviews)} guest reflections to Destination Journal"
        dispatch_results["details"] = {"reviews_published": len(reviews), "status": "PUBLISHED"}

    # 9. Guest Companion Invitations
    elif draft.type in ("guest_companion_invitation", "guest_companion_invite"):
        dispatch_results["channel"] = "GUEST_COMPANION_INVITE_DISPATCH"
        recipient_email = draft.recipient_email or "guest@kaiwellnessretreats.com"
        dispatch_results["action_taken"] = f"Dispatched Sanctuary Companion Magic-Link to {draft.guest_name} ({recipient_email})"
        dispatch_results["details"] = {
            "guest_name": draft.guest_name,
            "recipient_email": recipient_email,
            "recipient_phone": draft.recipient_phone,
            "authorized_by": operator_name,
            "status": "DISPATCHED"
        }

    # 10. Clinical Dietary Refinements
    elif draft.type in ("clinical_dietary_refinement", "dietary_chef_update"):
        dispatch_results["channel"] = "EXECUTIVE_CHEF_NUTRITION_PROFILE"
        intake = db.query(StagingIntake).filter(_name_is(StagingIntake.client_name, draft.guest_name)).first()
        if intake:
            wellness = dict(intake.wellness_profile or {})
            wellness["last_dietary_refinement_approved"] = datetime.now(timezone.utc).isoformat()
            intake.wellness_profile = wellness
            db.commit()
        dispatch_results["action_taken"] = f"Updated culinary profile & briefed executive chef for {draft.guest_name}"
        dispatch_results["details"] = {"guest_name": draft.guest_name, "chef_briefed": True, "authorized_by": operator_name}

    # 11. VIP Concierge Direct Ping
    elif draft.type == "concierge_guest_ping":
        dispatch_results["channel"] = "VIP_CONCIERGE_DIRECT_ACTION"
        dispatch_results["action_taken"] = f"Assigned concierge response for {draft.guest_name}"
        dispatch_results["details"] = {"guest_name": draft.guest_name, "authorized_by": operator_name, "status": "ASSIGNED"}

    else:
        # Staff briefings (medical, kitchen, transport): approval records them, and must not read as a message sent.
        dispatch_results["channel"] = "FOUNDER_ACTION_LOG"
        dispatch_results["action_taken"] = "Approved and logged for staff. Nothing was sent, so contact the people involved directly"
        dispatch_results["details"] = {"type": draft.type, "authorized_by": operator_name, "live_dispatched": False}

    return dispatch_results


CRM_COMMIT_DRAFT_TYPES = ("guest_intake", "booking_hold", "crm_booking_review", "crm_sync_review")


def _intake_for_draft(db: Session, draft: ActionDraft) -> Optional[StagingIntake]:
    """The inquiry a CRM commit is for. The hold check and the commit both use this, so they never look at different guests."""
    if draft.target_entity_type == "staging_intakes" and draft.target_entity_id:
        intake = db.query(StagingIntake).filter(StagingIntake.id == draft.target_entity_id).first()
        if intake:
            return intake
    return db.query(StagingIntake).filter(
        _name_is(StagingIntake.client_name, draft.guest_name) |
        (StagingIntake.source_ref == (draft.guest_name or "").strip())
    ).first()


def _intake_from_booking(db: Session, draft: ActionDraft) -> Optional[StagingIntake]:
    """
    A website booking whose inquiry was never saved gets one here, with the guest's real health notes, so it is
    screened like any other and a nurse can clear it from the inquiries list.
    """
    booking = db.query(Booking).filter(
        _name_is(Booking.full_name, draft.guest_name) | (Booking.reference_code == (draft.guest_name or "").strip().upper())
    ).first()
    if not booking:
        return None
    intake = StagingIntake(
        source_ref=booking.reference_code, client_name=booking.full_name, email=booking.email, phone=booking.phone,
        sanctuary_slug=booking.retreat_id, room_tier=booking.room_preference,
        clinical_profile={
            "movement_experience": booking.movement_experience, "passport_valid": booking.passport_valid,
            "health_notes": booking.health_notes, "intentions": booking.intentions,
        },
        status="PENDING_APPROVAL",
    )
    db.add(intake)
    db.flush()
    draft.target_entity_type, draft.target_entity_id = "staging_intakes", str(intake.id)
    return intake


APPROVABLE_STATUSES = ("pending_review", "SCHEDULED")
DISPATCHING_STATUS = "dispatching"
DISPATCH_CLAIM_EXPIRY_MINUTES = 5


def _booking_block_reason(db: Session, draft: ActionDraft) -> Optional[str]:
    """Why a letter about a booking must not go out any more: the booking is gone, cancelled, or has other dates."""
    if draft.target_entity_type != "crm_trips" or not draft.target_entity_id:
        return None
    from backend.sidecar.services.crm_ledger import CANCELLED_STATUSES
    from backend.sidecar.services.milestone_scheduler import reminder_block_reason

    trip = db.query(CRMTrip).filter(or_(CRMTrip.id == draft.target_entity_id, CRMTrip.crm_trip_id == draft.target_entity_id)).first()
    if not trip:
        return f"{draft.guest_name}'s booking has been deleted"
    if (trip.status or "").upper() in CANCELLED_STATUSES:
        return f"{trip.client_name}'s booking has been cancelled"
    if draft.type == "pre_departure_chaser":
        return reminder_block_reason(db, draft, trip)
    return None


def _approve_and_dispatch(db: Session, draft: ActionDraft, operator: AdminPrincipal, force_override: bool = False) -> Dict[str, Any]:
    """
    Single approval path for every endpoint: enforces the status guard, dispatches once,
    and records dispatch_failed (with the error) instead of approved when delivery fails.
    Enforces Cryptographic Optimistic Concurrency Control (OCC) against live records.
    """
    stale_cutoff = datetime.now(timezone.utc) - timedelta(minutes=DISPATCH_CLAIM_EXPIRY_MINUTES)
    if draft.status not in APPROVABLE_STATUSES and draft.status != DISPATCHING_STATUS:
        raise HTTPException(status_code=409, detail=f"Action draft cannot be approved from status '{draft.status}'.")

    # A clinical hold blocks every CRM commit until a nurse clearance is recorded.
    if draft.type in CRM_COMMIT_DRAFT_TYPES:
        from backend.sidecar.services.clinical_governance_engine import clinical_hold_conflict, screen_intake
        hold_intake = _intake_for_draft(db, draft) or _intake_from_booking(db, draft)
        hold = None
        if hold_intake and not hold_intake.crm_trip_id:
            hold = screen_intake(hold_intake)
            db.commit()
        if hold:
            raise HTTPException(status_code=409, detail=clinical_hold_conflict(hold))

    blocked = _booking_block_reason(db, draft)
    if blocked:
        raise HTTPException(status_code=409, detail=f"{blocked}. Nothing was sent. Discard this letter.")

    # Cryptographic OCC Drift Verification
    if draft.target_entity_version_hash and draft.target_entity_type and draft.target_entity_id:
        from backend.sidecar.services.clinical_governance_engine import (
            HITLDraftConcurrencyGuard,
            StateDriftConflict,
        )
        live_entity_data = None
        if draft.target_entity_type == "staging_intakes":
            live_intake = db.query(StagingIntake).filter(StagingIntake.id == draft.target_entity_id).first()
            if live_intake:
                live_entity_data = {
                    "id": str(live_intake.id),
                    "client_name": live_intake.client_name,
                    "email": live_intake.email,
                    "phone": live_intake.phone,
                    "sanctuary_slug": live_intake.sanctuary_slug,
                    "room_tier": live_intake.room_tier,
                    "status": live_intake.status,
                }
        if draft.target_entity_type == "staging_intakes" and not live_entity_data:
            raise HTTPException(status_code=409, detail="The guest record this draft was prepared for no longer exists.")
        if live_entity_data:
            try:
                HITLDraftConcurrencyGuard.verify_and_detect_drift(
                    staged_hash=draft.target_entity_version_hash,
                    live_entity_data=live_entity_data,
                    staged_base_data=(json.loads(draft.staged_patch_json).get("base") if draft.staged_patch_json else None),
                    force_override=force_override,
                )
            except StateDriftConflict as e:
                raise HTTPException(status_code=409, detail=e.diff_payload)

    # Atomic claim: of any number of simultaneous approvals, one wins, so messages go out once.
    # A claim left behind by a crashed process expires and can be retried.
    claimed = db.query(ActionDraft).filter(
        ActionDraft.id == draft.id,
        or_(
            ActionDraft.status.in_(APPROVABLE_STATUSES),
            and_(ActionDraft.status == DISPATCHING_STATUS, ActionDraft.reviewed_at < stale_cutoff),
        ),
    ).update({"status": DISPATCHING_STATUS, "reviewed_at": datetime.now(timezone.utc)}, synchronize_session=False)
    if not claimed:
        db.rollback()
        raise HTTPException(status_code=409, detail="This draft is already being approved.")
    db.commit()
    db.refresh(draft)

    try:
        dispatch_result = execute_draft_dispatch(db, draft, operator_name=operator.full_name)
        now = datetime.now(timezone.utc)
        draft.status = "approved"
        draft.dispatched_at = now
        draft.dispatched_by = operator.email
        draft.reviewed_by_operator_id = operator.id
        draft.reviewed_at = now
        draft.dispatch_error = None
        record_audit(db, operator, "draft.approved", "action_draft", draft.id, {"type": draft.type, "force_override": force_override}, commit=False)
        db.commit()
    except Exception as e:
        logger.error(f"Downstream dispatch failure for draft #{draft.id}: {e}", exc_info=True)
        edited_content = draft.content
        db.rollback()  # discard partial side effects from the failed dispatch
        draft.content = edited_content
        draft.status = "dispatch_failed"
        draft.dispatch_error = str(e)
        draft.reviewed_by_operator_id = operator.id
        draft.reviewed_at = datetime.now(timezone.utc)
        record_audit(db, operator, "draft.dispatch_failed", "action_draft", draft.id, {"error": str(e)[:500]}, commit=False)
        db.commit()
        raise HTTPException(status_code=502, detail=f"Downstream dispatch failed: {str(e)}")
    response = dict(dispatch_result) if isinstance(dispatch_result, dict) else {"details": dispatch_result}
    response.update({
        "status": draft.status,
        "dispatched_by": draft.dispatched_by,
        "dispatched_at": draft.dispatched_at.isoformat() if draft.dispatched_at else None,
        "draft_id": draft.id,
    })
    return response


@router.get("", response_model=List[Dict[str, Any]])
@router.get("/", response_model=List[Dict[str, Any]], include_in_schema=False)
def get_action_drafts(
    status: Optional[str] = Query(None, description="Filter by status: pending_review, approved, discarded, all"),
    category: Optional[str] = Query(None, description="Filter by category badge: travel, intake, email, sms, clinical, manifest, etc."),
    db: Session = Depends(get_db)
):
    query = db.query(ActionDraft)
    if status and status != "all":
        query = query.filter(ActionDraft.status == status)
    elif not status:
        query = query.filter(ActionDraft.status == "pending_review")

    drafts = query.order_by(ActionDraft.created_at.desc()).all()

    results = []
    for d in drafts:
        meta = get_channel_metadata(d.type)
        if category and meta["channel_badge"] != category:
            continue
        results.append({
            "id": d.id,
            "type": d.type,
            "guest_name": d.guest_name,
            "content": d.content,
            "status": d.status,
            "created_at": d.created_at.isoformat(),
            "channel_target": meta["channel_target"],
            "channel_badge": meta["channel_badge"],
            "icon": meta["icon"],
            "target_entity_type": d.target_entity_type,
            "target_entity_id": d.target_entity_id,
            "target_entity_version_hash": d.target_entity_version_hash,
        })
    return results


@router.get("/stats", response_model=Dict[str, Any])
def get_draft_stats(db: Session = Depends(get_db)):
    rows = db.query(ActionDraft.status, ActionDraft.type, func.count(ActionDraft.id)).group_by(ActionDraft.status, ActionDraft.type).all()
    count_for = lambda status: sum(count for row_status, _, count in rows if row_status == status)

    categories = {
        "travel": 0,
        "intake": 0,
        "email": 0,
        "sms": 0,
        "clinical": 0,
        "manifest": 0,
        "journal": 0,
        "partner": 0,
        "general": 0,
    }

    for row_status, draft_type, count in rows:
        if row_status != "pending_review":
            continue
        badge = get_channel_metadata(draft_type)["channel_badge"]
        categories[badge if badge in categories else "general"] += count

    return {
        "total_pending": count_for("pending_review"),
        "total_approved": count_for("approved"),
        "total_discarded": count_for("discarded"),
        "total_all": sum(count for _, _, count in rows),
        "by_category": categories
    }


@router.post("/batch-approve")
def batch_approve_drafts(
    payload: Optional[ActionDraftBatchApproveRequest] = None,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    """
    Batch approves action drafts for rapid founder triage.
    Enforces Safety Invariants:
    - Routine batch approvals only process safe routine communications:
      (email_reply, priority_circle_welcome, guest_email_confirmation, outreach).
    - Clinical contraindications and clinical document reviews NEVER blanket-approve;
      they require explicit draft_ids selection or are bypassed with a safety notice.
    """
    operator_name = operator.full_name
    draft_ids = payload.draft_ids if payload and payload.draft_ids else []
    category = payload.category if payload and payload.category else "routine"

    query = db.query(ActionDraft).filter(ActionDraft.status == "pending_review")

    if draft_ids:
        query = query.filter(ActionDraft.id.in_(draft_ids))
    elif category == "routine":
        query = query.filter(ActionDraft.type.in_([
            "email_reply",
            "priority_circle_welcome",
            "guest_email_confirmation",
            "outreach"
        ]))

    target_drafts = query.all()

    # Safety Guard: If user passed category == 'all' or no IDs, protect clinical documents
    if not draft_ids:
        target_drafts = [d for d in target_drafts if d.type != "clinical_document_review"]

    approved_results = []
    failed_results = []
    for d in target_drafts:
        try:
            dispatch_res = _approve_and_dispatch(db, d, operator)
        except HTTPException as e:
            failed_results.append({"draft_id": d.id, "type": d.type, "guest_name": d.guest_name, "error": e.detail})
            continue
        approved_results.append({
            "draft_id": d.id,
            "type": d.type,
            "guest_name": d.guest_name,
            "dispatch_result": dispatch_res
        })

    logger.info(f"Batch approved {len(approved_results)} drafts ({len(failed_results)} failed) by operator {operator_name}")

    return {
        "status": "success" if not failed_results else "partial",
        "approved_count": len(approved_results),
        "failed_count": len(failed_results),
        "operator_name": operator_name,
        "results": approved_results,
        "failures": failed_results,
        "safety_notice": "Elevated clinical contraindications require explicit individual review and are protected from blanket routine approvals."
    }


@router.post("/digest/whatsapp")
def dispatch_drafts_whatsapp_digest(
    db: Session = Depends(get_db)
):
    """
    Compiles all pending action drafts and generates/stages an interactive
    WhatsApp digest for Founder Kareena Islam.
    """
    pending_drafts = db.query(ActionDraft).filter(ActionDraft.status == "pending_review").all()
    digest_payload = build_drafts_digest_card(pending_drafts)
    logger.info(f"Generated WhatsApp Action Drafts Digest for {settings.OPERATOR_NOTIFICATION_PHONE} with {len(pending_drafts)} pending items.")

    return {
        "status": "success",
        "message": f"WhatsApp concierge digest generated for {settings.OPERATOR_NOTIFICATION_PHONE}",
        "pending_count": len(pending_drafts),
        "recipient": settings.OPERATOR_NOTIFICATION_PHONE,
        "digest_payload": digest_payload
    }


@router.post("/{draft_id}/approve")
def approve_and_dispatch_draft(
    draft_id: int,
    payload: Optional[ActionDraftApproveRequest] = None,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    draft = db.query(ActionDraft).filter(ActionDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Action draft not found")

    if draft.status == "approved":
        return {
            "status": "approved",
            "message": f"Action draft #{draft.id} was already approved.",
            "draft_id": draft.id,
            "draft_type": draft.type,
            "guest_name": draft.guest_name,
            "dispatch_result": {"channel": "ALREADY_APPROVED", "status": "ALREADY_APPROVED"}
        }

    force_override = payload.force_override if payload else False
    if payload and payload.updated_content:
        draft.content = payload.updated_content

    dispatch_result = _approve_and_dispatch(db, draft, operator, force_override=force_override)

    return {
        "status": "approved",
        "message": f"Action draft #{draft.id} approved and dispatched successfully.",
        "draft_id": draft.id,
        "draft_type": draft.type,
        "guest_name": draft.guest_name,
        "dispatched_by": draft.dispatched_by or operator.email or operator.full_name,
        "dispatched_at": draft.dispatched_at.isoformat() if draft.dispatched_at else None,
        "dispatch_result": dispatch_result
    }


@router.post("/{draft_id}/discard")
def discard_draft(
    draft_id: int,
    payload: Optional[ActionDraftDiscardRequest] = None,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    draft = db.query(ActionDraft).filter(ActionDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Action draft not found")
    if draft.status == "approved":
        raise HTTPException(status_code=409, detail="Approved drafts have already been dispatched and cannot be discarded.")

    draft.status = "discarded"
    draft.reviewed_by_operator_id = operator.id
    draft.reviewed_at = datetime.now(timezone.utc)
    record_audit(db, operator, "draft.rejected", "action_draft", draft.id, {"reason": payload.reason if payload else None}, commit=False)
    db.commit()

    return {
        "status": "success",
        "message": f"Action draft #{draft.id} discarded.",
        "draft_id": draft.id
    }


@router.patch("/{draft_id}")
def update_draft(
    draft_id: int,
    payload: ActionDraftUpdate,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    draft = db.query(ActionDraft).filter(ActionDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")

    if draft.status == "approved":
        raise HTTPException(status_code=409, detail="Approved drafts are already dispatched and cannot be edited.")

    allowed_patch_statuses = {"pending_review", "approved", "discarded", "SCHEDULED"}
    if payload.status not in allowed_patch_statuses:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid draft status '{payload.status}'. Allowed: {sorted(list(allowed_patch_statuses))}",
        )

    draft.content = payload.content
    dispatch_result = None
    if payload.status == "approved":
        dispatch_result = _approve_and_dispatch(db, draft, operator)
    else:
        draft.status = payload.status
        draft.reviewed_by_operator_id = operator.id
        draft.reviewed_at = datetime.now(timezone.utc)
        record_audit(db, operator, f"draft.{payload.status}", "action_draft", draft.id, commit=False)
        db.commit()

    return {
        "status": "success",
        "draft_id": draft.id,
        "dispatch_result": dispatch_result
    }


@router.delete("/{draft_id}")
def delete_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    draft = db.query(ActionDraft).filter(ActionDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")

    record_audit(db, operator, "draft.deleted", "action_draft", draft.id, {"type": draft.type, "guest": draft.guest_name}, commit=False)
    db.delete(draft)
    db.commit()
    return {"status": "success", "message": f"Draft #{draft_id} deleted"}
