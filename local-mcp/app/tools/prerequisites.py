import re
from collections.abc import Iterable

from app.schemas.course_details import CourseUnlock
from app.utils.http_client import get_directus_items

# Which courses name a course among their prerequisites. A prerequisite is
# the text the accreditation gives ("Оперативни системи и (Компјутерски
# мрежи или Компјутерски мрежи и безбедност)"), so the names in it are
# found as the longest known course name at each word, never by splitting
# on "и"/"или", which are also inside names.

_WORD = re.compile(r"\w+", re.UNICODE)


def name_key(text: str) -> str:
    return " ".join(_WORD.findall(text.casefold()))


type NameIndex = dict[str, list[list[str]]]


def name_index(names: Iterable[str]) -> NameIndex:
    """The words of the known names, longest first, by their first word."""
    by_first: dict[str, list[list[str]]] = {}
    for name in {name_key(name) for name in names if name}:
        words = name.split()
        if words:
            by_first.setdefault(words[0], []).append(words)
    for candidates in by_first.values():
        candidates.sort(key=len, reverse=True)
    return by_first


def named_courses(text: str, index_by_word: NameIndex) -> set[str]:
    """The known names in a prerequisite text, by their normalized key."""
    words = name_key(text).split()
    found: set[str] = set()
    index = 0
    while index < len(words):
        match = next(
            (
                candidate
                for candidate in index_by_word.get(words[index], ())
                if words[index : index + len(candidate)] == candidate
            ),
            None,
        )
        if match is None:
            index += 1
            continue
        found.add(" ".join(match))
        index += len(match)
    return found


def _linked_names(entry: dict) -> list[str]:
    """The names of the courses an accreditation subject is linked to."""
    return [
        link["course"]["name"]
        for link in entry.get("course_links") or []
        if isinstance(link.get("course"), dict) and link["course"].get("name")
    ]


def _requires_one_of(entry: dict, known: NameIndex, targets: set[str]) -> bool:
    """Whether a published subject, other than the targets, requires one."""
    generation = entry.get("generation") or {}
    text = entry.get("prerequisites")
    if not text or not generation.get("published"):
        return False
    if name_key(entry.get("name") or "") in targets:
        return False
    return bool(named_courses(text, known) & targets)


def courses_unlocked_by(course_names: Iterable[str]) -> list[CourseUnlock]:
    """
    The subjects of the published accreditations whose prerequisites name
    one of these names (a course's name and its accreditation names), newest
    accreditation first.
    """
    targets = {name_key(name) for name in course_names if name}
    entries = get_directus_items(
        "curriculum_entries",
        {
            "fields": (
                "name,prerequisites,generation.code,generation.published,"
                "course_links.course.name"
            ),
            "limit": -1,
        },
    )
    known = [entry.get("name") or "" for entry in entries]
    known += [name for entry in entries for name in _linked_names(entry)]
    index = name_index(known)
    unlocks: dict[tuple[str, str], CourseUnlock] = {}
    for entry in entries:
        if not _requires_one_of(entry, index, targets):
            continue
        code = entry["generation"]["code"]
        linked = _linked_names(entry)
        name = linked[0] if linked else entry["name"]
        unlocks.setdefault(
            (code, name),
            CourseUnlock(
                course=name, accreditation=code, prerequisites=entry["prerequisites"]
            ),
        )
    return sorted(
        unlocks.values(), key=lambda row: (-int(row.accreditation), row.course)
    )
