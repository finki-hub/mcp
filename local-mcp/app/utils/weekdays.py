from datetime import date

_WEEKDAYS = (
    "понеделник",
    "вторник",
    "среда",
    "четврток",
    "петок",
    "сабота",
    "недела",
)


def weekday_name(day: date) -> str:
    return _WEEKDAYS[day.weekday()]
