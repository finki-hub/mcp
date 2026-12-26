import logging
import re

from app.schemas.recordings import RecordedCourse, RecordedCourseList
from app.utils.http_client import get_recordings
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

# The years are written in the group labels ("проф. Мишев, 2020/2021"); only
# some groups have dates.
_YEAR = re.compile(r"\b20\d{2}\b")


def _recorded_course(page: dict) -> RecordedCourse:
    sections = [s for s in page.get("sections") or [] if s.get("groups")]
    groups = [group for section in sections for group in section["groups"]]
    years = sorted(
        {
            year
            for group in groups
            for field in ("label", "from", "to")
            for year in _YEAR.findall(group.get(field) or "")
        }
    )
    return RecordedCourse(
        course=page["course"],
        semester=page.get("semester"),
        recordings=sum(group["recordings"] for group in groups),
        kinds=[section["section"] for section in sections] or None,
        years="-".join(dict.fromkeys([years[0], years[-1]])) if years else None,
    )


def list_recordings(semester: int | None = None) -> RecordedCourseList:
    """The courses with recordings on the recordings site, by semester."""
    url = Settings().RECORDINGS_URL
    try:
        courses = [_recorded_course(page) for page in get_recordings()]
    except Exception:
        logger.exception("Could not read the recordings")
        return RecordedCourseList(url=url, error="Снимките не се достапни")
    courses = sorted(
        (
            course
            for course in courses
            if course.recordings and semester in (None, course.semester)
        ),
        key=lambda course: (course.semester or 0, course.course),
    )
    return RecordedCourseList(
        total=len(courses),
        recordings=sum(course.recordings for course in courses),
        courses=courses,
        url=url,
    )
