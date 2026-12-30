from enum import StrEnum

from pydantic import Field

from app.schemas.base import PrunedModel


class ThesisKind(StrEnum):
    BACHELOR = "bachelor"
    MASTER = "master"
    DOCTORAL = "doctoral"


class ThesisRole(StrEnum):
    MENTOR = "mentor"
    MEMBER = "member"
    PRESIDENT = "president"


class ThesisMatch(PrunedModel):
    kind: ThesisKind = Field(
        ...,
        description=(
            "bachelor (дипломска), master (магистерска) или doctoral (докторска "
            "дисертација)"
        ),
    )
    title: str = Field(..., description="Наслов на трудот")
    student: str | None = Field(None, description="Студент", examples=["Ана Анова"])
    student_index: str | None = Field(
        None,
        description="Број на индекс на студентот",
        examples=["221090"],
    )
    mentor: str | None = Field(None, description="Ментор", examples=["Весна Димитрова"])
    year: int | None = Field(None, description="Година", examples=[2026])
    registered: str | None = Field(
        None,
        description="Ден на пријавување на дипломска, не на одбраната",
        examples=["2026-04-27"],
    )
    defended: str | None = Field(
        None,
        description=(
            "Ден на одбраната; за дипломска денот кога првпат е прикажана како "
            "одбранета (на одбраната или малку потоа), непознат пред 26 ноември 2026"
        ),
        examples=["2026-12-21"],
    )
    coming_defence: str | None = Field(
        None, description="Ден на закажаната одбрана", examples=["2026-12-29"]
    )
    status: str | None = Field(None, description="Статус")
    role: ThesisRole | None = Field(
        None,
        description="Улогата на бараниот вработен во трудот (само со `staff`)",
    )
    only_in_abstract: bool | None = Field(
        None, description="`query` е само во апстрактот, не во насловот"
    )
    abstract: str | None = Field(None, description="Апстракт на трудот")
    url: str | None = Field(
        None,
        description="Трудот на theses.finki-hub.com",
    )


class TopicMentor(PrunedModel):
    name: str = Field(..., description="Ментор")
    theses: int = Field(..., description="Број на трудови")


class ThesisSearch(PrunedModel):
    total: int = Field(0, description="Вкупно трудови што ги исполнуваат филтрите")
    only_in_abstract: int | None = Field(
        None,
        description="Во колку од нив `query` е само во апстрактот, не во насловот",
    )
    top_mentors: list[TopicMentor] | None = Field(
        None,
        description="Менторите со најмногу од сите најдени трудови (само со `query`)",
    )
    truncated: bool = Field(
        False,
        description="Дали листата е скратена на `limit`; стеснете ги филтрите",
    )
    staff: str | None = Field(
        None,
        description="Пронајдениот вработен, ако е зададен `staff`",
    )
    note: str | None = Field(None, description="Напомена за резултатот")
    items: list[ThesisMatch] | None = Field(
        None,
        description=(
            "Трудови, најновите прво (прво тие со `query` во насловот); со "
            "`upcoming` најблиската одбрана прва"
        ),
    )
    error: str | None = Field(None, description="Порака за грешка")
    suggestions: list[str] | None = Field(None, description="Предлози")
