from pydantic import Field

from app.schemas.base import ListPage, PrunedModel
from app.schemas.session import ComingExamSession


class ExamRoom(PrunedModel):
    name: str = Field(
        ...,
        description="Името на просторијата во базата, за get_room_data",
        examples=["200аб"],
    )
    location: str | None = Field(
        None, description="Зграда или локација", examples=["ТМФ"]
    )
    floor: str | None = Field(None, description="Кат", examples=["2"])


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
    program_status: str | None = Field(
        None,
        description=(
            "Само со филтерот `program`: дали предметот е задолжителен или "
            "изборен во таа програма"
        ),
        examples=["задолжителен"],
    )
    date: str | None = Field(
        None,
        description="Датум (ГГГГ-ММ-ДД); нема за испит по договор",
        examples=["2026-11-16"],
    )
    day: str | None = Field(None, description="Ден во неделата", examples=["сабота"])
    starts: str | None = Field(None, description="Почеток (ЧЧ:ММ)", examples=["08:00"])
    ends: str | None = Field(None, description="Крај (ЧЧ:ММ)", examples=["10:00"])
    rooms: str | None = Field(
        None,
        description=(
            "Простории со имињата од вратите; распоредот некои ги пишува поинаку "
            "(„лаб. 200a“ е 200аб, „200ц“ е 200в)"
        ),
        examples=["лаб. 138, 117"],
    )
    matched_rooms: list[ExamRoom] | None = Field(
        None,
        description=(
            "Просториите од `rooms` во базата, со зграда и кат; име без простор "
            "(online) нема тука"
        ),
        examples=[[{"name": "138", "location": "ТМФ", "floor": "1"}]],
    )
    by_arrangement: bool = Field(
        ...,
        description="Испит по договор со наставникот, без термин во распоредот",
        examples=[False],
    )
    note: str | None = Field(
        None,
        description=(
            "Напомена за терминот: времето и просторијата не се објавени, или "
            "терминот е само за една група; кажи му го тоа на корисникот"
        ),
    )


class SimilarExam(PrunedModel):
    course: str = Field(..., description="Предмет", examples=["Калкулус 1"])
    session: str = Field(
        ...,
        description="Испитна сесија или колоквиумска недела",
        examples=["2026/2027 Зимски - Втор Колоквиум"],
    )
    date: str = Field(..., description="Датум (ГГГГ-ММ-ДД)", examples=["2027-01-16"])
    day: str | None = Field(None, description="Ден во неделата", examples=["сабота"])
    starts: str | None = Field(None, description="Почеток (ЧЧ:ММ)", examples=["11:00"])
    ends: str | None = Field(None, description="Крај (ЧЧ:ММ)", examples=["15:00"])


class ExamChange(PrunedModel):
    session: str = Field(
        ...,
        description="Испитна сесија или колоквиумска недела",
        examples=["2026/2027 Јануари"],
    )
    title: str = Field(
        ...,
        description="Испитот како што е запишан во распоредот",
        examples=["Структурно програмирање"],
    )
    changed_on: str = Field(
        ...,
        description="Кога е сменет распоредот (ГГГГ-ММ-ДД)",
        examples=["2026-12-30"],
    )
    change: str = Field(..., description="Што е сменето", examples=["сменет термин"])
    before: str | None = Field(
        None,
        description="Стар термин и простории",
        examples=["2027-02-02, 08:00-16:30, 117"],
    )
    after: str | None = Field(
        None,
        description="Нов термин и простории",
        examples=["2027-02-02, 08:00-14:00, 117"],
    )


class ExamPage(ListPage[Exam]):
    changes: list[ExamChange] | None = Field(
        None,
        description=(
            "Промени во објавените распореди, најновите први: по предметот од "
            "`course`, а со `changes` и без него по сите предмети"
        ),
    )
    similar: list[SimilarExam] | None = Field(
        None,
        description=(
            "Идни испити по други предмети што исто така се викаат со името од "
            "`course` (на пр. „Калкулус 1“ за „Калкулус“, „Дискретни структури 1“ "
            "за „Дискретна математика“); ако корисникот не го кажал целото име "
            "на предметот, наведи ги и нив кратко, со „ако мислиш на …“"
        ),
    )
    midterms: str | None = Field(
        None,
        description="Во кој семестар се колоквиумите по предметот од `course`",
        examples=["само во летниот семестар (летните колоквиумски недели)"],
    )
    coming: list[ComingExamSession] | None = Field(
        None,
        description=(
            "Претстојните сесии и колоквиумски недели за кои нема испит по "
            "предметот од `course`: распоредот уште не е објавен или предметот го "
            "нема во него (види `note`)"
        ),
    )
    program: str | None = Field(
        None,
        description="Програмата, акредитацијата и годината чии испити се дадени",
        examples=["СИИС, акредитација 2023, 3. година"],
    )
    course: str | None = Field(
        None,
        description="Предметот што се пронајде за филтерот `course`",
        examples=["Дискретна математика"],
    )
    error: str | None = Field(
        None,
        description=(
            "Порака за грешка, на пр. кога предметот не е пронајден или нема "
            "испити во бараната сесија"
        ),
    )
    suggestions: list[str] | None = Field(
        None,
        description=(
            "Предлози кога предметот е нееднозначен или не е пронајден; кога нема "
            "испити во бараната сесија, најновите сесии што ги има (само тие на "
            "предметот, ако е даден)"
        ),
    )
