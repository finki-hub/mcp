from pydantic import Field

from app.schemas.base import PrunedModel
from app.schemas.schedule import ScheduleEntry


class TimetablePlan(PrunedModel):
    entries: list[ScheduleEntry] = Field(
        ..., description="Термините на планот, подредени по ден и време"
    )
    days: int = Field(..., description="Во колку дена има настава", examples=[3])


class TimetablePlans(PrunedModel):
    timetable: str | None = Field(
        None,
        description="Распоредот од кој се термините (најновиот главен распоред)",
        examples=["raspored-zimski-2026-27-W (10/10/2026 - 15/1/2027)"],
    )
    courses: list[str] | None = Field(
        None, description="Предметите што ги има во распоредот"
    )
    plans: list[TimetablePlan] | None = Field(
        None,
        description=(
            "До три планови без преклопувања, најдобриот прв: прво по групи "
            "(бараната, без оние на англиски, со најмалку мешање), потоа со "
            "најмалку денови и паузи"
        ),
    )
    classes_until: str | None = Field(
        None,
        description="Последен ден со настава според распоредот (YYYY-MM-DD)",
        examples=["2027-01-12"],
    )
    days_without_classes: list[str] | None = Field(
        None,
        description="Претстојни денови (YYYY-MM-DD) без настава",
        examples=[["2027-01-01", "2027-01-06"]],
    )
    clashes: list[str] | None = Field(
        None,
        description="Парови предмети што се преклопуваат во секоја комбинација",
        examples=[["Бази на податоци и Калкулус"]],
    )
    unavailable: list[str] | None = Field(
        None, description="Предмети без термини што ги исполнуваат желбите"
    )
    not_held: list[str] | None = Field(
        None,
        description="Предмети што ги нема во распоредот; не се во плановите",
        examples=[["„Оперативни системи“ се слуша во летен семестар."]],
    )
    note: str | None = Field(None, description="Напомена за резултатот")
    error: str | None = Field(None, description="Порака за грешка")
    suggestions: list[str] | None = Field(
        None, description="Предлози кога предмет е нееднозначен или не е пронајден"
    )
