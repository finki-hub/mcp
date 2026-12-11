from datetime import datetime
from typing import NamedTuple
from zoneinfo import ZoneInfo

# When a course of an accreditation can be enrolled and passed, by FINKI's
# rule: it is activated when the accreditation's first generation reaches
# the study year that recommends it, and deactivated eight years later. A
# winter (odd semester) course can be passed until the September session of
# its last year, a summer (even semester) one until the January session
# after it. Dates are YYYY-MM-DD texts, which compare in date order; the
# same rule FINKI Hub's courses.json publishes.

_SKOPJE = ZoneInfo("Europe/Skopje")


class StudyWindow(NamedTuple):
    available_from: str
    available_until: str


def study_window(accreditation: int, semester: int) -> StudyWindow:
    start = accreditation + (semester + 1) // 2 - 1
    until = f"{start + 8}-09-30" if semester % 2 == 1 else f"{start + 9}-01-31"
    return StudyWindow(f"{start}-10-01", until)


def skopje_today() -> str:
    return datetime.now(_SKOPJE).date().isoformat()


def is_open(window: StudyWindow, today: str | None = None) -> bool:
    day = today or skopje_today()
    return window.available_from <= day <= window.available_until
