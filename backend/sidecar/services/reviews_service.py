from typing import List, Optional, Dict, Any, Tuple
from sqlalchemy.orm import Session
from backend.sidecar.models import DestinationReview, generate_uuid_str
from backend.models import ActionDraft


def analyze_somatic_sentiment(text: str, rating: float = 5.0) -> Tuple[float, float, float, str]:
    """
    Evaluates guest feedback across three clinical and somatic axes:
    1. Deep Sleep Score (0 - 100)
    2. Acoustic Quietude Score (0 - 100)
    3. Clinical Attentiveness Score (0 - 100)
    Returns: (deep_sleep_score, quietude_score, clinical_attentiveness_score, sentiment_label)
    """
    lower = text.lower()

    # Sleep keywords
    sleep_words = ["sleep", "rest", "rested", "woke", "wake", "bed", "dream", "circadian", "melatonin", "unbroken", "peaceful night"]
    sleep_hits = sum(1 for w in sleep_words if w in lower)
    deep_sleep = min(100.0, 85.0 + (sleep_hits * 3.5) + ((rating - 3.0) * 4.0))

    # Quietude keywords
    quiet_words = ["quiet", "still", "peace", "silence", "calm", "waves", "birds", "nature", "serene", "tranquil", "breeze"]
    quiet_hits = sum(1 for w in quiet_words if w in lower)
    quietude = min(100.0, 88.0 + (quiet_hits * 3.0) + ((rating - 3.0) * 3.5))

    # Clinical attentiveness keywords
    care_words = ["nurse", "kareena", "care", "attentive", "kind", "gentle", "listen", "guided", "safe", "felt held", "thoughtful"]
    care_hits = sum(1 for w in care_words if w in lower)
    clinical = min(100.0, 90.0 + (care_hits * 3.0) + ((rating - 3.0) * 3.0))

    if deep_sleep >= 95.0 and quietude >= 95.0:
        label = "DEEPLY_RESTORATIVE"
    elif clinical >= 95.0:
        label = "HELD_WITH_CARE"
    else:
        label = "PEACEFUL_RENEWAL"

    return round(deep_sleep, 1), round(quietude, 1), round(clinical, 1), label


def normalize_sanctuary_slug(slug: Optional[str]) -> Optional[str]:
    if not slug or slug.upper() == "ALL":
        return None
    s = slug.lower().strip().replace("_", "-")
    if "puerto" in s or "vallarta" in s or "marival" in s:
        return "puerto-vallarta"
    if "cozumel" in s:
        return "cozumel"
    if "nosara" in s:
        return "nosara"
    if "amalfi" in s:
        return "amalfi"
    if "bali" in s or "ubud" in s:
        return "bali"
    if "riviera" in s or "maya" in s:
        return "riviera-maya"
    return s


def get_sanctuary_reviews(
    db: Session,
    sanctuary_slug: Optional[str] = None
) -> List[DestinationReview]:
    """
    Retrieves published verified guest reflections for a given sanctuary or all retreats.
    """
    query = db.query(DestinationReview).filter(DestinationReview.status == "PUBLISHED")
    norm_slug = normalize_sanctuary_slug(sanctuary_slug)
    if norm_slug:
        query = query.filter(DestinationReview.sanctuary_slug == norm_slug)
    return query.order_by(DestinationReview.created_at.desc()).all()


def process_inbound_review_webhook(
    db: Session,
    payload: Dict[str, Any]
) -> DestinationReview:
    """
    Processes inbound verified guest review webhook from guest survey or retreat check-out.
    """
    sanctuary_slug = payload.get("sanctuary_slug", "cozumel-2027").lower()
    guest_name = payload.get("guest_name", "Anonymous Guest")
    stay_dates = payload.get("stay_dates", "Recent Retreat")
    rating = float(payload.get("rating", 5.0))
    comment = payload.get("comment", "")

    sleep_score, quiet_score, care_score, label = analyze_somatic_sentiment(comment, rating)

    review = DestinationReview(
        id=generate_uuid_str(),
        sanctuary_slug=sanctuary_slug,
        guest_name=guest_name,
        stay_dates=stay_dates,
        overall_rating=rating,
        deep_sleep_score=sleep_score,
        quietude_score=quiet_score,
        clinical_attentiveness_score=care_score,
        review_text=comment,
        sentiment_label=label,
        source="WEBHOOK",
        status="PENDING_REVIEW"
    )
    db.add(review)

    # Stage ActionDraft for founder review and 1-click publication
    draft = ActionDraft(
        type="guest_reflection",
        guest_name=guest_name,
        content=(
            f"New guest review ({sanctuary_slug.replace('-', ' ').title()})\n"
            f"Guest: {guest_name} ({stay_dates})\n"
            f"Rating: {rating}/5\n"
            f"Review: \"{comment}\"\n\n"
            f"Approving this publishes the review on the website."
        ),
        status="pending_review",
        target_entity_type="destination_reviews",
        target_entity_id=review.id,
    )
    db.add(draft)

    db.commit()
    db.refresh(review)
    return review
