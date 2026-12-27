from pydantic import Field

from app.schemas.base import PrunedModel


class ConsultationSlot(PrunedModel):
    date: str = Field(..., description="Датум (YYYY-MM-DD)", examples=["2026-12-16"])
    day: str | None = Field(None, description="Ден во неделата", examples=["среда"])
    start: str = Field(..., description="Почеток", examples=["08:00"])
    end: str = Field(..., description="Крај", examples=["10:00"])
    location: str | None = Field(
        None, description="Просторија или онлајн", examples=["ТМФ 209"]
    )
    link: str | None = Field(None, description="Линк за онлајн консултации")
    registered: int | None = Field(
        None, description="Број на пријавени студенти", examples=[1]
    )
    note: str | None = Field(None, description="Инструкции од професорот")


class StaffConsultations(PrunedModel):
    url: str = Field(
        ...,
        description="Страницата за консултации, каде студентите се пријавуваат",
        examples=["https://consultations.finki.ukim.mk/display/riste.stojanov"],
    )
    slots: list[ConsultationSlot] | None = Field(
        None,
        description="Претстојни термини по датум; празно значи дека нема закажани",
    )
    updated_at: str | None = Field(
        None,
        description=(
            "Кога се прочитани термините, само ако страницата сега не е достапна "
            "и се враќа последната прочитана состојба"
        ),
    )
    error: str | None = Field(
        None, description="Зошто термините не се достапни во моментов"
    )


class SlotTime(PrunedModel):
    date: str = Field(..., description="Датум (YYYY-MM-DD)", examples=["2026-12-21"])
    day: str | None = Field(
        None, description="Ден во неделата", examples=["понеделник"]
    )
    start: str = Field(..., description="Почеток", examples=["10:00"])
    end: str = Field(..., description="Крај", examples=["12:00"])
    location: str | None = Field(
        None, description="Просторија или онлајн", examples=["ТМФ 209"]
    )


class StaffSlots(PrunedModel):
    staff: str = Field(..., description="Вработениот", examples=["Ристе Стојанов"])
    slots: list[SlotTime] = Field(..., description="Термините во периодот")


class ConsultationsByDate(PrunedModel):
    date_from: str = Field(..., description="Прв ден (YYYY-MM-DD)")
    date_to: str = Field(..., description="Последен ден (YYYY-MM-DD)")
    staff: list[StaffSlots] = Field(
        default_factory=list,
        description="Вработените со термин во периодот, по првиот термин",
    )
    ended: list[str] | None = Field(
        default=None,
        description="Вработени чии термини во периодот веќе завршиле.",
    )
    without_slots: list[str] | None = Field(
        None,
        description="Вработени со страница за консултации без термин во периодот",
    )
    unknown: list[str] | None = Field(
        None,
        description=(
            "Вработени чија страница ги покажува само следните три термини, сите "
            "пред периодот, па не се знае дали имаат термин во него"
        ),
    )
    unavailable: list[str] | None = Field(
        None, description="Вработени чија страница моментално не е достапна"
    )
    note: str | None = Field(
        None, description="Напомена што одговорот мора да ја спомене"
    )
    error: str | None = Field(None, description="Зошто периодот не е прифатен")
