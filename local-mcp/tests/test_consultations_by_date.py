from datetime import date, datetime

import pytest

from app.schemas.consultation import ConsultationSlot, StaffConsultations
from app.tools import consultations as tools

_PAGE = "https://consultations.finki.ukim.mk/display/"


def _staff(
    name: str, user: str, position: str = "Доцент", *, active: bool = True
) -> dict:
    return {
        "name": name,
        "active": active,
        "position": position,
        "consultations": _PAGE + user,
    }


def _slot(day: str, start: str = "10:00") -> ConsultationSlot:
    return ConsultationSlot(date=day, start=start, end="12:00", location="Б1")


_PAGES = {
    "ana": StaffConsultations(url=_PAGE + "ana", slots=[_slot("2026-12-22")]),
    "boris": StaffConsultations(
        url=_PAGE + "boris",
        slots=[_slot("2026-12-21", "12:00"), _slot("2026-12-21", "08:00")],
    ),
    "vera": StaffConsultations(url=_PAGE + "vera", slots=[_slot("2027-01-05")]),
    "goce": StaffConsultations(
        url=_PAGE + "goce",
        slots=[_slot("2026-12-21"), _slot("2026-12-22"), _slot("2026-12-23")],
    ),
    "dime": StaffConsultations(url=_PAGE + "dime", error="Не е достапна."),
}


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools,
        "get_staff",
        lambda: [
            _staff("Ана", "ana", "Редовен професор"),
            _staff("Борис", "boris"),
            _staff("Вера", "vera"),
            _staff("Горан", "goce"),
            _staff("Диме", "dime"),
            _staff("Ели", "eli", active=False),
            {"name": "Жана", "active": True, "consultations": None},
        ],
    )
    monkeypatch.setattr(
        tools, "get_consultations", lambda url: _PAGES[url.rsplit("/", 1)[1]]
    )

    monkeypatch.setattr(tools, "recent_consultations", lambda _url: None)
    monkeypatch.setattr(
        tools, "_now", lambda: datetime(2026, 12, 21, 7, tzinfo=tools.SKOPJE)
    )


def test_lists_slots_in_order_and_who_has_none() -> None:
    result = tools.list_consultations(date_to=date(2026, 12, 22))

    assert (result.date_from, result.date_to) == ("2026-12-21", "2026-12-22")
    assert [
        (entry.staff, [(slot.date, slot.start) for slot in entry.slots])
        for entry in result.staff
    ] == [
        ("Борис", [("2026-12-21", "08:00"), ("2026-12-21", "12:00")]),
        ("Горан", [("2026-12-21", "10:00"), ("2026-12-22", "10:00")]),
        ("Ана", [("2026-12-22", "10:00")]),
    ]
    assert result.staff[0].slots[0].location == "Б1"
    assert result.without_slots == ["Вера"]
    assert result.unavailable == ["Диме"]
    assert result.unknown is None


def test_leaves_out_slots_that_have_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools, "_now", lambda: datetime(2026, 12, 21, 12, tzinfo=tools.SKOPJE)
    )
    pages = _PAGES | {
        "boris": StaffConsultations(
            url=_PAGE + "boris",
            slots=[
                _slot("2026-12-21", "08:00"),
                _slot("2026-12-21", "11:30").model_copy(update={"end": "13:30"}),
            ],
        )
    }
    monkeypatch.setattr(
        tools, "get_consultations", lambda url: pages[url.rsplit("/", 1)[1]]
    )

    result = tools.list_consultations(date_to=date(2026, 12, 21))

    assert [
        (entry.staff, [slot.start for slot in entry.slots]) for entry in result.staff
    ] == [("Борис", ["11:30"])]
    assert result.ended == ["Горан"]
    assert result.without_slots == ["Ана", "Вера"]


def test_a_full_page_of_ended_slots_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tools, "_now", lambda: datetime(2026, 12, 23, 12, tzinfo=tools.SKOPJE)
    )
    today = StaffConsultations(
        url=_PAGE + "goce",
        slots=[_slot("2026-12-23", start) for start in ("08:00", "09:00", "10:00")],
    )
    monkeypatch.setattr(tools, "get_consultations", lambda _url: today)

    assert "Горан" in (tools.list_consultations().unknown or [])
    assert "Горан" in (tools.list_consultations(date_to=date(2026, 12, 23)).ended or [])


def test_a_full_page_before_the_period_is_unknown() -> None:
    result = tools.list_consultations(date(2026, 12, 28), date(2027, 1, 6))

    assert [entry.staff for entry in result.staff] == ["Вера"]
    assert result.unknown == ["Горан"]
    assert result.without_slots == ["Ана", "Борис"]


def test_filters_by_position() -> None:
    result = tools.list_consultations(position="редовен")

    assert [entry.staff for entry in result.staff] == ["Ана"]
    assert result.without_slots is None


def test_defaults_to_a_week_from_today() -> None:
    result = tools.list_consultations(date_from=date(2026, 1, 1))

    assert (result.date_from, result.date_to) == ("2026-12-21", "2026-12-27")


@pytest.mark.parametrize(
    ("date_from", "date_to"),
    [(date(2026, 12, 23), date(2026, 12, 22)), (None, date(2027, 1, 4))],
)
def test_rejects_a_bad_period(date_from: date | None, date_to: date) -> None:
    result = tools.list_consultations(date_from, date_to)

    assert result.error
    assert result.staff == []


def test_saved_pages_are_used_at_once_and_refreshed_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read: list[str] = []
    refreshed: list[str] = []

    def fetch(url: str) -> StaffConsultations:
        read.append(url)
        return _PAGES[url.rsplit("/", 1)[1]]

    saved = {
        _PAGE + "ana": _PAGES["ana"].model_copy(
            update={"updated_at": "2026-12-21T09:05+01:00"}
        ),
        _PAGE + "boris": _PAGES["boris"],
    }
    monkeypatch.setattr(tools, "recent_consultations", saved.get)
    monkeypatch.setattr(tools, "get_consultations", fetch)
    monkeypatch.setattr(tools, "refresh_later", refreshed.extend)

    result = tools.list_consultations()

    assert [entry.staff for entry in result.staff] == ["Борис", "Горан", "Ана"]
    assert sorted(read) == [_PAGE + "dime", _PAGE + "goce", _PAGE + "vera"]
    assert refreshed == [_PAGE + "ana"]
    assert result.note is not None
    assert "21.12.2026 во 09:05" in result.note


def test_pages_read_just_now_need_no_note() -> None:
    assert tools.list_consultations().note is None
