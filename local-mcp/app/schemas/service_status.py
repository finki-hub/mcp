from pydantic import Field

from app.schemas.base import PrunedModel


class ServiceStatus(PrunedModel):
    name: str = Field(..., description="Име на сервисот", examples=["Courses"])
    url: str | None = Field(None, description="Адреса на сервисот")
    note: str | None = Field(
        None,
        description="Од кога не работи, или кога проработел по неодамнешен прекин",
        examples=["не работи од 24.12.2026 10:12"],
    )


class ServiceStatusList(PrunedModel):
    checked_at: str | None = Field(
        None,
        description="Време на последната проверка (по македонско време)",
        examples=["24.12.2026 10:54"],
    )
    down: list[ServiceStatus] | None = Field(
        None, description="Сервиси што не одговараат"
    )
    unknown: list[ServiceStatus] | None = Field(
        None, description="Сервиси без јасна или свежа проверка, или во одржување"
    )
    up: list[ServiceStatus] | None = Field(None, description="Сервиси што одговараат")
    error: str | None = Field(None, description="Зошто статусот не е достапен")
    url: str = Field(..., description="Јавната страница со статусот")
