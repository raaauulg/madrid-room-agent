"""Pydantic v2 domain models for listings, triage, evaluation, and messaging."""

from pydantic import BaseModel, Field


class RoomListing(BaseModel):
    """Normalized room listing collected from any supported portal."""

    id: str
    portal: str = "idealista"
    external_id: str = ""
    url: str
    title: str = ""
    price_eur: int = 0
    zone: str = ""
    address: str = ""
    size_m2: float | None = None
    num_rooms: int | None = None
    floor: str = ""
    exterior: bool | None = None
    description: str = ""
    photo_urls: list[str] = Field(default_factory=list)
    contact_phone: str = ""
    advertiser_name: str = ""
    advertiser_type: str = ""
    raw_attributes: list[str] = Field(default_factory=list)
    published_text: str = ""
    discovered_at: str = ""
    details_enriched: bool = False


class TriageResult(BaseModel):
    """Fast LLM triage verdict used to filter large batches of listings."""

    passed: bool
    triage_score: int = Field(ge=0, le=100)
    estimated_bills_eur: int = 0
    real_total_eur: int = 0
    has_agency_fee: bool = False
    compatible_profile: bool = True
    reject_reason: str = ""


class DeepEvaluation(BaseModel):
    """Multimodal deep evaluation score breakdown and summary."""

    score: int = Field(ge=0, le=100)
    price_value_score: int = Field(default=0, ge=0, le=100)
    location_score: int = Field(default=0, ge=0, le=100)
    room_quality_score: int = Field(default=0, ge=0, le=100)
    vibe_score: int = Field(default=0, ge=0, le=100)
    estimated_total_eur: int = 0
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    vision_tags: list[str] = Field(default_factory=list)
    summary: str = ""
    recommended_action: str = "review"  # "send" | "review" | "skip"


class DraftedMessage(BaseModel):
    """Personalized outreach message generated for a listing."""

    message: str
    hook_used: str = ""
