from app.schemas.payment import Payment, PaymentList, PaymentVariant
from app.utils.http_client import get_payments

# The fees students pay to FINKI and UKIM, from the payment orders site
# (payments.finki-hub.com), which also fills in the КТБ payment order.

_WHEN = {"every": "секој семестар", "winter": "само во зимски семестар"}
_MUNICIPALITY = "сметката на општината каде што живеете (840XXX03161)"


def _denars(amount: object) -> int | None:
    if not isinstance(amount, str) or not amount:
        return None
    return round(float(amount.replace(".", "").replace(",", ".")))


def _account(preset: dict, accounts: dict) -> str | None:
    if preset["account"] == "municipality":
        return _MUNICIPALITY
    account = accounts.get(preset["account"]) or {}
    return f"{account.get('label', preset['account'])}: {account.get('number')}"


def _payment(preset: dict, index: dict) -> Payment:
    groups = {group["id"]: group["title"] for group in index.get("groups") or []}
    per_item = preset.get("perItem")
    return Payment(
        title=preset["title"],
        group=groups.get(preset.get("group", "")),
        amount=_denars(preset.get("amount")),
        amount_note=preset.get("amountHint"),
        per_item=f"{per_item['amount']} ден. × {per_item['label']}"
        if per_item
        else None,
        variants=[
            PaymentVariant(
                label=choice["label"],
                amount=_denars(choice.get("amount")),
                description=choice.get("description"),
            )
            for choice in preset.get("choices") or []
        ]
        or None,
        when=_WHEN.get(preset.get("perSemester", "")),
        description=preset.get("description"),
        budget_account=_account(preset, index.get("accounts") or {}),
        revenue_code=preset["revenueCode"],
        programme=preset.get("programme") or index["defaults"]["programme"],
        url=preset["url"],
    )


def _matches(preset: dict, needle: str) -> bool:
    texts = [preset["title"], preset.get("description") or "", preset["id"]]
    texts += [choice["label"] for choice in preset.get("choices") or []]
    return any(needle in text.casefold() for text in texts)


def list_payments(query: str | None = None) -> PaymentList:
    """The fees, all or those whose name or variants contain the query."""
    index = get_payments()
    presets = index["presets"]
    needle = " ".join((query or "").split()).casefold()
    found = [p for p in presets if _matches(p, needle)] if needle else presets
    defaults = index["defaults"]
    return PaymentList(
        payee=f"{defaults['payeeName']}, {defaults['payeeAccount']}",
        purpose_code=defaults.get("purposeCode"),
        credit_prices=[
            f"{price['label']}: {price['price']} ден."
            for price in index.get("creditPrices") or []
        ],
        payments=[_payment(p, index) for p in found or presets],
        note=None if found or not needle else f"Нема уплата за „{query}“; ова се сите.",
        url=index["url"],
    )
