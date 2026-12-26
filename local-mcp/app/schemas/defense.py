import re
from dataclasses import dataclass
from typing import Annotated, Final

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError

from app.schemas.base import PrunedModel
from app.schemas.defense_progress import diploma_progress, master_progress

STUDENT_LABEL_PATTERN: Final = re.compile(
    r"\s*([0-9]+)\s*-\s*(\S(?:.*\S)?)\s*",
)


@dataclass(slots=True)  # MUTABLE_OK: CPython writes traceback metadata onto exceptions.
class InvalidUpstreamStudentError(ValueError):
    def __str__(self) -> str:
        return "student must be a name, or an ASCII numeric index, hyphen and name"


@dataclass(frozen=True, slots=True)
class ParsedUpstreamStudent:
    raw: str
    canonical_index: str | None
    name: str


def parse_upstream_student(raw: str) -> ParsedUpstreamStudent:
    """The index and name of "index - name", or a bare name.

    Master's theses from before the thesis system come from FINKI's sheet,
    which names the student without an index.
    """
    match = STUDENT_LABEL_PATTERN.fullmatch(raw)
    if match is not None:
        index, name = match.groups()
        return ParsedUpstreamStudent(
            raw=raw,
            canonical_index=index.lstrip("0") or "0",
            name=name,
        )
    name = raw.strip()
    if not name or name[0].isdigit() or not any(char.isalpha() for char in name):
        raise InvalidUpstreamStudentError
    return ParsedUpstreamStudent(raw=raw, canonical_index=None, name=name)


def _preserve_valid_student(raw: str) -> str:
    parse_upstream_student(raw)
    return raw


def _download_url(base_url: str, file_id: str | None) -> str | None:
    if file_id is None:
        return None
    return f"{base_url.rstrip('/')}/download/{file_id}"


def _bounded_text(max_length: int) -> AfterValidator:
    def validate(value: str) -> str:
        if len(value) > max_length:
            raise PydanticCustomError(
                "string_too_long", "string exceeds internal field limit"
            )
        return value

    return AfterValidator(validate)


DefenseScalarText = Annotated[str, _bounded_text(256)]
DefenseDescriptionText = Annotated[str, _bounded_text(8192)]
DefenseTitleText = Annotated[str, _bounded_text(1024)]
ValidatedUpstreamStudent = Annotated[
    str,
    _bounded_text(256),
    AfterValidator(_preserve_valid_student),
]


class DefenseMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    student: str = Field(
        ...,
        description="Студент во формат „број на индекс - име“.",
        examples=["95110 - Ана Анова"],
    )
    mentor: str = Field(
        ...,
        description="Име на менторот.",
        examples=["Бојан Јовановски"],
    )
    title: str = Field(
        ...,
        description="Наслов на трудот.",
        examples=["Пример за тема на труд"],
    )


class Diploma(BaseModel):
    model_config = ConfigDict(frozen=True)

    date_of_submission: str = Field(
        ...,
        description="Датум на пријавување на дипломската работа.",
        examples=["10.07.2026"],
    )
    defended: str | None = Field(
        None,
        description=(
            "Денот кога работата првпат е прикажана како одбранета (на одбраната "
            "или малку потоа); празно ако не е одбранета или денот не е познат, "
            "како кај сите пред 26 ноември 2026."
        ),
        examples=["2026-12-21"],
    )
    description: str = Field(
        ...,
        description="Опис на дипломската работа.",
        examples=["Краток опис на трудот."],
    )
    download_url: str | None = Field(
        ...,
        description="Линк за преземање на дипломската работа, ако е достапен.",
        examples=["https://bachelors-api.finki-hub.com/diplomas/download/10148", None],
    )
    member1: str = Field(
        ...,
        description="Прв член на комисијата.",
        examples=["Весна Димитрова"],
    )
    member2: str = Field(
        ...,
        description="Втор член на комисијата.",
        examples=["Марко Николов"],
    )
    mentor: str = Field(
        ...,
        description="Име на менторот.",
        examples=["Бојан Јовановски"],
    )
    status: str = Field(
        ...,
        description="Статус на дипломската работа.",
        examples=["Одбрана"],
    )
    progress: str = Field(
        ...,
        description="Тековен чекор во формат „x/y“.",
        examples=["8/8"],
        pattern=r"^[0-9]+/[0-9]+$",
    )
    student: str = Field(
        ...,
        description="Студент во формат „број на индекс - име“.",
        examples=["95110 - Ана Анова"],
    )
    title: str = Field(
        ...,
        description="Наслов на дипломската работа.",
        examples=["Пример за тема на дипломска работа"],
    )


