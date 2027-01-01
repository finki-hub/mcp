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
    holiday: str | None = Field(
        None,
        description="Празникот на неработните денови; празно кога не е познат",
        examples=["Божиќ"],
    )
    days_without_classes: list[str] | None = Field(
        None,
        description=(
            "Само за настава: деновите во периодот (YYYY-MM-DD) кога нема "
            "настава, неработни или во колоквиумска недела"
        ),
        examples=[["2027-01-01", "2027-01-06", "2027-01-07"]],
    )
    classes_resume: dict[str, str] | None = Field(
        None,
        description="Неработен ден: првиот ден со настава потоа",
        examples=[{"2027-01-07 (Божиќ)": "2027-01-08"}],
    )
    next_class_day: str | None = Field(
        None,
        description="Првиот ден со настава потоа (YYYY-MM-DD)",
        examples=["2027-01-08"],
    )
    classes: str | None = Field(
        None,
        description=(
            "Дали има настава: во кои денови од неделата, на бараниот викенд, или "
            "во колоквиумската недела и до кога трае пред неа"
        ),
        examples=[
            "Во колоквиумската недела нема настава; последниот ден пред неа е 2027-01-08"
        ],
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
        None, description="Дали е објавен распоредот на сесијата, кога не е помината"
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
