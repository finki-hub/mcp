from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.base import PrunedModel


class Internship(PrunedModel):
    id: int = Field(
        ...,
        description="ID на огласот за get_announcement со `board` „работа и пракса“.",
        examples=[21737],
    )
    title: str = Field(
        ...,
        description="Наслов на огласот.",
        examples=["Product Engineer Intern at TeamLift"],
    )
    published: date = Field(
        ..., description="Датум на објавување.", examples=["2026-10-13"]
    )
    likely_closed: bool | None = Field(
        None,
        description=(
            "Огласот е постар од 3 месеци и веројатно е затворен. Ако во него пишува "
            "рок или дека пријавите се постојано отворени, важи тоа. "
            "Предложи ја компанијата како место каде да се праша за нова пракса, по "
            "поновите огласи."
        ),
        examples=[True],
    )
    url: str = Field(
        ...,
        description="Линк до огласот на finki.ukim.mk.",
        examples=["https://finki.ukim.mk/?p=21737"],
    )
    partner: str | None = Field(
        None,
        description=(
            "Партнер на ФИНКИ што се споменува во огласот, како што е запишан на "
            "порталот. Ако го нема, не значи дека компанијата не е партнер: провери "
            "со `list_partners`."
        ),
        examples=["TeamLift"],
    )
    text: str = Field(
        ...,
        description=(
            "Текст на огласот; ако е долг, средината е изоставена („…“) и целиот е во get_announcement. Рок, "
            "надомест и траење кажи само ако ги пишува."
        ),
        examples=["Applications are open until October 25, 2026."],
    )


class InternshipSearchResult(BaseModel):
    matched: bool = Field(
        ...,
        description=(
            "Дали огласите одговараат на `technologies`. Ако е false, ниеден не "
            "одговара и се вратени најновите огласи за пракса."
        ),
        examples=[True],
    )
    total: int = Field(
        ...,
        description="Вкупно огласи што одговараат во последните 18 месеци.",
        examples=[12],
    )
    internships: list[Internship] = Field(
        ...,
        description="Огласи за пракса: прво тековните, па оние со технологијата во насловот, "
        "па најновите.",
    )
    fetched_at: datetime = Field(
        ...,
        description="Време (UTC) кога огласите последен пат се преземени од finki.ukim.mk.",
        examples=["2026-10-24T15:30:00Z"],
    )
    stale: bool = Field(
        ...,
        description="Дали огласите се од постара копија бидејќи освежувањето не успеало.",
        examples=[False],
    )
