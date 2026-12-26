import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.utils import consultations_client as client

_PAGE = "https://consultations.finki.ukim.mk/display/riste.stojanov"


def _card(day: str, hours: str, location: str, extra: str = "") -> str:
    return f"""
    <div class="consultation-card"><form>
      <div class="info-item"><div><strong>Датум</strong><br>
        <span>{day}</span><span class="badge-relative">Утре</span></div></div>
      <div class="info-item"><div><strong>Време</strong><br><span>{hours}</span></div></div>
      <div class="info-item"><div><strong>Локација</strong><br><span>{location}</span></div></div>
      {extra}
    </form></div>"""


_HTML = (
    "<main>"
    + _card(
        "17.12.2026 (четврток)",
        "08:00 - 09:30",
        "Online (линк), Онлајн",
        """<div class="info-item"><div><strong>Линк</strong><br>
          <a href="https://teams.microsoft.com/l/meetup-join/abc">https://teams...</a></div></div>
          <div class="info-item"><div><strong>Пријавени студенти</strong><br>
          <div><span class="student-count-badge"><i></i><span>2</span></span></div></div></div>
          <div class="info-item"><div><strong>Инструкции</strong><br>
          <span>Внесете краток опис.</span></div></div>""",
    )
    + _card("16.12.2026 (среда)", "8:00 - 10:00", "Деканат")
    + _card("01.12.2026 (вторник)", "08:00 - 10:00", "Деканат")
    + "</main>"
)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client._cache.clear()  # noqa: SLF001
    monkeypatch.setattr(client._settings, "SNAPSHOT_DIR", str(tmp_path))  # noqa: SLF001
    monkeypatch.setattr(
        client,
        "_upcoming",
        lambda slots: [slot for slot in slots if slot.date >= "2026-12-13"],
    )


def test_parse_slots_reads_every_field_in_date_order() -> None:
    slots = client.parse_slots(_HTML)

    assert [(slot.date, slot.start) for slot in slots] == [
        ("2026-12-01", "08:00"),
        ("2026-12-16", "08:00"),
        ("2026-12-17", "08:00"),
    ]
    online = slots[-1]
    assert online.day == "четврток"
    assert online.end == "09:30"
    assert online.location == "Online (линк), Онлајн"
    assert online.link == "https://teams.microsoft.com/l/meetup-join/abc"
    assert online.registered == 2
    assert online.note == "Внесете краток опис."


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "https://finki.ukim.mk/display/x",
        "https://consultations.finki.ukim.mk/",
    ],
)
def test_other_links_are_not_consultation_pages(url: str | None) -> None:
    assert client.get_consultations(url) is None


def test_serves_upcoming_slots_and_keeps_them_through_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client, "_fetch", lambda _user: client.parse_slots(_HTML))
    first = client.get_consultations(_PAGE + "/")

    def down(_user: str) -> list[client.ConsultationSlot]:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(client, "_fetch", down)
    client._cache.clear()  # noqa: SLF001
    after_restart = client.get_consultations(_PAGE)

    assert first is not None
    assert first.url == _PAGE
    assert [slot.date for slot in first.slots or []] == ["2026-12-16", "2026-12-17"]
    assert first.updated_at is None
    assert after_restart is not None
    assert after_restart.slots == first.slots
    assert after_restart.updated_at is not None


def test_reports_an_outage_when_nothing_was_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def down(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(client, "_fetch", down)
    monkeypatch.setattr(client, "_read_saved", lambda _user: None)

    result = client.get_consultations(_PAGE)

    assert result is not None
    assert result.slots is None
    assert result.error is not None
    assert calls == ["riste.stojanov"]


def test_a_failed_read_is_not_retried_on_every_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def down(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(client, "_fetch", down)
    client._save("riste.stojanov", datetime(2026, 12, 12, tzinfo=UTC), [])  # noqa: SLF001

    client.get_consultations(_PAGE)
    client.get_consultations(_PAGE)

    assert calls == ["riste.stojanov"]


def test_all_callers_together_read_a_few_pages_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = threading.Lock()
    reading: set[str] = set()
    calls: list[str] = []
    most = 0

    def slow(user: str) -> list[client.ConsultationSlot]:
        nonlocal most
        with lock:
            calls.append(user)
            reading.add(user)
            most = max(most, len(reading))
        time.sleep(0.02)
        with lock:
            reading.remove(user)
        return []

    monkeypatch.setattr(client, "_fetch", slow)
    users = [f"user{number}" for number in range(6)]
    with ThreadPoolExecutor(12) as pool:
        list(
            pool.map(
                lambda user: client.get_consultations(
                    f"https://consultations.finki.ukim.mk/display/{user}"
                ),
                users * 2,
            )
        )

    assert most == client.MAX_PARALLEL_READS
    # The second caller of a page takes what the first one read.
    assert sorted(calls) == users


def test_a_busy_site_is_asked_once_more(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("GET", _PAGE)
    calls: list[str] = []

    def busy(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        if len(calls) == 1:
            response = httpx.Response(429, request=request)
            raise httpx.HTTPStatusError("busy", request=request, response=response)
        return client.parse_slots(_HTML)

    monkeypatch.setattr(client, "_BUSY_DELAY", 0)
    monkeypatch.setattr(client, "_fetch", busy)

    result = client.get_consultations(_PAGE)

    assert len(calls) == 2
    assert result is not None
    assert result.error is None
    assert result.slots
