from pydantic import Field

from app.schemas.base import ListPage, PrunedModel


class Exam(PrunedModel):
    session: str = Field(
        ...,
        description="Испитна сесија или колоквиумска недела",
        examples=["2026/2027 Зимски - Прв Колоквиум"],
    )
    title: str = Field(
        ...,
        description="Испитот како што е запишан во распоредот",
        examples=["Дискретна математика"],
    )
    courses: list[str] | None = Field(
        None,
        description=(
            "Предметите за кои е испитот (заеднички испит има повеќе); нема кога "
            "името не одговара на предмет"
        ),
        examples=[["Дискретна математика"]],
    )
    date: str | None = Field(
        None,
        description="Датум (ГГГГ-ММ-ДД); нема за испит по договор",
        examples=["2026-11-16"],
    )
    starts: str | None = Field(None, description="Почеток (ЧЧ:ММ)", examples=["08:00"])
    ends: str | None = Field(None, description="Крај (ЧЧ:ММ)", examples=["10:00"])
    rooms: str | None = Field(
        None,
        description="Простории како што ги наведува распоредот",
        examples=["лаб. 138, 117"],
    )
    by_arrangement: bool = Field(
        ...,
        description="Испит по договор со наставникот, без термин во распоредот",
        examples=[False],
    )


class ExamPage(ListPage[Exam]):
    course: str | None = Field(
        None,
        description="Предметот што се пронајде за филтерот `course`",
        examples=["Дискретна математика"],
    )
    error: str | None = Field(
        None,
        description="Порака за грешка, на пр. кога предметот не е пронајден",
    )
    suggestions: list[str] | None = Field(
        None,
        description="Предлози кога предметот е нееднозначен или не е пронајден",
    )
