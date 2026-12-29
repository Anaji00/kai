import logging
from sqlalchemy.orm import Session
from backend.models import ActionDraft

logger = logging.getLogger("kai_automation_generators")

def generate_flight_chauffeur_draft(db: Session, guest_name: str, flight_details: str):
    content = f"Flight delay for {guest_name}. {flight_details}\n\nPlease move the airport pickup to match the new arrival time."
    draft = ActionDraft(
        type="flight_delay_chauffeur_update",
        guest_name=guest_name,
        content=content
    )
    db.add(draft)
    db.commit()
    logger.info("Generated flight draft")

def generate_whatsapp_concierge_draft(db: Session, guest_name: str, intention: str):
    content = f"Hi {guest_name},\n\nYou told us you are hoping for '{intention}' from this trip. Is there anything we can do to help with that while you are here?"
    draft = ActionDraft(
        type="whatsapp_concierge",
        guest_name=guest_name,
        content=content
    )
    db.add(draft)
    db.commit()
    logger.info("Generated whatsapp draft")

def generate_packing_dossier_draft(db: Session, guest_name: str, location: str):
    content = f"Packing list for {guest_name}\nDestination: {location}\n\n- Passport, with at least 6 months left on it\n- Light layers for the evening\n- Two swimsuits\n- Sunscreen and comfortable shoes\n- Any medicine you take, in its original packaging"
    draft = ActionDraft(
        type="packing_dossier",
        guest_name=guest_name,
        content=content
    )
    db.add(draft)
    db.commit()
    logger.info("Generated packing draft")

def generate_post_retreat_integration_draft(db: Session, guest_name: str):
    content = f"Dear {guest_name},\n\nIt has been two weeks since your trip. How are you, and how was it for you?\n\nIf anything is still open, reply to this email and we will help.\n\nWarm regards,\nThe KAI team"
    draft = ActionDraft(
        type="post_retreat_integration",
        guest_name=guest_name,
        content=content
    )
    db.add(draft)
    db.commit()
    logger.info("Generated post-retreat draft")


def generate_guest_companion_invitation_draft(
    db: Session,
    guest_name: str,
    email: str,
    phone: str | None,
    portal_url: str,
    sanctuary_name: str,
    sanctuary_slug: str = "cozumel-2027",
) -> ActionDraft:
    """
    The message that sends a guest the link to their trip page. It waits for review.
    """
    first_name = guest_name.split()[0] if guest_name else "Guest"
    content = (
        f"Hi {first_name},\n\n"
        f"Your trip page for {sanctuary_name} is ready:\n"
        f"{portal_url}\n\n"
        f"You will find the schedule, a packing list, the weather and your airport pickup details there. "
        f"You can also tell us about flight changes.\n\n"
        f"Warm regards,\nKareena Islam\nKAI Wellness Retreats"
    )
    draft = ActionDraft(
        type="guest_companion_invitation",
        guest_name=guest_name,
        recipient_email=email,
        recipient_phone=phone,
        content=content
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    logger.info(f"Staged guest_companion_invitation draft {draft.id}")
    return draft


def generate_guest_flight_update_draft(
    db: Session,
    guest_name: str,
    flight_number: str,
    delay_minutes: int,
    gate: str | None = None,
    notes: str | None = None,
    phone: str | None = None,
) -> ActionDraft:
    """
    Stages an ActionDraft when a guest reports a flight delay or gate change via their companion PWA.
    It waits for review.
    """
    gate_info = f" (Gate {gate})" if gate else ""
    notes_info = f"\nGuest's note: {notes}" if notes else ""
    content = (
        f"Flight change reported by the guest\n"
        f"Guest: {guest_name}\n"
        f"Flight: {flight_number}{gate_info}\n"
        f"Delay: {delay_minutes} minutes"
        f"{notes_info}\n\n"
        f"Please move the airport pickup by {delay_minutes} minutes."
    )
    draft = ActionDraft(
        type="flight_delay_chauffeur_update",
        guest_name=guest_name,
        recipient_phone=phone,
        content=content
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    logger.info(f"Staged flight update draft {draft.id}")
    return draft


def generate_culinary_refinement_draft(
    db: Session,
    guest_name: str,
    dietary_tags: list,
    allergies: str | None = None,
    special_chef_notes: str | None = None,
) -> ActionDraft:
    """
    Stages an ActionDraft when a guest refines their dietary preferences or food allergies.
    It waits for review.
    """
    tags_str = ", ".join(dietary_tags) if dietary_tags else "None given"
    allergies_str = f"\nAllergies: {allergies}" if allergies else ""
    notes_str = f"\nNote for the kitchen: {special_chef_notes}" if special_chef_notes else ""
    content = (
        f"Food preferences changed by the guest\n"
        f"Guest: {guest_name}\n"
        f"Diet: {tags_str}"
        f"{allergies_str}{notes_str}\n\n"
        f"Approving this updates the guest's profile. Tell the kitchen as well."
    )
    draft = ActionDraft(
        type="clinical_dietary_refinement",
        guest_name=guest_name,
        content=content
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    logger.info(f"Staged culinary refinement draft {draft.id}")
    return draft

