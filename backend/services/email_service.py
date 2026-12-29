import hashlib
import html
import json
import logging
import uuid
import requests
from email.utils import formataddr, parseaddr
from email_validator import EmailNotValidError, validate_email
from typing import Dict, Any, List, Optional, Union
from backend.config import settings

logger = logging.getLogger("kai_email_service")

ROOM_LABELS = {
    "private-suite": "Private Luxury Suite (Single Occupancy)",
    "shared-luxury": "Shared Ocean Villa (Double Occupancy)",
    "flexible": "Flexible / First Available Tier",
}

MOVEMENT_LABELS = {
    "all-levels": "All Levels (Balanced Somatic & Mobility)",
    "gentle-beginner": "Beginner (Gentle, Restorative Focus)",
    "experienced": "Consistent Practice (Vinyasa / Yin / Endurance)",
    "healing-injury": "Recovering from physical strain or injury",
}


def has_smtp_config() -> bool:
    return bool(settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD)


def has_live_email_transport() -> bool:
    return bool(settings.RESEND_API_KEY or has_smtp_config())


def approved_email_is_sent() -> bool:
    """Whether email really leaves. Otherwise it is only logged, and an approved letter is only marked as approved."""
    return has_live_email_transport() and (settings.ENABLE_LIVE_EMAIL_DISPATCH or settings.ENVIRONMENT == "production")


def _sanitize_header_value(value: Optional[str]) -> str:
    """Strips CR/LF characters from email header fields to prevent SMTP header injection."""
    if not value:
        return ""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split()).strip()


def _reply_to_values(value: Union[str, List[str], None]) -> List[str]:
    """Every usable Reply-To address. One that is not valid is left out, and the others still count."""
    return [clean for one in ([value] if isinstance(value, str) else value or []) if (clean := _clean_reply_to(one))]


def _clean_reply_to(value: Optional[str]) -> Optional[str]:
    """
    Returns a single header-safe Reply-To value ("a@b.com" or "Name <a@b.com>"), or None if it is
    empty, holds more than one address, or is not a syntactically valid address. A value Resend would
    reject must never reach the payload, because that rejection fails the whole send.
    """
    if not value or "\r" in value or "\n" in value:
        return None
    cleaned = _sanitize_header_value(value)
    if not cleaned or "," in cleaned or ";" in cleaned:
        return None
    display_name, address = parseaddr(cleaned)
    if not address:
        return None
    try:
        validate_email(address, check_deliverability=False)
    except EmailNotValidError:
        return None
    return formataddr((display_name, address)) if display_name else address


def _reply_goes_to_guest_notice(guest_email: Optional[str]) -> str:
    """Banner for staff alerts whose Reply-To is the guest: replying quotes everything below to them."""
    if not guest_email:
        return ""
    return (
        '<div style="background-color: #FFF3CD; border: 1px solid #FFEEBA; color: #856404; padding: 12px 16px; '
        'border-radius: 8px; margin-bottom: 20px; font-family: sans-serif; font-size: 13px; line-height: 1.5;">'
        f"<strong>Replying to this email goes to the guest</strong> (<code>{guest_email}</code>). "
        "Delete the quoted internal details below before you send."
        "</div>"
    )


def _validate_recipients(to_emails: List[str]) -> tuple[List[str], Optional[str]]:
    """
    Validates and normalizes recipient email addresses.
    Rejects any address containing CR/LF control characters (header injection defense)
    and supports comma/semicolon-separated strings safely.
    """
    cleaned: List[str] = []
    for raw in to_emails:
        if not raw:
            continue
        if "\r" in raw or "\n" in raw:
            return [], "Rejected recipient containing newline/control characters."
        for part in raw.replace(";", ",").split(","):
            addr = part.strip()
            if not addr:
                continue
            if "@" not in addr or " " in addr:
                return [], f"Invalid recipient email address: {addr}"
            cleaned.append(addr)
    if not cleaned:
        return [], "No recipient email addresses supplied."
    return cleaned, None


