"""
The destinations, restaurants, routes and suppliers were seeded in heavy wellness wording, along with reviews and airport
transfers of people who do not exist. This brings rows that are still exactly as seeded to the plain wording used now.
Rows staff have edited no longer match and stay as they are.

The suppliers and partner studios that came with the software do not exist either. They are taken off every list as long as
they still carry both contact details they came with. Suppliers and studios added by staff are never touched.
"""
import hashlib
import json
from typing import Any

from sqlalchemy.orm import Session

from backend.models import ActionDraft
from backend.sidecar import models
from backend.sidecar.services.emergency_care import EMERGENCY_CARE

# Model and column, then the first 16 digits of the old text's SHA-1 with the text that replaces it.
PLAIN_TEXTS = {
    "VendorSupplierRecord": {
        "contact_name": {
            "bad2b20104d0c2c2": "Air desk",
            "19d3a0f16f401238": "Wayan Putra",
        },
        "service_description": {
            "186f8e97aa98667c": "Our partner travel agency. Books flights, seats and cruises, and follows flight changes.",
            "ea31831a2ab6fdec": "Airport pickup and transfers from Liberia (LIR) to Nosara.",
            "f21f76c2965e02d5": "Catering for groups, including gluten-free and dairy-free menus.",
            "3a2d01fe4534e6c4": "Sound bath sessions for groups in Ubud.",
            "0d6aca5d57f48167": "Herbal teas and natural body products from Ravello.",
            "00929694c3d58be8": "Emergency clinic in Nosara, open 24 hours.",
            "26410e0f4529aa9d": "Guided cenote visits for private groups.",
        },
        "clinical_relevance": {
            "144455b8d25828ad": None,
            "f7940300dca64fc8": None,
            "18c0418fca2c14ad": None,
            "88aea9648b0183e1": None,
            "bd1c60b4645f4ad5": None,
            "e89652f088c44cfb": "Emergency contact for guests staying in Nosara.",
            "dc7a4cd1563249d2": None,
        },
        "name": {
            "158abb831a37aed0": "Carlos Mendez Airport Transfers",
        },
    },
    "CuratedDiningSpot": {
        "name": {
            "320c45389f8825f1": "Melange Armony",
            "6cee36ea00030d87": "Punta de Mita seafood terrace",
            "45d3b01aea1e392f": "Sayulita garden cafe",
            "2a42bb5bd95c405d": "La Luna",
            "4b6cf521b59bb777": "LuvBurger",
            "125b1ea5dd9a4ef4": "Ristorante Da Gemma",
            "772571c8419c45e2": "Moksa",
            "29c1b36b93d0e573": "Chaya Garden",
        },
        "cuisine_type": {
            "ea6c7bfec57d798b": "Mexican, seafood",
            "f0c83193a00bf463": "Seafood",
            "9640bdf2db62aa0f": "Vegetarian",
            "bd7ea90d30e6208e": "Mediterranean",
            "02d8c3d2ca5be4a8": "Vegan",
            "1454cdff43b93111": "Italian, seafood",
            "12ca9be002a71c7e": "Vegetarian",
            "276644f5fbbdbd71": "Mexican, wood-fired",
        },
        "description": {
            "5a01bb1b0432af20": "At the hotel, with a view of Banderas Bay. Fish and local dishes.",
            "ecc35428968ae640": "Open-air terrace with fresh fish and local vegetables.",
            "9269742eca2ebdef": "Garden cafe with vegetarian plates, cacao drinks and soups.",
            "3a18e87f17bdc1ed": "Beachfront restaurant at Playa Pelada with fish and local produce.",
            "4d787eff5099382c": "Casual vegan cafe with bowls and burgers.",
            "3a1a4d8e1bbba80c": "Terrace restaurant with local fish and pasta.",
            "09db1b9801ee1fc6": "Restaurant with its own vegetable garden in Ubud.",
            "e507ac09e890091d": "Wood-fired local dishes near Tulum.",
        },
        "nurse_notes": {
            "dff0126a37915195": "Closest option for a group dinner.",
            "308c5c4b0a1e5655": "Ask the kitchen about allergies when booking.",
            "a93496bc6faeed86": "Good for vegetarians.",
            "fc1fa652b73b90e5": "Good for a sunset dinner. Book ahead.",
            "849b69091f418601": "Good for vegans and a quick lunch.",
            "709dffddd09596ce": "Book ahead in high season.",
            "68ae07bd974c2097": "Good for vegetarians and vegans.",
            "44f32506a04248f9": "Ask the kitchen about allergies when booking.",
        },
    },
    "SanctuaryRoute": {
        "destination_name": {
            "d190808dede4474d": "Marival Armony, Banderas Bay",
            "626bad3fbb8e3ce8": "Nosara",
            "f2896f89eb45912b": "Amalfi Coast",
            "10c10d9da69ce213": "Ubud",
            "59aa431d25a0221f": "Riviera Maya",
        },
        "scenic_description": {
            "0c9a23e613c3a86f": "About 35 minutes along the coast of Banderas Bay.",
            "6538280d0b9f9ef5": "A little over 2 hours. The last part is unpaved.",
            "ff53e53d4a144b09": "About 75 minutes on the coast road, longer in summer traffic.",
            "8c47861d601e95e4": "About 70 minutes from the airport to Ubud.",
            "175686681ac9cd54": "About 85 minutes on the highway south from Cancún.",
        },
        "recommended_vehicle": {
            "aacb60b8d7d520ce": "Van or SUV",
            "e443ad85d1a8437b": "4WD SUV",
            "9ecfa1463a4b12d3": "Van or car",
            "99fdacc59e81c3cf": "Van or SUV",
            "f1f1d9661a9c18db": "SUV or van",
        },
        "road_conditions": {
            "ba17c45eec251091": "Paved highway",
            "4250ea2005b0ea96": "Paved highway, then a dirt road",
            "758859af01f48734": "Paved, narrow and winding",
            "87ad3ad62bf37b79": "Paved road",
            "bd5155a35e80067f": "Paved highway",
        },
    },
    "SomaticPointOfInterest": {
        "name": {
            "97d063e9a8d4a4f9": "Melange Spa at Marival Armony",
            "2faad4a7f9e63034": "Banderas Bay whale lookout",
            "809a080c2f9896a3": "Wixárika (Huichol) cacao circle",
            "009e8dab37f14751": "Mala Noche waterfall",
            "f25e0af8245832fc": "Playa Pelada sunset lookout",
        },
        "description": {
            "f23d3b1e3939a716": "Spa with warm and cool pools and a steam room.",
            "2211f2ef8b4ccdce": "Lookout over the bay. Humpback whales pass in winter.",
            "4ab17ccffa0e84bf": "Local storytelling and cacao tasting.",
            "358dd10ef62e13e4": "Freshwater pool and waterfall in the forest.",
            "81368b685b4a53df": "Open view over the Pacific.",
        },
        "vagus_nerve_benefit": {
            "5aa6e4094937173f": "A good first stop after a long flight.",
            "2e48e0e1436278a4": "A good place to watch the sunset.",
            "6b3d827c46b53b44": "A cultural activity for the whole group.",
            "5b8d65bdf61d85ad": "A short walk and a swim.",
            "fe0eac5f50ee0229": "A good place to end the day.",
        },
        "ideal_visiting_time": {
            "82515ad59d8ade2a": "5:15 PM – 6:15 PM",
            "16cd8325f10c22ed": "7:00 AM – 8:30 AM",
            "94669051c7e4e1bb": "Early morning",
            "04fa820b76330d3d": "5:15 PM – 6:00 PM",
        },
    },
    "DestinationGuide": {
        "country": {
            "4daef65c5c1d90c1": "Mexico (Banderas Bay, Marival Armony)",
            "416c5b2ee43e1801": "Costa Rica (Nicoya Peninsula)",
        },
        "temple_customs": {
            "33f301f4202f3131": "Ask before taking photos of artisans or ceremonies. Tipping is customary.",
            "ebd7e68fbae5be3b": "Relaxed beach town. Take your shoes off indoors when others do.",
            "1f21619ae58a6f7e": "Cover shoulders and knees in churches.",
            "ee2da940033322e9": "Wear a sarong and cover your shoulders in temples and at holy springs.",
            "3fb2281b72002e91": "Only biodegradable sunscreen is allowed in the cenotes.",
        },
        "packing_checklist": {
            "196fdf8e49d02091": ["2 or 3 sets of light, comfortable clothes for classes and walks", "1 light layer for the evening", "2 swimsuits", "Reef-safe sunscreen, sunglasses and a sun hat", "Walking sandals and beach shoes", "Valid passport and reusable insulated water bottle"],
            "a0ff5425a9be599a": ["Light cotton or linen clothes", "Reef-safe mineral sunscreen (non-nano zinc oxide)", "Sandals", "Refillable water bottle", "Light rain jacket", "Your medicines in their original packaging"],
            "71963456b8c84485": ["Walking shoes with good grip for the stairs", "Light layers for sun and cooler evenings", "Sunglasses and a sun hat", "Swimwear"],
            "b0fef243b4584864": ["Light clothes that cover knees and shoulders", "Insect repellent", "Shoes that are easy to take off", "A small bag for day trips"],
            "bb4648b210c0ceb2": ["Biodegradable sunscreen", "Water shoes", "1 light layer for the evening", "Light, comfortable clothes"],
        },
        # Hospitals and phone numbers nobody had checked.
        "emergency_clinic_distance": {
            "9fa74a3a1e5a681c": EMERGENCY_CARE["puerto-vallarta"].line,
            "89709ca9c708f494": EMERGENCY_CARE["nosara"].line,
            "fcdc1a7983a45a13": EMERGENCY_CARE["puerto-vallarta"].line,
            "701d41214748e1e8": EMERGENCY_CARE["nosara"].line,
            "906e1b8086b2db1e": EMERGENCY_CARE["amalfi"].line,
            "3bb9b807eec22362": EMERGENCY_CARE["bali"].line,
            "d0092ddb2b188f0b": EMERGENCY_CARE["riviera-maya"].line,
        },
        "local_concierge_phone": {
            "fa5822902c4cd33c": "Not on file",
            "9f8cb5c07ac13043": "Not on file",
            "cf18b4e36c27f7de": "Not on file",
            "5c61743fc80b4d6f": "Not on file",
            "00796eb1792cdb3b": "Not on file",
        },
    },
}

