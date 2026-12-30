import pytest

from app.tools import payment as payment_tools
from app.tools.payment import list_payments

_INDEX = {
    "url": "https://payments.finki-hub.com/",
    "accounts": {
        "finki": {"label": "ФИНКИ", "number": "160016170078813"},
        "ukim": {"label": "УКИМ (Ректорат)", "number": "160010368978818"},
    },
    "creditPrices": [
        {"id": "state", "label": "Државна квота", "price": 205},
        {
            "id": "masters",
            "label": "Двогодишни магистерски",
            "price": 1281.25,
            "credits": 30,
            "amount": "38438,00",
            "url": "https://payments.finki-hub.com/participation/?choice=masters",
        },
    ],
    "defaults": {
        "payeeName": "Трезор на Министерството за финансии",
        "payeeAccount": "100000000063095",
        "programme": "41",
        "purposeCode": "STDY",
    },
    "groups": [{"id": "semester", "title": "Запишување семестар"}],
    "presets": [
        {
            "id": "iksa",
            "title": "ИКСА",
            "account": "ukim",
            "revenueCode": "723012",
            "amount": "750,00",
            "description": "Одлука на УКИМ за ИКСА, ФИНКИ",
            "group": "semester",
            "perSemester": "winter",
            "url": "https://payments.finki-hub.com/iksa/",
        },
        {
            "id": "index",
            "title": "Индекс",
            "account": "finki",
            "revenueCode": "723019",
            "amount": "300,00",
            "description": "Индекс-продолжение",
            "group": "documents",
            "choices": [
                {
                    "label": "Дупликат индекс",
                    "amount": "1.500,00",
                    "description": "Дупликат",
                    "url": "https://payments.finki-hub.com/index/?choice=duplicate",
                },
            ],
            "url": "https://payments.finki-hub.com/index/",
        },
        {
            "id": "late-exam-registration",
            "title": "Задоцнето пријавување испит",
            "account": "finki",
            "revenueCode": "723019",
            "amount": "1000,00",
            "description": None,
            "perItem": {"label": "Број на испити", "amount": 1000, "default": 1},
            "url": "https://payments.finki-hub.com/late-exam-registration/",
        },
        {
            "id": "administrative-fee",
            "title": "Административна такса",
            "account": "municipality",
            "revenueCode": "722313",
            "amount": "50,00",
            "description": None,
            "programme": "00",
            "url": "https://payments.finki-hub.com/administrative-fee/",
        },
    ],
}


