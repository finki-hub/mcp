from app.schemas.payment import Payment, PaymentList, PaymentVariant
from app.utils.http_client import get_payments

# The fees students pay to FINKI and UKIM, from the payment orders site
# (payments.finki-hub.com), which also fills in the КТБ payment order.

_WHEN = {"every": "секој семестар", "winter": "само во зимски семестар"}
_MUNICIPALITY = "сметката на општината каде што живеете (840XXX03161)"
_NO_PURPOSE_CODE = "без шифра"
# Words this short ("на", "за") say nothing about which fee is meant.
_MIN_WORD = 3


def _denars(amount: object) -> int | float | None:
    """A Macedonian amount ("1.500,00") or a number, in denars; None if unclear."""
    if isinstance(amount, bool):
        return None
    if isinstance(amount, int | float):
        value = float(amount)
    elif isinstance(amount, str) and amount.strip():
        try:
            value = float(amount.strip().replace(".", "").replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    return int(value) if value.is_integer() else value


def _written(amount: float) -> str:
    """An amount as Macedonian texts write it: 205, 1.281,25."""
    text = f"{amount:,.2f}".removesuffix(".00")
    return text.translate(str.maketrans(",.", ".,"))


def _account(preset: dict, accounts: dict) -> str | None:
    key = preset.get("account")
    if key == "municipality":
        return _MUNICIPALITY
    account = accounts.get(key) if isinstance(key, str) else None
    if not isinstance(account, dict) or not account.get("number"):
        return None
    return f"{account.get('label') or key}: {account['number']}"


def _purpose_code(preset: dict) -> str | None:
    """The preset's own purpose code, when it differs from the default."""
    if "purposeCode" not in preset:
        return None
    return preset["purposeCode"] or _NO_PURPOSE_CODE


def _grouped(amount: int) -> str:
    return f"{amount:,}".replace(",", ".")


def _payment(preset: dict, index: dict, groups: dict[str, str]) -> Payment:
    per_item = preset.get("perItem")
    return Payment(
        title=preset["title"],
        group=groups.get(preset.get("group", "")),
        amount=_denars(preset.get("amount")),
        amount_note=preset.get("amountHint"),
        per_item=f"{_grouped(per_item['amount'])} ден. × {per_item['label']}"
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
        purpose_code=_purpose_code(preset),
        url=preset["url"],
    )


def _matches(preset: dict, words: list[str]) -> bool:
    texts = [preset["title"], preset.get("description") or ""]
    texts += [choice["label"] for choice in preset.get("choices") or []]
    text = " ".join(texts).casefold()
    return all(word in text for word in words)


def list_payments(query: str | None = None) -> PaymentList:
    """The fees, all or those whose name or variants contain the query's words."""
    index = get_payments()
    presets = [p for p in index["presets"] if isinstance(p, dict)]
    groups = {group["id"]: group["title"] for group in index.get("groups") or []}
    words = [w for w in (query or "").casefold().split() if len(w) >= _MIN_WORD]
    found = [p for p in presets if _matches(p, words)] if words else presets
    defaults = index["defaults"]
    return PaymentList(
        payee=f"{defaults['payeeName']}, {defaults['payeeAccount']}",
        purpose_code=defaults.get("purposeCode"),
        credit_prices=[
            f"{price['label']}: {_written(price['price'])} ден."
            for price in index.get("creditPrices") or []
        ],
        payments=[_payment(p, index, groups) for p in found or presets],
        note=None if found or not words else f"Нема уплата за „{query}“; ова се сите.",
        url=index["url"],
    )