def _send_smtp_email(
    to_emails: List[str],
    subject: str,
    html_content: Optional[str] = None,
    display_name: str = "KAI Sanctuary Reservations",
    text_content: Optional[str] = None,
    reply_to: Union[str, List[str], None] = None,
) -> bool:
    import smtplib
    import ssl
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formataddr

    if not has_smtp_config():
        return False

    clean_recipients, err = _validate_recipients(to_emails)
    if err:
        logger.warning(f"[SMTP Validation] {err}")
        return False

    safe_subject = _sanitize_header_value(subject) or "KAI Wellness Retreats"
    safe_display = _sanitize_header_value(display_name) or "KAI Sanctuary Reservations"
    sender_address = _sanitize_header_value(getattr(settings, "SMTP_FROM_EMAIL", "") or settings.SMTP_USER)
    from_header = formataddr((safe_display, sender_address))

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = safe_subject
        msg["From"] = from_header
        msg["To"] = ", ".join(clean_recipients)
        safe_reply_to = _reply_to_values(reply_to)
        if safe_reply_to:
            msg["Reply-To"] = ", ".join(safe_reply_to)
        if text_content:
            msg.attach(MIMEText(text_content, "plain", "utf-8"))
        if html_content:
            msg.attach(MIMEText(html_content, "html", "utf-8"))
        elif not text_content:
            msg.attach(MIMEText("", "plain", "utf-8"))

        tls_context = ssl.create_default_context()
        if settings.SMTP_PORT == 465:
            smtp_client = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=12, context=tls_context)
        else:
            smtp_client = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=12)
        with smtp_client as server:
            if settings.SMTP_USE_TLS and settings.SMTP_PORT != 465:
                server.starttls(context=tls_context)
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.sendmail(sender_address, clean_recipients, msg.as_string())
        logger.info(f"[SMTP Live] Dispatched email to {len(clean_recipients)} recipient(s) via {settings.SMTP_HOST} (From: {from_header})")
        return True
    except Exception as e:
        logger.error(f"[SMTP Error] Failed sending to {clean_recipients} via {settings.SMTP_HOST}: {e}")
        return False


