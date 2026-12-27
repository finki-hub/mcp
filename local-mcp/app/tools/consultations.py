from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Final

from app.schemas.consultation import (
    ConsultationsByDate,
    SlotTime,
    StaffConsultations,
    StaffSlots,
)
from app.utils.consultations_client import (
    MAX_PARALLEL_READS,
    SKOPJE,
    VISIBLE_SLOTS,
    get_consultations,
    page_user,
    recent_consultations,
    refresh_later,
)
from app.utils.http_client import get_staff

# Every active staff member's consultations in a period, read from their
# pages, so the agent can answer who has consultations on a day and who has none.
# Reading all the pages takes a while, so those read in the last day are used as
# they are and refreshed after the answer.

DEFAULT_DAYS: Final = 7
MAX_DAYS: Final = 14


def _now() -> datetime:
    return datetime.now(SKOPJE)


def _read_pages(urls: list[str]) -> list[StaffConsultations | None]:
    pages = {url: recent_consultations(url) for url in urls}
    missing = [url for url, page in pages.items() if page is None]
    with ThreadPoolExecutor(MAX_PARALLEL_READS) as pool:
        pages.update(zip(missing, pool.map(get_consultations, missing), strict=True))
    refresh_later(
        [
            url
            for url, page in pages.items()
            if url not in missing and page is not None and page.updated_at
        ]
    )
    return [pages[url] for url in urls]


def _saved_note(pages: list[StaffConsultations | None]) -> str | None:
    read = [page.updated_at for page in pages if page is not None and page.updated_at]
    if not read:
        return None
    oldest = min(map(datetime.fromisoformat, read))
    return (
        f"Дел од термините се прочитани на {oldest:%d.%m.%Y} во {oldest:%H:%M}. "
        "Кажи го тоа во одговорот и дека во меѓувреме може да има промени."
    )


def list_consultations(
    date_from: date | None = None,
    date_to: date | None = None,
    position: str | None = None,
) -> ConsultationsByDate:
    now = _now()
    today = now.date()
    ended_by = f"{today.isoformat()} {now:%H:%M}"
    start = max(date_from or today, today)
    end = date_to or start + timedelta(days=DEFAULT_DAYS - 1)
    result = ConsultationsByDate(date_from=start.isoformat(), date_to=end.isoformat())
    if end < start:
        result.error = "Последниот ден е пред првиот (или пред денес)."
        return result
    if (end - start).days >= MAX_DAYS:
        result.error = f"Периодот може да биде најмногу {MAX_DAYS} дена."
        return result

    needle = position.strip().casefold() if position else ""
    staff = [
        record
        for record in get_staff()
        if record.get("active") is True
        and page_user(record.get("consultations"))
        and needle in (record.get("position") or "").casefold()
    ]
    pages = _read_pages([record["consultations"] for record in staff])
    result.note = _saved_note(pages)

    ended: list[str] = []
    unknown: list[str] = []
    without, unavailable = [], []
    for record, page in zip(staff, pages, strict=True):
        name = record.get("name", "")
        if page is None or page.error:
            unavailable.append(name)
            continue
        listed = page.slots or []
        within = sorted(
            (slot for slot in listed if start <= date.fromisoformat(slot.date) <= end),
            key=lambda slot: (slot.date, slot.start),
        )
        coming = [slot for slot in within if f"{slot.date} {slot.end}" > ended_by]
        if within and not coming:
            # A full page may hide a later slot in the period.
            hidden = len(listed) >= VISIBLE_SLOTS and listed[-1] in within
            (unknown if hidden and end > today else ended).append(name)
            continue
        if coming:
            result.staff.append(
                StaffSlots(
                    staff=name,
                    slots=[
                        SlotTime(
                            date=slot.date,
                            day=slot.day,
                            start=slot.start,
                            end=slot.end,
                            location=slot.location,
                        )
                        for slot in coming
                    ],
                )
            )
            continue
        if len(listed) >= VISIBLE_SLOTS and date.fromisoformat(listed[-1].date) < start:
            unknown.append(name)
        else:
            without.append(name)

    result.staff.sort(
        key=lambda entry: (entry.slots[0].date, entry.slots[0].start, entry.staff)
    )
    result.ended = sorted(ended) or None
    result.without_slots = sorted(without) or None
    result.unknown = sorted(unknown) or None
    result.unavailable = sorted(unavailable) or None
    return result
