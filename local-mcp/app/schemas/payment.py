from pydantic import Field

from app.schemas.base import PrunedModel


class PaymentVariant(PrunedModel):
    label: str = Field(..., description="Варијанта", examples=["Дупликат индекс"])
    amount: int | float | None = Field(None, description="Износ во денари")
    description: str | None = Field(None, description="Цел на дознаката")
    url: str | None = Field(
        None, description="Страница што ја пополнува уплатницата за варијантата"
    )
    note: str | None = Field(None, description="Важна напомена за варијантата")


class CreditPrice(PrunedModel):
    label: str = Field(..., description="Вид на студии", examples=["Државна квота"])
    price: int | float = Field(..., description="Денари по кредит")
    url: str = Field(..., description="Уплатницата; се додава `&credits=30`")


class Payment(PrunedModel):
    title: str = Field(..., description="Уплата", examples=["ИКСА"])
    group: str | None = Field(
        None, description="Група", examples=["Запишување семестар"]
    )
    amount: int | float | None = Field(
        None, description="Износ во денари; нема кога зависи од нешто друго"
    )
    amount_note: str | None = Field(None, description="Како се пресметува износот")
    per_item: str | None = Field(
        None,
        description="Износот е по ставка (на пример по испит)",
        examples=["1.000 ден. × Број на испити"],
    )
    variants: list[PaymentVariant] | None = Field(
        None, description="Варијанти со свој износ и цел на дознаката"
    )
    credit_options: list[CreditPrice] | None = Field(
        None, description="Видови студии каде износот зависи од бројот на кредити"
    )
    when: str | None = Field(None, description="Кога се плаќа при запишување семестар")
    description: str | None = Field(None, description="Цел на дознаката")
    budget_account: str | None = Field(
        None,
        description="Сметка на буџетскиот корисник (ФИНКИ или УКИМ)",
        examples=["ФИНКИ: 160016170078813"],
    )
    revenue_code: str = Field(..., description="Приходна шифра", examples=["723012"])
    programme: str = Field(..., description="Програма", examples=["41"])
    purpose_code: str | None = Field(
        None, description="Шифра на цел на дознаката, кога се разликува од општата"
    )
    url: str = Field(
        ..., description="Страница што ја пополнува уплатницата (КТБ) за оваа уплата"
    )


class PaymentList(PrunedModel):
    payee: str = Field(
        ...,
        description="Примач и негова сметка, исти за сите уплати освен таксите",
        examples=["Трезор на Министерството за финансии, 100000000063095"],
    )
    purpose_code: str | None = Field(None, description="Шифра на цел на дознаката")
    credit_prices: list[str] = Field(
        default_factory=list,
        description="Партиципација по кредит, по вид на студии",
        examples=[["Државна квота: 205 ден."]],
    )
    payments: list[Payment] = Field(default_factory=list, description="Уплати")
    note: str | None = Field(None, description="Објаснување")
    url: str = Field(..., description="Генераторот на уплатници")
