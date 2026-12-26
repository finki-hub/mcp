from pydantic import Field

from app.schemas.base import PrunedModel
from app.schemas.timetable import TimetableDay

_STAFF_NAME_EXAMPLE = "Весна Димитрова"


class ScheduleEntry(PrunedModel):
    course: str = Field(
        ...,
        description=(
            "Предмет; за заеднички час двата предмета со „/“, а името од "
            "распоредот кога не е поврзан со предмет"
        ),
        examples=["Вештачка интелигенција"],
    )
    kind: str | None = Field(
        None,
        description="Тип на часот како во распоредот: п (предавања), ав, лаб",
        examples=["п"],
    )
    day: TimetableDay = Field(..., description="Ден во неделата", examples=["Среда"])
    starts: str | None = Field(None, description="Почеток", examples=["08:10"])
    ends: str | None = Field(None, description="Крај", examples=["09:45"])
    room: str | None = Field(
        None,
        description="Просторија (име и локација); името од распоредот ако не е поврзана",
        examples=["Б2.2 (Бараки)"],
    )
    staff: list[str] | None = Field(
        None,
        description="Наставници; имињата од распоредот кога не се поврзани",
        examples=[[_STAFF_NAME_EXAMPLE]],
    )
    groups: str | None = Field(
        None,
        description="Класови од распоредот што го посетуваат часот",
        examples=["2г-КН, 2г-КИ"],
    )


class Schedule(PrunedModel):
    timetable: str | None = Field(
        None,
        description="Распоред од кој се термините (најновиот главен распоред)",
        examples=["raspored-zimski-2026-27-W (10/10/2026 - 15/1/2027)"],
    )
    matched: dict[str, str] | None = Field(
        None,
        description="Што се пронајде за секој филтер (вработен, предмет, просторија)",
        examples=[{"staff": _STAFF_NAME_EXAMPLE}],
    )
    entries: list[ScheduleEntry] | None = Field(
        None,
        description="Термини, подредени по ден и време",
    )
    classes_until: str | None = Field(
        None,
        description="Последен ден со настава според распоредот (YYYY-MM-DD); по него часовите не се одржуваат",
        examples=["2027-01-12"],
    )
    last_dates: dict[TimetableDay, str] | None = Field(
        None,
        description=(
            "Последниот датум (YYYY-MM-DD) на кој има настава за секој ден во "
            "неделата, односно датумот на последниот час во тој ден"
        ),
        examples=[{"Вторник": "2027-01-12", "Петок": "2027-01-08"}],
    )
    days_without_classes: list[str] | None = Field(
        None,
        description=(
            "Претстојни денови (YYYY-MM-DD) кога часовите од распоредот не се "
            "одржуваат: празници и колоквиумска недела без настава"
        ),
        examples=[["2027-01-01", "2027-01-06", "2027-01-07"]],
    )
    note: str | None = Field(
        None,
        description="Зошто нема термини",
        examples=["„Компјутерски мрежи“ се слуша во летен семестар."],
    )
    error: str | None = Field(
        None,
        description="Порака за грешка, на пр. кога филтерот не е пронајден",
        examples=["Вработениот „непознат“ не е пронајден"],
    )
    suggestions: list[str] | None = Field(
        None,
        description="Предлози кога филтерот е нееднозначен или не е пронајден",
        examples=[[_STAFF_NAME_EXAMPLE, "Весна Димитриевска Ристовска"]],
    )
