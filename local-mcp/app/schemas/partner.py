from enum import StrEnum

from pydantic import Field

from app.schemas.base import PrunedModel


class PartnerTier(StrEnum):
    """The partnership tiers on FINKI's partnerships page."""

    SUPPORTED_BY = "supported_by"
    GOLD = "gold"
    SILVER = "silver"
    BASIC = "basic"
    STARTUP = "startup"
    PUBLIC_INSTITUTION = "public_institution"
    NGO = "ngo"
    INDUSTRIAL = "industrial"


class Partner(PrunedModel):
    name: str = Field(..., description="Име на партнерот", examples=["Netcetera"])
    tier: PartnerTier = Field(
        ...,
        description=(
            "Ниво на партнерство: supported_by, gold (златен), silver (сребрен), "
            "basic (партнер), startup, public_institution (јавна институција), ngo "
            "(невладина организација) или industrial (индустриски соработник)"
        ),
        examples=["gold"],
    )
    website: str | None = Field(
        None,
        description="Веб-страница на партнерот",
        examples=["https://www.netcetera.com"],
    )
