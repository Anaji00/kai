"""Only Cozumel and Puerto Vallarta are on offer. The others come back by editing one list, and nobody on file is lost."""
import re
import uuid
from pathlib import Path

import pytest

from backend.database import SessionLocal
from backend.models import SanctuaryCohort
from backend.services.retreats_service import RETREATS_CATALOG, is_paused
from backend.sidecar.models import CRMTrip, StagingIntake
from backend.sidecar.test_crm_review_fixes import CRM, make_trip
from backend.sidecar.test_crm_round_three import approve, ask, unique_name

ON_OFFER = {"cozumel-2027", "puerto-vallarta-2027"}


def address():
    return f"{uuid.uuid4().hex[:10]}@guest-inbox.com"


def staff_list(client):
    return {c["slug"] for c in client.get(f"{CRM}/cohorts").json()}


@pytest.fixture(autouse=True)
def nobody_on_paused_retreats(admin_client):
    with SessionLocal() as db:
        for model in (CRMTrip, StagingIntake):
            for row in db.query(model):
                if is_paused(row.sanctuary_slug):
                    db.delete(row)
        db.commit()


def test_the_public_site_offers_two_retreats(admin_client):
    for path in ("", "/availability"):
        assert {r["id"] for r in admin_client.get(f"/api/v1/retreats{path}").json()} == ON_OFFER
    for paused in ("bali-2027", "ubud-sidemen-bali-2027", "nosara"):
        assert admin_client.get(f"/api/v1/retreats/{paused}").status_code == 404
        assert admin_client.get(f"/api/v1/retreats/{paused}/availability").status_code == 404


def booking(retreat):
    return {
        "fullName": "Ana Test", "email": address(), "phone": "7135550100", "retreatId": retreat, "roomPreference": "private-suite",
        "movementExperience": "all-levels", "waiverAccepted": True, "electronicSignature": "Ana Test",
    }


def test_a_paused_retreat_cannot_be_booked(admin_client):
    refused = admin_client.post("/api/v1/bookings", json=booking("amalfi-2027"))
    assert refused.status_code == 409 and "not open" in refused.json()["detail"]
    assert admin_client.post("/api/v1/bookings", json=booking("cozumel-2027")).status_code == 201
    assert admin_client.post("/api/v1/bookings", json=booking("custom")).status_code == 201


def test_staff_menus_show_what_is_on_offer(admin_client):
    listed = staff_list(admin_client)
    assert ON_OFFER <= listed and not any(map(is_paused, listed))
    places = {c["slug"] for c in admin_client.get("/api/v1/sidecar/intakes/telemetry/cohorts").json()}
    assert not any(map(is_paused, places))
    answer = ask(admin_client, "How many places are left?")["response_text"]
    assert "Cozumel" in answer and "Amalfi" not in answer and "Mediterranean" not in answer


@pytest.mark.parametrize("slug", ["bali-2027", "bali"])
def test_a_guest_on_a_paused_retreat_stays_reachable(admin_client, slug):
    trip = make_trip(admin_client, name=unique_name("Ines"), email=address(), slug=slug, total=3000)
    listed = staff_list(admin_client)
    assert "bali-2027" in listed and "amalfi-2027" not in listed
    assert trip["id"] in {t["id"] for t in admin_client.get(f"{CRM}/trips?limit=500").json()}


def test_the_assistant_does_not_book_or_price_a_paused_retreat(admin_client):
    name = unique_name("Tomas")
    reply = ask(admin_client, f"Book {name} for Amalfi for $4000")
    if (reply["form_fill_proposal"] or {}).get("steps"):
        result = approve(admin_client, reply["form_fill_proposal"])
        assert not result["success"] and "not offered" in str(result)
    with SessionLocal() as db:
        assert not db.query(CRMTrip).filter(CRMTrip.client_name == name).count()
    priced = ask(admin_client, "jordan pope, amalfi, 3 nights")
    assert "not offered" in priced["response_text"] and "$" not in priced["response_text"]
    assert not priced["form_fill_proposal"]


def test_a_new_retreat_by_staff_is_not_paused(admin_client):
    slug = f"bali-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        db.add(SanctuaryCohort(slug=slug, title="New", destination="Bali", country="Indonesia", dates="2031", year=2031, capacity_limit=14))
        db.commit()
    assert slug in staff_list(admin_client)


def test_the_website_and_the_server_pause_the_same_retreats():
    code = (Path(__file__).parents[2] / "lib" / "retreats.ts").read_text(encoding="utf-8")
    listed = set(re.findall(r'"([\w-]+)"', re.search(r"PAUSED_RETREAT_IDS = \[(.*?)\]", code, re.DOTALL)[1]))
    assert listed == {r["id"] for r in RETREATS_CATALOG if is_paused(r["id"])}
