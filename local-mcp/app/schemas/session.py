from pydantic import BaseModel, Field

from app.schemas.base import ListPage, PrunedModel


class ExamSessionScheduleFile(BaseModel):
    session: str = Field(
        ...,
        description="Ознака на испитната сесија.",
        examples=["2025/2026 Јуни"],
    )
    download_url: str = Field(
        ...,
        description="Траен линк за преземање на распоредот на сесијата.",
        examples=["https://data.finki-hub.com/exam-sessions/2025-2026-juni"],
    )


class ComingExamSession(PrunedModel):
    session: str = Field(
        ...,
        description="Ознака на испитната сесија или колоквиумската недела.",
        examples=["2026/2027 Јануари"],
    )
    starts: str = Field(
        ..., description="Прв ден (YYYY-MM-DD)", examples=["2027-01-18"]
    )
    ends: str = Field(
        ..., description="Последен ден (YYYY-MM-DD)", examples=["2027-02-12"]
    )
    download_url: str | None = Field(
        None,
        description="Линк до распоредот, кога е познат; за објавен распоред види `note`.",
        examples=["https://data.finki-hub.com/exam-sessions/2025-2026-juni"],
    )
    note: str | None = Field(
        None, description="Дали распоредот уште не е објавен или нема бараниот предмет"
    )


class ExamSessionPage(ListPage[ExamSessionScheduleFile]):
    coming: list[ComingExamSession] = Field(
        default_factory=list,
        description=(
            "Сесиите и колоквиумските недели за прв циклус што се во тек или "
            "претстојат според академскиот календар, најблиската прва."
        ),
    )
