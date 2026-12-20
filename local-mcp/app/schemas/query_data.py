from pydantic import Field, JsonValue

from app.schemas.base import PrunedModel


class QueryResult(PrunedModel):
    columns: list[str] = Field(default_factory=list, description="Имиња на колоните")
    rows: list[list[JsonValue]] = Field(
        default_factory=list, description="Редовите, по редоследот на колоните"
    )
    truncated: bool | None = Field(
        None, description="Има повеќе редови од прикажаните; стесни го барањето"
    )
    error: str | None = Field(
        None, description="Грешка од базата; поправи го барањето и пробај пак"
    )
