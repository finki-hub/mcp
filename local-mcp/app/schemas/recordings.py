from pydantic import Field

from app.schemas.base import PrunedModel


class RecordedCourse(PrunedModel):
    course: str = Field(
        ..., description="Име на предметот", examples=["Бази на податоци"]
    )
    semester: int | None = Field(
        None, description="Семестар под кој е на страницата", examples=[5]
    )
    recordings: int = Field(..., description="Број на снимки", examples=[33])
    kinds: list[str] | None = Field(
        None,
        description="Вид на снимките",
        examples=[["Предавања", "Аудиториски вежби"]],
    )
    years: str | None = Field(
        None, description="Години на снимките", examples=["2020-2022"]
    )


class RecordedCourseList(PrunedModel):
    total: int | None = Field(None, description="Број на предмети со снимки")
    recordings: int | None = Field(
        None, description="Вкупно снимки на сите предмети во листата"
    )
    courses: list[RecordedCourse] | None = Field(
        None, description="Предметите со снимки, по семестар"
    )
    url: str = Field(..., description="Страницата со снимките")
    error: str | None = Field(None, description="Ако снимките не можеа да се прочитаат")