# The reviews that came with the software.
INVENTED_REVIEWS = {
    "0c4a6cc52bc92b45",
    "54ddec53488d2a0e",
    "66200836d6693fba",
    "6b5265ffeb8b5d0a",
    "93e1cd6673ace38c",
    "e9e45ddba3040771",
}

# The two transfers the travel page used to add by itself: guest and flight.
INVENTED_TRANSFERS = {("Julian Sterling", "DL 1928"), ("Sarah Jenkins", "AA 1244")}


# Suppliers and studios that came with the software or its sample data: email and phone.
INVENTED_SUPPLIERS = {
    ("airdesk@grandtravel.com", "+1-800-555-0188"),
    ("transfers@nosaraprivate.cr", "+506-8888-0192"),
    ("kitchen@harmonynosara.com", "+506-8777-0144"),
    ("sacredsound@ubudalchemy.id", "+62-361-9988-02"),
    ("farmacia@ravelloherbal.it", "+39-089-857-011"),
    ("clinicaldirector@clinicanosara.cr", "+506-2682-0199"),
    ("tulum@cenotebiological.mx", "+52-984-888-0233"),
    ("dispatch@guanacaste-chauffeur.cr", "+506 2682-0199"),
    ("booking@amalfi-limousine-ncc.it", "+39 081 555-0911"),
    ("airdesk@grandtravelcruise.com", "+1 (800) 555-GRND"),
    ("kitchen@nosara-hearth-organic.cr", "+506 2682-0455"),
    ("aria@pacificalchemy-sound.com", "+506 8899-0122"),
    ("urgencias@nosaramedical.cr", "+506 2682-1212"),
}
INVENTED_STUDIOS = {
    ("elena@riveroaksreformer.com", "+1 713-555-0142"),
    ("marcus@ateliersoundaustin.com", "+1 512-555-0188"),
    ("drcole@prestonhollowlongevity.com", "+1 214-555-0199"),
    ("chloe@sohomovement.com", "+1 212-555-0164"),
    ("julian@goldcoastrestorative.com", "+1 312-555-0173"),
    ("sarah@brentwoodhealthcircle.com", "+1 310-555-0155"),
    ("dr.vance@riveroakslongevity.com", "+1 (713) 555-0918"),
    ("julian@soco-sound-atx.com", "+1 (512) 555-0322"),
    ("elena@tribeca-neurology.com", "+1 (212) 555-0844"),
}


