from pydantic import BaseModel, Field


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