class MasterDefense(BaseModel):
    model_config = ConfigDict(frozen=True)

    date_of_presentation: str = Field(
        ...,
        description="Датум на презентација на магистерскиот труд.",
        examples=["10.07.2026"],
    )
    description: str = Field(
        ...,
        description="Опис на магистерскиот труд.",
        examples=["Краток опис на трудот."],
    )
    download_url: str | None = Field(
        ...,
        description="Линк за преземање на магистерскиот труд, ако е достапен.",
        examples=["https://masters-api.finki-hub.com/masters/download/810", None],
    )
    member: str = Field(
        ...,
        description="Член на комисијата.",
        examples=["Весна Димитрова"],
    )
    mentor: str = Field(
        ...,
        description="Име на менторот.",
        examples=["Бојан Јовановски"],
    )
    president: str = Field(
        ...,
        description="Претседател на комисијата.",
        examples=["Марко Николов"],
    )
    status: str = Field(
        ...,
        description="Статус на магистерскиот труд.",
        examples=["24. Магистерската е завршена."],
    )
    progress: str = Field(
        ...,
        description="Тековен чекор во формат „x/y“.",
        examples=["24/25"],
        pattern=r"^[0-9]+/[0-9]+$",
    )
    student: str = Field(
        ...,
        description=(
            "Студент во формат „број на индекс - име“; само име за трудовите"
            " одбранети пред системот за магистерски."
        ),
        examples=["95110 - Ана Анова"],
    )
    title: str = Field(
        ...,
        description="Наслов на магистерскиот труд.",
        examples=["Пример за тема на магистерски труд"],
    )


class DiplomaPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    date_of_submission: DefenseScalarText = Field(
        ..., validation_alias="dateOfSubmission"
    )
    description: DefenseDescriptionText = Field(...)
    file_id: DefenseScalarText | None = Field(..., validation_alias="fileId")
    member1: DefenseScalarText = Field(...)
    member2: DefenseScalarText = Field(...)
    mentor: DefenseScalarText = Field(...)
    status: DefenseScalarText = Field(...)
    student: ValidatedUpstreamStudent = Field(...)
    title: DefenseTitleText = Field(...)

    def to_public(self, base_url: str) -> Diploma:
        return Diploma(
            date_of_submission=self.date_of_submission,
            description=self.description,
            download_url=_download_url(base_url, self.file_id),
            member1=self.member1,
            member2=self.member2,
            mentor=self.mentor,
            status=self.status,
            progress=diploma_progress(self.status),
            student=self.student,
            title=self.title,
        )


class MasterPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    date_of_presentation: DefenseScalarText = Field(
        ..., validation_alias="dateOfPresentation"
    )
    description: DefenseDescriptionText = Field(...)
    file_id: DefenseScalarText | None = Field(..., validation_alias="fileId")
    member: DefenseScalarText = Field(...)
    mentor: DefenseScalarText = Field(...)
    president: DefenseScalarText = Field(...)
    status: DefenseScalarText = Field(...)
    student: ValidatedUpstreamStudent = Field(...)
    title: DefenseTitleText = Field(...)

    def to_public(self, base_url: str) -> MasterDefense:
        return MasterDefense(
            date_of_presentation=self.date_of_presentation,
            description=self.description,
            download_url=_download_url(base_url, self.file_id),
            member=self.member,
            mentor=self.mentor,
            president=self.president,
            status=self.status,
            progress=master_progress(self.status),
            student=self.student,
            title=self.title,
        )


class DiplomaResult(PrunedModel):
    model_config = ConfigDict(frozen=True)

    diploma: Diploma | None = Field(
        None,
        description="Податоци за пронајдената дипломска работа.",
        examples=[None],
    )
    error: str | None = Field(
        None,
        description="Порака за грешка при пребарувањето.",
        examples=["Дипломската работа не е пронајдена."],
    )
    suggestions: list[DefenseMatch] | None = Field(
        None,
        description="Предлози ако нема еднозначно совпаѓање.",
        examples=[[]],
    )


class MasterResult(PrunedModel):
    model_config = ConfigDict(frozen=True)

    master: MasterDefense | None = Field(
        None,
        description="Податоци за пронајдениот магистерски труд.",
        examples=[None],
    )
    error: str | None = Field(
        None,
        description="Порака за грешка при пребарувањето.",
        examples=["Магистерската одбрана не е пронајдена."],
    )
    suggestions: list[DefenseMatch] | None = Field(
        None,
        description="Предлози ако нема еднозначно совпаѓање.",
        examples=[[]],
    )