@pytest.fixture(autouse=True)
def _index(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(payment_tools, "get_payments", lambda: _INDEX)


def test_a_fee_has_its_amount_account_code_and_page() -> None:
    result = list_payments("икса")

    assert result.payee == "Трезор на Министерството за финансии, 100000000063095"
    assert result.credit_prices == [
        "Државна квота: 205 ден.",
        "Двогодишни магистерски: 1.281,25 ден.",
    ]
    [iksa] = result.payments
    assert iksa.amount == 750
    assert iksa.budget_account == "УКИМ (Ректорат): 160010368978818"
    assert (iksa.revenue_code, iksa.programme) == ("723012", "41")
    assert iksa.when == "само во зимски семестар"
    assert iksa.group == "Запишување семестар"
    assert iksa.url == "https://payments.finki-hub.com/iksa/"


def test_a_variant_matches_and_keeps_its_own_amount() -> None:
    [index] = list_payments("дупликат").payments

    assert index.title == "Индекс"
    assert index.variants is not None
    assert (index.variants[0].label, index.variants[0].amount) == (
        "Дупликат индекс",
        1500,
    )
    assert index.variants[0].url == (
        "https://payments.finki-hub.com/index/?choice=duplicate"
    )


def test_per_item_fees_and_the_municipality_account() -> None:
    late = list_payments("задоцнето").payments[0]
    fee = list_payments("такса").payments[0]

    assert late.per_item == "1.000 ден. × Број на испити"
    assert fee.budget_account is not None
    assert "840XXX03161" in fee.budget_account
    assert fee.programme == "00"


def test_participation_has_the_masters_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fee = {
        "id": "participation",
        "title": "Партиципација",
        "account": "finki",
        "revenueCode": "723012",
        "amount": None,
        "creditCalculator": True,
        "perSemester": "every",
        "description": "Партиципација",
        "url": "https://payments.finki-hub.com/participation/",
    }
    presets = [*_INDEX["presets"], fee]
    monkeypatch.setattr(
        payment_tools, "get_payments", lambda: {**_INDEX, "presets": presets}
    )
    participation, *others = list_payments("партиципација магистерски").payments

    assert [other.title for other in others] == ["ИКСА"]
    assert participation.variants is not None
    [masters] = participation.variants
    assert masters.label == "Партиципација: Двогодишни магистерски"
    assert masters.amount == 38438
    assert masters.url == (
        "https://payments.finki-hub.com/participation/?choice=masters"
    )
    # The others depend on the credits.
    assert participation.credit_options is not None
    [state] = participation.credit_options
    assert (state.label, state.price, state.url) == (
        "Државна квота",
        205,
        "https://payments.finki-hub.com/participation/?choice=state",
    )
    # The kind of study alone asks for every fee.
    assert len(list_payments("магистерски").payments) == len(presets)


def test_one_semester_fee_brings_the_others_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fee = {
        "id": "e-ukim",
        "title": "Е-УКИМ",
        "account": "ukim",
        "revenueCode": "723019",
        "amount": "350,00",
        "perSemester": "every",
        "url": "https://payments.finki-hub.com/e-ukim/",
    }
    presets = [*_INDEX["presets"], fee]
    monkeypatch.setattr(
        payment_tools, "get_payments", lambda: {**_INDEX, "presets": presets}
    )

    assert [p.title for p in list_payments("е-уким").payments] == ["Е-УКИМ", "ИКСА"]
    assert [p.title for p in list_payments("дупликат").payments] == ["Индекс"]


def test_every_word_of_the_query_must_match() -> None:
    [index] = list_payments("дупликат на индекс").payments

    assert index.title == "Индекс"


def test_odd_amounts_and_unknown_accounts_are_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    odd = {
        **_INDEX,
        "presets": [
            {
                "id": "x",
                "title": "Чудна уплата",
                "account": "faculty-x",
                "revenueCode": "723019",
                "amount": "по договор",
                "url": "https://payments.finki-hub.com/x/",
            },
            {
                "id": "y",
                "title": "Дропка",
                "account": "finki",
                "revenueCode": "723019",
                "amount": "1.250,50",
                "url": "https://payments.finki-hub.com/y/",
            },
        ],
    }
    monkeypatch.setattr(payment_tools, "get_payments", lambda: odd)
    strange, fraction = list_payments().payments

    assert (strange.amount, strange.budget_account) == (None, None)
    assert fraction.amount == 1250.5


def test_a_fee_without_a_purpose_code_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fee = {
        "id": "administrative-fee",
        "title": "Административна такса",
        "account": "municipality",
        "revenueCode": "722313",
        "amount": "50,00",
        "purposeCode": None,
        "url": "https://payments.finki-hub.com/administrative-fee/",
    }
    monkeypatch.setattr(
        payment_tools, "get_payments", lambda: {**_INDEX, "presets": [fee]}
    )

    assert list_payments("такса").payments[0].purpose_code == "без шифра"


def test_the_default_purpose_code_is_not_repeated() -> None:
    assert list_payments("такса").payments[0].purpose_code is None


def test_no_match_returns_every_fee_with_a_note() -> None:
    result = list_payments("школарина за пливање")

    assert len(result.payments) == len(_INDEX["presets"])
    assert result.note is not None


def test_the_committee_exam_fee_is_given_only_when_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = {
        "id": "other-finki",
        "title": "Друга уплата кон ФИНКИ",
        "revenueCode": "723019",
        "choices": [
            {"label": "Испишување", "amount": 3000},
            {"label": "Комисиско полагање испит", "amount": 2000},
        ],
        "url": "https://payments.finki-hub.com/other-finki/",
    }
    index = {**_INDEX, "presets": [*_INDEX["presets"], other]}
    monkeypatch.setattr(payment_tools, "get_payments", lambda: index)

    exam_fees = list_payments("испит")
    assert [p.title for p in exam_fees.payments] == ["Задоцнето пријавување испит"]
    everything = [v for p in list_payments().payments for v in p.variants or []]
    assert "Испишување" in {v.label for v in everything}
    assert "Комисиско полагање испит" not in {v.label for v in everything}

    [asked] = list_payments("Комисиско полагање").payments
    notes = {v.label: v.note for v in asked.variants or []}
    assert notes["Испишување"] is None
    assert "не се полага пред комисија" in (notes["Комисиско полагање испит"] or "")
    for query in ("испит пред комисија", "komisija"):
        variants = [v for p in list_payments(query).payments for v in p.variants or []]
        assert any("не се полага" in (v.note or "") for v in variants)
    # The choices of the shared index stay whole for the next question.
    assert len(other["choices"]) == 2