def _mark(value: Any) -> str:
    written = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return hashlib.sha1(written.encode()).hexdigest()[:16]


def refresh_seeded_texts(db: Session) -> int:
    """Returns how many rows changed. Invented rows are kept with the status SAMPLE, which no screen shows."""
    changed = 0
    for model_name, columns in PLAIN_TEXTS.items():
        for row in db.query(getattr(models, model_name)):
            marks = {column: _mark(getattr(row, column)) for column in columns}
            stale = [column for column, mark in marks.items() if mark in columns[column]]
            for column in stale:
                setattr(row, column, columns[column][marks[column]])
            changed += bool(stale)
    for review in db.query(models.DestinationReview).filter(models.DestinationReview.status != "SAMPLE"):
        if _mark(review.review_text) in INVENTED_REVIEWS:
            review.status = "SAMPLE"
            changed += 1
    for transfer in db.query(models.GroundTransferRecord).filter(models.GroundTransferRecord.status != "SAMPLE"):
        if (transfer.guest_name, transfer.flight_number) in INVENTED_TRANSFERS:
            transfer.status = "SAMPLE"
            changed += 1
    for model, invented in ((models.VendorSupplierRecord, INVENTED_SUPPLIERS), (models.StagedLead, INVENTED_STUDIOS)):
        for contact in db.query(model).filter(model.status != "SAMPLE"):
            if (contact.email, contact.phone) in invented:
                contact.status = "SAMPLE"
                changed += 1
    # Messages to those studios that are still waiting, so nobody approves one.
    waiting = db.query(ActionDraft).filter(
        ActionDraft.type == "partner_outreach", ActionDraft.status.in_(("pending_review", "dispatch_failed"))
    )
    for draft in waiting:
        if any(f"({email})" in (draft.content or "") for email, _ in INVENTED_STUDIOS):
            draft.status = "discarded"
            changed += 1
    db.commit()
    return changed
