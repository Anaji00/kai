from typing import List, Optional, Dict, Any
from sqlalchemy.orm import Session
from backend.sidecar.models import CuratedDiningSpot, generate_uuid_str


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


def search_dining_spots(
    db: Session,
    sanctuary_slug: Optional[str] = None,
    dietary_tags: Optional[List[str]] = None,
    cuisine_type: Optional[str] = None,
    max_distance_km: Optional[float] = None
) -> List[CuratedDiningSpot]:
    """
    Search curated sanctuary dining spots with multi-tag dietary filters.
    """
    query = db.query(CuratedDiningSpot)

    norm_slug = normalize_sanctuary_slug(sanctuary_slug)
    if norm_slug:
        query = query.filter(CuratedDiningSpot.sanctuary_slug == norm_slug)

    if cuisine_type and cuisine_type.strip():
        query = query.filter(CuratedDiningSpot.cuisine_type.ilike(f"%{cuisine_type}%"))

    if max_distance_km:
        query = query.filter(CuratedDiningSpot.distance_from_villa_km <= max_distance_km)

    results = query.order_by(CuratedDiningSpot.distance_from_villa_km.asc()).all()

    # Filter in-memory for JSON dietary_tags
    if dietary_tags:
        filtered = []
        target_tags = set(t.lower() for t in dietary_tags)
        for spot in results:
            spot_tags = set(t.lower() for t in (spot.dietary_tags or []))
            if target_tags.issubset(spot_tags):
                filtered.append(spot)
        return filtered

    return results


def create_dining_spot(db: Session, data: Dict[str, Any]) -> CuratedDiningSpot:
    """
    Adds a newly discovered farm-to-table or wellness cafe to the sanctuary collection.
    """
    spot = CuratedDiningSpot(
        id=generate_uuid_str(),
        sanctuary_slug=data["sanctuary_slug"].lower(),
        name=data["name"],
        cuisine_type=data["cuisine_type"],
        dietary_tags=data.get("dietary_tags", []),
        distance_from_villa_km=data.get("distance_from_villa_km", 2.0),
        description=data["description"],
        nurse_notes=data.get("nurse_notes", ""),
        price_tier=data.get("price_tier", "$$$"),
        reservation_required=data.get("reservation_required", "CONCIERGE_HANDLED"),
        lat=data.get("lat"),
        lon=data.get("lon")
    )
    db.add(spot)
    db.commit()
    db.refresh(spot)
    return spot


def seed_default_dining_if_empty(db: Session) -> None:
    """
    Seeds baseline curated dining spots across all retreats.
    Ensures Puerto Vallarta (2027 flagship) is always seeded.
    """
    existing_slugs = set(s.sanctuary_slug for s in db.query(CuratedDiningSpot).all())
    spots_to_add = []

    if "puerto-vallarta" not in existing_slugs and "puerto-vallarta-2027" not in existing_slugs:
        spots_to_add.extend([
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Melange Armony",
                cuisine_type="Mexican, seafood",
                dietary_tags=["Gluten-Free", "Dairy-Free", "Organic", "Anti-Inflammatory", "Fresh Catch"],
                distance_from_villa_km=0.1,
                description="At the hotel, with a view of Banderas Bay. Fish and local dishes.",
                nurse_notes="Closest option for a group dinner.",
                price_tier="$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=20.7356,
                lon=-105.3887
            ),
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Punta de Mita seafood terrace",
                cuisine_type="Seafood",
                dietary_tags=["Gluten-Free", "Low-Histamine", "Organic", "Fresh Catch"],
                distance_from_villa_km=2.5,
                description="Open-air terrace with fresh fish and local vegetables.",
                nurse_notes="Ask the kitchen about allergies when booking.",
                price_tier="$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=20.7720,
                lon=-105.5260
            ),
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Sayulita garden cafe",
                cuisine_type="Vegetarian",
                dietary_tags=["Ayurvedic", "Gluten-Free", "Dairy-Free", "Plant-Forward", "Organic"],
                distance_from_villa_km=14.2,
                description="Garden cafe with vegetarian plates, cacao drinks and soups.",
                nurse_notes="Good for vegetarians.",
                price_tier="$$",
                reservation_required="NO",
                lat=20.8690,
                lon=-105.4410
            )
        ])

    if "nosara" not in existing_slugs:
        spots_to_add.extend([
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="nosara",
                name="La Luna",
                cuisine_type="Mediterranean",
                dietary_tags=["Gluten-Free", "Dairy-Free", "Organic", "Anti-Inflammatory", "Fresh Catch"],
                distance_from_villa_km=1.8,
                description="Beachfront restaurant at Playa Pelada with fish and local produce.",
                nurse_notes="Good for a sunset dinner. Book ahead.",
                price_tier="$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=9.9830,
                lon=-85.6710
            ),
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="nosara",
                name="LuvBurger",
                cuisine_type="Vegan",
                dietary_tags=["Gluten-Free", "Dairy-Free", "Low-FODMAP", "Plant-Forward", "Organic"],
                distance_from_villa_km=2.4,
                description="Casual vegan cafe with bowls and burgers.",
                nurse_notes="Good for vegans and a quick lunch.",
                price_tier="$$",
                reservation_required="NO",
                lat=9.9750,
                lon=-85.6620
            )
        ])

    if "amalfi" not in existing_slugs:
        spots_to_add.append(
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="amalfi",
                name="Ristorante Da Gemma",
                cuisine_type="Italian, seafood",
                dietary_tags=["Gluten-Free", "Organic", "Anti-Inflammatory", "Fresh Catch"],
                distance_from_villa_km=3.2,
                description="Terrace restaurant with local fish and pasta.",
                nurse_notes="Book ahead in high season.",
                price_tier="$$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=40.6350,
                lon=14.6040
            )
        )

    if "bali" not in existing_slugs:
        spots_to_add.append(
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="bali",
                name="Moksa",
                cuisine_type="Vegetarian",
                dietary_tags=["Ayurvedic", "Gluten-Free", "Dairy-Free", "Plant-Forward", "Organic"],
                distance_from_villa_km=4.1,
                description="Restaurant with its own vegetable garden in Ubud.",
                nurse_notes="Good for vegetarians and vegans.",
                price_tier="$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=-8.5020,
                lon=115.2480
            )
        )

    if "riviera-maya" not in existing_slugs and "riviera_maya" not in existing_slugs:
        spots_to_add.append(
            CuratedDiningSpot(
                id=generate_uuid_str(),
                sanctuary_slug="riviera-maya",
                name="Chaya Garden",
                cuisine_type="Mexican, wood-fired",
                dietary_tags=["Gluten-Free", "Dairy-Free", "Organic", "Anti-Inflammatory"],
                distance_from_villa_km=3.8,
                description="Wood-fired local dishes near Tulum.",
                nurse_notes="Ask the kitchen about allergies when booking.",
                price_tier="$$$",
                reservation_required="CONCIERGE_HANDLED",
                lat=20.2180,
                lon=-87.4590
            )
        )

    if spots_to_add:
        db.add_all(spots_to_add)
        db.commit()
