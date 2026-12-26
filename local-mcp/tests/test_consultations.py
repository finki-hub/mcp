import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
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
    monkeypatch.setattr(client, "_site", client._Site())  # noqa: SLF001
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
    most = 0
    together = threading.Barrier(client.MAX_PARALLEL_READS)

    def slow(user: str) -> list[client.ConsultationSlot]:
        nonlocal most
        with lock:
            reading.add(user)
            most = max(most, len(reading))
        together.wait(5)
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
                users,
            )
        )

    assert most == client.MAX_PARALLEL_READS


def test_callers_of_the_same_page_share_one_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def held(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        started.set()
        assert release.wait(5)
        raise httpx.ReadTimeout("slow")

    looked = threading.Semaphore(0)
    cached = client._cached  # noqa: SLF001

    def look(user: str) -> client._Entry | None:
        looked.release()
        return cached(user)

    monkeypatch.setattr(client, "_fetch", held)
    monkeypatch.setattr(client, "_cached", look)
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(client.get_consultations, _PAGE)
        assert started.wait(5)
        others = [pool.submit(client.get_consultations, _PAGE) for _ in range(2)]
        # Once by each caller, and once by the read itself.
        assert all(looked.acquire(timeout=5) for _ in range(4))
        time.sleep(0.05)
        release.set()
        results = [caller.result(5) for caller in (first, *others)]

    assert calls == ["riste.stojanov"]
    assert all(result is not None and result.error for result in results)


def test_a_busy_site_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("GET", _PAGE)
    calls: list[str] = []

    def busy(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        if len(calls) <= 2:
            response = httpx.Response(429, request=request)
            raise httpx.HTTPStatusError("busy", request=request, response=response)
        return client.parse_slots(_HTML)

    monkeypatch.setattr(client, "_BUSY_DELAY", 0)
    monkeypatch.setattr(client, "_fetch", busy)

    result = client.get_consultations(_PAGE)

    assert len(calls) == 3
    assert result is not None
    assert result.error is None
    assert result.slots


def test_a_site_that_does_not_answer_is_not_asked_for_every_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def hang(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(client, "_fetch", hang)
    base = "https://consultations.finki.ukim.mk/display/"
    results = [client.get_consultations(f"{base}user{number}") for number in range(9)]

    assert len(calls) == 2
    assert all(result is not None and result.error for result in results)

    client._site.down_until = 0  # noqa: SLF001
    monkeypatch.setattr(client, "_fetch", lambda _user: client.parse_slots(_HTML))
    again = client.get_consultations(f"{base}user8")

    assert again is not None
    assert again.slots


def test_recent_slots_are_given_without_a_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(_user: str) -> list[client.ConsultationSlot]:
        raise AssertionError

    monkeypatch.setattr(client, "_fetch", unexpected)
    day = (datetime.now(client.SKOPJE) + timedelta(days=5)).date().isoformat()
    slots = [client.ConsultationSlot(date=day, start="10:00", end="12:00")]

    assert client.recent_consultations(_PAGE) is None

    now = datetime.now(UTC)
    client._save("riste.stojanov", now - timedelta(hours=3), slots)  # noqa: SLF001
    recent = client.recent_consultations(_PAGE)

    assert recent is not None
    assert recent.slots == slots
    assert recent.updated_at is not None


@pytest.mark.parametrize(
    ("read", "slot", "recent"),
    [
        # Another day: for a day.
        ("2026-12-20T15:00", ("2026-12-23", "12:00"), True),
        ("2026-12-20T13:00", ("2026-12-23", "12:00"), False),
        # Today: for an hour, and only until the slot ends.
        ("2026-12-21T13:30", ("2026-12-21", "16:00"), True),
        ("2026-12-21T12:30", ("2026-12-21", "16:00"), False),
        ("2026-12-21T13:30", ("2026-12-21", "13:45"), False),
        # Ended since the page was read, or before that.
        ("2026-12-20T15:00", ("2026-12-20", "16:00"), False),
        ("2026-12-20T17:00", ("2026-12-20", "16:00"), True),
    ],
)
def test_how_long_a_saved_page_is_recent(
    read: str, slot: tuple[str, str], *, recent: bool
) -> None:
    day, end = slot
    slots = [client.ConsultationSlot(date=day, start="08:00", end=end)]
    fetched_at = datetime.fromisoformat(read).replace(tzinfo=client.SKOPJE)
    now = datetime(2026, 12, 21, 14, tzinfo=client.SKOPJE)

    assert client._is_recent(fetched_at, slots, now) is recent  # noqa: SLF001


def test_a_page_waits_for_one_refresh_only(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def held(user: str) -> list[client.ConsultationSlot]:
        calls.append(user)
        started.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(client, "_fetch", held)
    monkeypatch.setattr(client, "_TTL", 0)
    urls = [_PAGE, _PAGE.replace("riste", "sasho")]
    client.refresh_later(urls)
    assert started.wait(5)
    for _ in range(5):
        client.refresh_later(urls)
    release.set()
    client._refresher.submit(int).result(5)  # noqa: SLF001

    assert sorted(calls) == ["riste.stojanov", "sasho.stojanov"]
    assert not client._refreshing  # noqa: SLF001


def test_a_damaged_saved_page_is_read_again(tmp_path: Path) -> None:
    saved = tmp_path / "consultations" / "riste.stojanov.json"
    saved.parent.mkdir()
    saved.write_text("null", encoding="utf-8")

    assert client.recent_consultations(_PAGE) is None
