from enum import StrEnum

from pydantic import Field

from app.schemas.base import PrunedModel


class CalendarCycle(StrEnum):
    """The cycles of study the faculty publishes a calendar for."""

    FIRST = "first"
    SECOND = "second"


class EventStatus(StrEnum):
    PAST = "past"
    ONGOING = "ongoing"
    UPCOMING = "upcoming"


class CalendarEvent(PrunedModel):
    name: str = Field(
        ...,
        description="Настанот како што го именува календарот",
        examples=["Прва испитна сесија"],
    )
    cycle: CalendarCycle = Field(
        ...,
        description="Циклус: first (прв, додипломски) или second (втор, магистерски)",
        examples=["first"],
    )
    starts: str = Field(
        ..., description="Прв ден (YYYY-MM-DD)", examples=["2027-01-18"]
    )
    ends: str = Field(
        ...,
        description="Последен ден (YYYY-MM-DD), вклучително",
        examples=["2027-02-12"],
    )
    status: EventStatus = Field(
        ...,
        description="Во однос на денес: past (поминат), ongoing (во тек) или upcoming (претстои)",
        examples=["upcoming"],
    )
    session: str | None = Field(
        None,
        description="Ознака на испитната сесија или колоквиумската недела, само за нив",
        examples=["2026/2027 Јануари"],
    )
    schedule_url: str | None = Field(
        None,
        description="Линк до распоредот на сесијата; нема кога уште не е објавен",
        examples=["https://data.finki-hub.com/exam-sessions/2025-2026-juni"],
    )
    note: str | None = Field(
        None, description="Напомена кога распоредот на сесијата уште не е објавен"
    )


class AcademicCalendar(PrunedModel):
    today: str = Field(
        ..., description="Денешен датум во Скопје (YYYY-MM-DD)", examples=["2026-12-21"]
    )
    source: str = Field(
        ...,
        description="Страница на академскиот календар на ФИНКИ",
        examples=[
            "https://finki.ukim.mk/studii-2/akademski-resursi-i-raspored/akademski-kalendar/"
        ],
    )
    note: str | None = Field(None, description="Објаснување кога нема настани")
    events: list[CalendarEvent] = Field(
        default_factory=list, description="Настани по прв ден"
    )