def send_email_with_smtp_fallback(
    to_emails: List[str],
    subject: str,
    text_body: Optional[str] = None,
    html_body: Optional[str] = None,
    from_email: Optional[str] = None,
    display_name: str = "KAI Concierge Desk",
    force_live: bool = False,
    reply_to: Union[str, List[str], None] = None,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Unified outbound email dispatcher with automatic SMTP fallback:
    1. If live dispatch is disabled (and force_live=False), logs and returns simulated=True.
    2. Tries Resend API first when RESEND_API_KEY is configured.
    3. Automatically falls back to SMTP (_send_smtp_email) if Resend fails OR RESEND_API_KEY is absent.
    """
    clean_recipients, validation_err = _validate_recipients(to_emails)
    if validation_err:
        return {
            "delivered": False,
            "simulated": False,
            "provider": "none",
            "message_id": None,
            "fallback_used": False,
            "error": validation_err,
        }

    subject = _sanitize_header_value(subject) or "KAI Wellness Retreats"
    display_name = _sanitize_header_value(display_name) or "KAI Concierge Desk"

    is_live = force_live or bool(
        getattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", False)
        or settings.ENVIRONMENT == "production"
    )
    has_resend = bool(settings.RESEND_API_KEY)
    has_smtp = has_smtp_config()

    if not is_live:
        logger.info(
            f"[Email Simulation] Subject='{subject}' -> {clean_recipients} "
            "(ENABLE_LIVE_EMAIL_DISPATCH=false)"
        )
        return {
            "delivered": True,
            "simulated": True,
            "provider": "simulated",
            "message_id": None,
            "fallback_used": False,
            "error": None,
        }

    if not has_resend and not has_smtp:
        if settings.ENVIRONMENT != "production":
            logger.info(
                f"[Email Simulation] No Resend/SMTP configured; simulated '{subject}' -> {clean_recipients}"
            )
            return {
                "delivered": True,
                "simulated": True,
                "provider": "simulated",
                "message_id": None,
                "fallback_used": False,
                "error": None,
            }
        return {
            "delivered": False,
            "simulated": False,
            "provider": "none",
            "message_id": None,
            "fallback_used": False,
            "error": "Live email dispatch enabled but neither RESEND_API_KEY nor SMTP credentials are configured.",
        }

    effective_from = (
        from_email
        or settings.RESEND_CONCIERGE_FROM_EMAIL
        or settings.RESEND_FROM_EMAIL
        or "KAI Concierge Desk <concierge@kaiwellnessretreats.com>"
    )

    resend_error: Optional[str] = None
    if has_resend:
        payload: Dict[str, Any] = {
            "from": effective_from,
            "to": clean_recipients,
            "subject": subject,
        }
        # Reply-To is set explicitly by each caller; there is no implicit default.
        safe_reply_to = _reply_to_values(reply_to)
        if safe_reply_to:
            payload["reply_to"] = safe_reply_to if len(safe_reply_to) > 1 else safe_reply_to[0]
        if html_body:
            payload["html"] = html_body
        if text_body or not html_body:
            payload["text"] = text_body or ""

        def _post_to_resend() -> requests.Response:
            headers = {
                "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                "Content-Type": "application/json",
            }
            if idempotency_key:
                # Resend refuses a key it has seen with other content, so an edited retry needs its own.
                content = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
                headers["Idempotency-Key"] = f"{idempotency_key}-{content}"
            return requests.post(
                "https://api.resend.com/emails",
                json=payload,
                headers=headers,
                timeout=10,
            )

        try:
            resp = _post_to_resend()
            if resp.status_code == 422 and "reply_to" in payload:
                # Never lose the email over its Reply-To: send once more without it.
                logger.warning(f"[Resend] 422 with reply_to set ({resp.text[:200]}); retrying without reply_to.")
                payload.pop("reply_to")
                resp = _post_to_resend()
            if resp.status_code in (200, 201):
                msg_id = resp.json().get("id")
                logger.info(f"[Resend Live] Dispatched '{subject}' to {clean_recipients} (ID: {msg_id})")
                return {
                    "delivered": True,
                    "simulated": False,
                    "provider": "resend",
                    "message_id": msg_id,
                    "fallback_used": False,
                    "error": None,
                }
            resend_error = f"Resend HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code == 409 and idempotency_key:
                # The same email is already on its way; SMTP would send a second copy.
                return {
                    "delivered": False, "simulated": False, "provider": "resend", "message_id": None,
                    "fallback_used": False, "error": resend_error,
                }
            logger.warning(f"[Resend Error] {resend_error}; attempting SMTP fallback if configured.")
        except Exception as exc:
            resend_error = f"Resend exception: {exc}"
            logger.warning(f"[Resend Exception] {resend_error}; attempting SMTP fallback if configured.")

    if has_smtp:
        fallback_html = html_body
        if not fallback_html and text_body:
            escaped = html.escape(text_body).replace("\n", "<br />")
            fallback_html = (
                '<div style="font-family: Georgia, serif; color: #2D3E35; line-height: 1.65; max-width: 640px;">'
                f"{escaped}</div>"
            )
        ok = _send_smtp_email(
            to_emails=clean_recipients,
            subject=subject,
            html_content=fallback_html,
            display_name=display_name,
            text_content=text_body,
            reply_to=reply_to,
        )
        if ok:
            smtp_id = f"smtp-{uuid.uuid4().hex[:12]}"
            return {
                "delivered": True,
                "simulated": False,
                "provider": "smtp",
                "message_id": smtp_id,
                "fallback_used": has_resend,
                "error": None,
            }
        smtp_err = f"SMTP dispatch failed via {settings.SMTP_HOST}:{settings.SMTP_PORT}"
        combined_error = f"{resend_error} | {smtp_err}" if resend_error else smtp_err
        return {
            "delivered": False,
            "simulated": False,
            "provider": "smtp",
            "message_id": None,
            "fallback_used": has_resend,
            "error": combined_error,
        }

    return {
        "delivered": False,
        "simulated": False,
        "provider": "resend",
        "message_id": None,
        "fallback_used": False,
        "error": resend_error or "Email dispatch failed.",
    }

def _get_founder_recipients() -> List[str]:
    return list(
        getattr(
            settings,
            "FOUNDER_INQUIRY_EMAILS",
            ["kareena@grandtravelcruise.com", "armaan@grandtravelcruise.com"],
        )
    )


def send_booking_confirmation(booking_data: dict, retreat_info: dict) -> bool:
    """
    Dispatches dual confirmation emails:
    1. Internal Founder Alert: Routed simultaneously to kareena@grandtravelcruise.com & armaan@grandtravelcruise.com
       with full guest intake, clinical notes, room preferences, and verified electronic waiver signature.
    2. Guest Confirmation Email: Delivered directly to the guest's inbox with booking reference code,
       reservation summary, waiver verification, and personal founder follow-up expectations.
    """
    # Keep the raw address for recipient/Reply-To headers; HTML escaping would corrupt e.g. "a&b@x.com".
    raw_guest_email = booking_data.get("email")
    raw_booking = booking_data  # subjects and the saved draft are plain text, so they use these
    # Guest-supplied text goes into HTML email bodies below, so neutralize markup first.
    booking_data = {k: html.escape(v, quote=True) if isinstance(v, str) else v for k, v in booking_data.items()}
    raw_ref, raw_name = raw_booking.get("reference_code", "KAI-XXXXX"), raw_booking.get("full_name") or "Sanctuary Guest"
    raw_title = retreat_info.get("title") or raw_booking.get("retreat_id") or "Sanctuary Retreat"
    retreat_info = {k: html.escape(v, quote=True) if isinstance(v, str) else v for k, v in retreat_info.items()}
    ref = booking_data.get("reference_code", "KAI-XXXXX")
    retreat_title = retreat_info.get("title", booking_data.get("retreat_id", "Sanctuary Retreat"))
    retreat_dates = retreat_info.get("dates", "Dates to be confirmed")
    guest_email = booking_data.get("email")
    guest_name = booking_data.get("full_name") or "Sanctuary Guest"
    phone = booking_data.get("phone", "Not provided")
    room_pref_raw = booking_data.get("room_preference", "private-suite")
    room_pref = ROOM_LABELS.get(room_pref_raw, room_pref_raw)
    movement_raw = booking_data.get("movement_experience", "all-levels")
    movement_exp = MOVEMENT_LABELS.get(movement_raw, movement_raw)
    passport_status = booking_data.get("passport_valid", "Verified Valid")
    health_notes = booking_data.get("health_notes") or "None specified"
    intentions = booking_data.get("intentions") or "None specified"
    waiver_signed_by = booking_data.get("waiver_signed_by") or guest_name
    waiver_signed_at = booking_data.get("waiver_signed_at") or "Verified on Submission"

    founder_recipients = _get_founder_recipients()

    is_live = approved_email_is_sent()

    from_admin = settings.RESEND_FROM_EMAIL or "KAI Sanctuary Reservations <reservations@kaiwellnessretreats.com>"
    from_concierge = (
        settings.RESEND_CONCIERGE_FROM_EMAIL
        or settings.RESEND_FROM_EMAIL
        or "KAI Concierge Desk <concierge@kaiwellnessretreats.com>"
    )

    # -------------------------------------------------------------
    # 1. Internal Founder Alert Email Payload
    # -------------------------------------------------------------
    admin_html = f"""
    <div style="font-family: 'Georgia', serif; color: #2D3E35; max-width: 640px; margin: 0 auto; padding: 32px; background-color: #FAF7F2; border: 1px solid #E5DDD0; border-radius: 12px; line-height: 1.6;">
        {_reply_goes_to_guest_notice(guest_email)}
        <div style="border-bottom: 1px solid #E5DDD0; padding-bottom: 16px; margin-bottom: 20px;">
            <span style="font-size: 11px; letter-spacing: 2px; text-transform: uppercase; color: #5C6B5E; font-weight: 600;">KAI Wellness Retreats</span>
            <h2 style="color: #2D3E35; margin: 4px 0 0 0; font-size: 24px; font-weight: normal;">New booking request</h2>
        </div>

        <p style="font-size: 14px; margin: 0 0 16px 0;">
            A guest asked to book on the website and signed the waiver.
        </p>

        <div style="background-color: #F2ECE4; padding: 18px; border-radius: 8px; border: 1px solid #E5DDD0; margin-bottom: 20px; font-size: 13px;">
            <p style="margin: 0 0 6px 0;"><strong>Reference Code:</strong> {ref}</p>
            <p style="margin: 0 0 6px 0;"><strong>Sanctuary:</strong> {retreat_title}</p>
            <p style="margin: 0 0 6px 0;"><strong>Dates:</strong> {retreat_dates}</p>
            <p style="margin: 0;"><strong>Suite Preference:</strong> {room_pref}</p>
        </div>

        <h3 style="color: #5C6B5E; font-size: 16px; margin: 20px 0 10px 0; border-bottom: 1px solid #E5DDD0; padding-bottom: 6px;">Guest</h3>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Full Legal Name:</strong> {guest_name}</p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Email:</strong> <a href="mailto:{guest_email}" style="color: #C07D63;">{guest_email}</a></p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Phone:</strong> {phone}</p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Movement Experience:</strong> {movement_exp}</p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Passport Status:</strong> {passport_status}</p>

        <h3 style="color: #5C6B5E; font-size: 16px; margin: 20px 0 10px 0; border-bottom: 1px solid #E5DDD0; padding-bottom: 6px;">Food, health and wishes</h3>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Food and health:</strong> {health_notes}</p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Wants from the trip:</strong> {intentions}</p>

        <h3 style="color: #C07D63; font-size: 16px; margin: 20px 0 10px 0; border-bottom: 1px solid #E5DDD0; padding-bottom: 6px;">Waiver</h3>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Electronic Signature:</strong> {waiver_signed_by}</p>
        <p style="font-size: 13px; margin: 4px 0;"><strong>Timestamp:</strong> {waiver_signed_at}</p>
        <p style="font-size: 12px; color: #5C6B5E; margin: 4px 0;">Assumption of Risk &amp; Release of Liability Waiver accepted.</p>

        <hr style="border: none; border-top: 1px solid #E5DDD0; margin: 24px 0;" />
        <p style="font-size: 11px; color: #738475; margin: 0;">
            Routed directly to <strong>kareena@grandtravelcruise.com</strong> &amp; <strong>armaan@grandtravelcruise.com</strong>.
            The request is waiting in the CRM.
        </p>
    </div>
    """

    # -------------------------------------------------------------
    # 2. Guest Confirmation Email Payload
    # -------------------------------------------------------------
    guest_html = f"""
    <div style="font-family: 'Georgia', serif; color: #2D3E35; max-width: 640px; margin: 0 auto; padding: 36px 32px; background-color: #FAF7F2; border: 1px solid #E5DDD0; border-radius: 16px; line-height: 1.65;">
        <div style="text-align: center; margin-bottom: 28px;">
            <span style="font-size: 26px; letter-spacing: 5px; text-transform: uppercase; color: #2D3E35; display: block; font-weight: 300;">K A I</span>
            <span style="font-size: 10px; letter-spacing: 2.5px; text-transform: uppercase; color: #5C6B5E; font-weight: 600;">Wellness Retreats &bull; Where Your Peace Within Can Blend With The Pieces Around</span>
        </div>

        <p style="font-size: 16px; margin: 0 0 16px 0;">Dear {guest_name},</p>

        <p style="font-size: 14px; margin: 0 0 20px 0; color: #2D3E35;">
            Thank you for placing your trust in KAI Wellness Retreats. Your reservation inquiry for <strong>{retreat_title}</strong> ({retreat_dates}) has been delivered directly to <strong>Kareena Islam</strong> and <strong>Armaan Islam</strong>.
        </p>

        <div style="background-color: #F2ECE4; padding: 22px; border-radius: 12px; margin: 24px 0; border: 1px solid #E5DDD0; font-size: 14px;">
            <p style="margin: 0 0 10px 0; font-size: 12px; color: #5C6B5E; text-transform: uppercase; letter-spacing: 1.5px; font-weight: 600;">Sanctuary Reservation Inquiry Summary</p>
            <p style="margin: 0 0 6px 0;"><strong>Sanctuary:</strong> {retreat_title}</p>
            <p style="margin: 0 0 6px 0;"><strong>Dates:</strong> {retreat_dates}</p>
            <p style="margin: 0 0 6px 0;"><strong>Booking Reference:</strong> <span style="font-family: monospace; font-size: 15px; color: #C07D63; font-weight: bold;">{ref}</span></p>
            <p style="margin: 0 0 6px 0;"><strong>Suite Preference:</strong> {room_pref}</p>
            <p style="margin: 0;"><strong>Liability Waiver Verified:</strong> E-Signed by {waiver_signed_by}</p>
        </div>

        <h3 style="font-size: 15px; color: #5C6B5E; margin: 24px 0 8px 0; text-transform: uppercase; letter-spacing: 1px;">What Happens Next</h3>
        <p style="font-size: 14px; margin: 0 0 14px 0; color: #2D3E35;">
            Over the next 24 to 48 hours, Kareena and Armaan will personally review your dietary requirements, movement preferences, and personal intentions to coordinate your suite placement and discuss your restorative itinerary.
        </p>

        <p style="font-size: 14px; margin: 20px 0 0 0; color: #2D3E35;">
            If you have any immediate questions, reply directly to this email or reach us at <a href="mailto:kareena@grandtravelcruise.com" style="color: #C07D63;">kareena@grandtravelcruise.com</a> &amp; <a href="mailto:armaan@grandtravelcruise.com" style="color: #C07D63;">armaan@grandtravelcruise.com</a>.
        </p>

        <div style="margin-top: 32px; padding-top: 20px; border-top: 1px solid #E5DDD0;">
            <p style="font-size: 14px; margin: 0; color: #2D3E35;">
                With gratitude and warm calm,<br />
                <strong style="color: #2D3E35;">Kareena Islam, BSN, RN, RYT &amp; Armaan Islam</strong><br />
                <span style="font-size: 12px; color: #738475;">Co-Founders, KAI Wellness Retreats &bull; Grand Travel &amp; Cruise</span>
            </p>
        </div>
    </div>
    """

    success_admin = False
    success_guest = False
    guest_provider = "simulated"

    if is_live:
        admin_res = send_email_with_smtp_fallback(
            to_emails=founder_recipients,
            subject=f"[New KAI Inquiry] {raw_title} - {raw_name} ({raw_ref})",
            html_body=admin_html,
            from_email=from_admin,
            display_name="KAI Sanctuary Reservations",
            force_live=True,
            reply_to=raw_guest_email or None,
        )
        success_admin = bool(admin_res.get("delivered"))

        if raw_guest_email:
            guest_res = send_email_with_smtp_fallback(
                to_emails=[raw_guest_email],
                subject=f"Your KAI Sanctuary Reservation Inquiry for {raw_title} [Ref: {raw_ref}]",
                html_body=guest_html,
                from_email=from_concierge,
                display_name="KAI Concierge Desk",
                force_live=True,
                reply_to=settings.RESEND_REPLY_TO_EMAIL,
            )
            success_guest = bool(guest_res.get("delivered"))
            guest_provider = str(guest_res.get("provider") or "resend")
            if not success_guest and founder_recipients and settings.ENVIRONMENT != "production" and settings.RESEND_API_KEY:
                try:
                    mirror_payload = {
                        "from": from_concierge,
                        "to": founder_recipients,
                        "subject": _sanitize_header_value(f"[CUSTOMER CONFIRMATION: {raw_guest_email}] Your KAI Reservation for {raw_title} [Ref: {raw_ref}]"),
                        "html": f'''
                            <div style="background-color: #FFF3CD; border: 1px solid #FFEEBA; color: #856404; padding: 14px 18px; border-radius: 8px; margin-bottom: 24px; font-family: sans-serif; font-size: 13px; line-height: 1.5;">
                                <strong>Customer Delivery Notice:</strong> In production, sent from the verified domain (<code>kaiwellnessretreats.com</code>), this confirmation is delivered directly to the customer (<code>{guest_email}</code>). In testing sandbox mode, Resend delivers this customer copy here to <code>{founder_recipients[0]}</code> so you can review the exact layout and reference code.
                            </div>
                        ''' + guest_html,
                    }
                    mirror_reply_to = _clean_reply_to(settings.RESEND_REPLY_TO_EMAIL)
                    if mirror_reply_to:
                        mirror_payload["reply_to"] = mirror_reply_to
                    mirror_res = requests.post(
                        "https://api.resend.com/emails",
                        json=mirror_payload,
                        headers={
                            "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                            "Content-Type": "application/json",
                        },
                        timeout=8,
                    )
                    if mirror_res.status_code in (200, 201):
                        logger.info("[Resend Fallback] Delivered customer confirmation preview to the founders")
                except Exception as e:
                    logger.error(f"[Resend Mirror Exception] Error mirroring confirmation to founders: {e}")
    else:
        # Simulated Dispatch (development or API key absent)
        logger.info(
            f"[Email Simulation] Founder Alert routed to {founder_recipients} for {ref} - {guest_name} ({retreat_title})"
        )
        if guest_email:
            logger.info(
                f"[Email Simulation] Guest Confirmation dispatched to {guest_email} [Ref: {ref}] for {retreat_title}"
            )
        success_admin = True
        success_guest = True

    # 3. Stage ActionDraft for CRM Audit and Review
    try:
        from backend.database import SessionLocal
        from backend.models import ActionDraft

        db = SessionLocal()
        try:
            delivery_label = (
                f"Dispatched via {guest_provider.upper()}"
                if success_guest and is_live
                else "Simulated / Staged"
            )
            draft_content = (
                f"Guest Sanctuary Confirmation for {raw_name} [{raw_ref}]\n"
                f"Sanctuary: {raw_title}\n"
                f"Dates: {retreat_dates}\n"
                f"Suite Preference: {room_pref}\n"
                f"Waiver Verified: {waiver_signed_by} ({waiver_signed_at})\n"
                f"Recipient: {raw_guest_email}\n"
                f"Delivery Status: {delivery_label}\n\n"
                f"Notice: Kareena and Armaan will personally reach out within 24–48 hours."
            )
            new_draft = ActionDraft(
                type="guest_email_confirmation",
                guest_name=raw_name,
                recipient_email=raw_guest_email,
                content=draft_content,
                status="sent" if success_guest and is_live else "pending_review",
            )
            db.add(new_draft)
            db.commit()
            logger.info(f"Recorded guest email confirmation draft for {ref} (status={new_draft.status})")
        except Exception as e:
            logger.error(f"Error staging guest email draft: {e}")
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Database error while staging email draft: {e}")

    return success_admin or success_guest


def send_flight_request_alert(request_data: dict) -> bool:
    """
    Sends the Flight Desk alert for a new flight request to the founders (kareena@ & armaan@grandtravelcruise.com).
    Reply-To is the guest, so a reply from the founders goes straight to them. No email goes to the guest.
    Returns True when the alert was delivered (or simulated outside live mode).
    """
    # Keep the raw values for headers; everything shown in the HTML body is escaped.
    raw_guest_email = request_data.get("email")
    raw_guest_name = request_data.get("guest_name") or "Sanctuary Guest"
    raw_dep_airport = request_data.get("departure_airport") or "TBD"
    safe = {k: html.escape(v, quote=True) if isinstance(v, str) else v for k, v in request_data.items()}
    guest_name = safe.get("guest_name") or "Sanctuary Guest"
    guest_email = safe.get("email")
    dep_airport = safe.get("departure_airport") or "TBD"
    cabin_class = safe.get("cabin_class") or "business"
    pref_airline = safe.get("preferred_airline") or "Host Agency Preferred Partner"
    special_requests = safe.get("special_requests") or "None specified"
    booking_ref = safe.get("booking_reference") or "Direct Flight Inquiry"

    founder_recipients = _get_founder_recipients()

    is_live = approved_email_is_sent()

    from_concierge = (
        settings.RESEND_CONCIERGE_FROM_EMAIL
        or settings.RESEND_FROM_EMAIL
        or "Grand Travel Flight Desk <concierge@kaiwellnessretreats.com>"
    )

    desk_html = f"""
    <div style="font-family: 'Georgia', serif; color: #2D3E35; max-width: 600px; margin: 0 auto; padding: 28px; background-color: #FAF7F2; border: 1px solid #E5DDD0; border-radius: 12px;">
        {_reply_goes_to_guest_notice(guest_email)}
        <span style="font-size: 11px; letter-spacing: 2px; text-transform: uppercase; color: #5C6B5E; font-weight: 600;">Grand Travel &amp; Cruise Flight Desk</span>
        <h2 style="color: #2D3E35; margin: 6px 0 16px 0; font-size: 22px;">New VIP Flight &amp; Transfer Request</h2>
        <p><strong>Passenger:</strong> {guest_name}</p>
        <p><strong>Email:</strong> {guest_email}</p>
        <p><strong>Departure Airport:</strong> {dep_airport}</p>
        <p><strong>Cabin Class:</strong> {cabin_class.title()}</p>
        <p><strong>Preferred Airline:</strong> {pref_airline}</p>
        <p><strong>Booking Reference:</strong> {booking_ref}</p>
        <p><strong>Special Requests:</strong> {special_requests}</p>
        <hr style="border: none; border-top: 1px solid #E5DDD0; margin: 18px 0;" />
        <p style="font-size: 11px; color: #738475;">Funjet 500 Club Host Agency Desk &bull; Grand Travel &amp; Cruise</p>
    </div>
    """

    if not is_live:
        logger.info(f"[Flight Desk Simulation] Desk Alert to {founder_recipients} ({raw_dep_airport}, {cabin_class})")
        return True

    res = send_email_with_smtp_fallback(
        to_emails=founder_recipients,
        subject=f"[Grand Travel Flight Desk] VIP Request: {raw_guest_name} ({raw_dep_airport})",
        html_body=desk_html,
        from_email=from_concierge,
        display_name="Grand Travel Flight Desk",
        force_live=True,
        reply_to=raw_guest_email or None,
    )
    if not res.get("delivered"):
        logger.error(f"[Flight Desk] Founder alert not delivered for {raw_guest_email}: {res.get('error')}")
    return bool(res.get("delivered"))
