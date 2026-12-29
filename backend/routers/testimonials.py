from fastapi import APIRouter
from typing import List
from backend.schemas import TestimonialResponse

router = APIRouter(prefix="/testimonials", tags=["Verified Clinical Testimonials"])

# Only words a real guest agreed to share belong here.
TESTIMONIALS_DATA: List[dict] = []


@router.get("", response_model=List[TestimonialResponse])
def get_testimonials():
    """Retrieve verified testimonials highlighting autonomic reset outcomes."""
    return TESTIMONIALS_DATA
