"""
The hospital and the ambulance number for each retreat, for staff, guests and the medical emergency form.

A wrong number here can cost a guest time they do not have. Only numbers found on the hospital's own site or in an
official list belong here, with where and when they were checked. Leave `phone` empty rather than guess.
"""
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class EmergencyCare:
    ambulance: str
    hospital: str
    phone: Optional[str]
    checked_with: str

    @property
    def line(self) -> str:
        return f"{self.hospital}, {self.phone}" if self.phone else f"{self.hospital} (phone number not confirmed)"


CHECKED_ON = "December 27, 2026"

EMERGENCY_CARE: Dict[str, EmergencyCare] = {
    # hospitalcmq.com/hospital/cmq-riviera-nayarit, "Emergency room open 24/7"; same number in the embassy list below.
    "puerto-vallarta": EmergencyCare("911", "Hospital CMQ Riviera Nayarit, Bucerías", "+52 329 298 0717", "the hospital's website"),
    # costamed.com.mx/hospital/cozumel; same number in the German embassy's list of December 2025.
    "cozumel": EmergencyCare("911", "Hospital Costamed Cozumel", "+52 987 872 9400", "the hospital's website"),
    # hospiten.com/en/hospitals/hospiten-riviera-maya, "24-hour emergency care".
    "riviera-maya": EmergencyCare("911", "Hospiten Riviera Maya, Playa del Carmen", "+52 984 159 2200", "the hospital's website"),
    # nosara911.com/numbers and the Salud 360 directory. The clinic has no site of its own that shows a number.
    "nosara": EmergencyCare("911", "Paradise Medical Services, Nosara", "+506 2682 1212", "two local directories, not the clinic itself"),
    # bimcbali.com/bimc-ubud-medical-centre, open 24 hours.
    "bali": EmergencyCare("118", "BIMC Ubud Medical Centre", "+62 361 209 1030", "the hospital's website"),
    # The hospital's site could not be reached, so no number is shown.
    "amalfi": EmergencyCare("118 or 112", "Costa d'Amalfi hospital, Castiglione di Ravello", None, "no official source yet"),
}


def care_for(slug: Optional[str]) -> Optional[EmergencyCare]:
    from backend.sidecar.services.destination_service import normalize_sanctuary_slug

    return EMERGENCY_CARE.get(normalize_sanctuary_slug(slug)) if slug else None


def guest_line(slug: Optional[str], otherwise: str) -> str:
    """One line for the guest's own page."""
    care = care_for(slug)
    return f"Emergency: call {care.ambulance}. Hospital: {care.line}" if care and care.phone else (
        f"Emergency: call {care.ambulance}. {otherwise}" if care else otherwise)
