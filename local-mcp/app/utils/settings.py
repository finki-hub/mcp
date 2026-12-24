from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    Application settings.
    """

    APP_TITLE: str = "MCP"
    APP_DESCRIPTION: str = "API providing external context via MCP"
    API_VERSION: str = "1.0.0"

    HOST: str = "0.0.0.0"  # noqa: S104
    PORT: int = 8808

    DIRECTUS_URL: str = "https://data.finki-hub.com"
    DIPLOMAS_API_URL: str = "https://bachelors-api.finki-hub.com/diplomas"
    MASTERS_API_URL: str = "https://masters-api.finki-hub.com/masters"
    TIMETABLES_API_URL: str = "https://timetables-api.finki-hub.com"
    RECORDINGS_URL: str = "https://recordings.finki-hub.com"
    PAYMENTS_URL: str = "https://payments.finki-hub.com"
    STATUS_URL: str = "https://status.finki-hub.com"
    FINKI_ANNOUNCEMENTS_API_URL: str = (
        "https://finki.ukim.mk/wp-json/wp/v2/announcement"
    )
    FINKI_EVENTS_API_URL: str = "https://finki.ukim.mk/wp-json/wp/v2/event"
    FINKI_JOBS_API_URL: str = "https://finki.ukim.mk/wp-json/wp/v2/jobs-and-internships"
    CHAT_BOT_API_URL: str = "http://api:8880"
    # Where the last good FINKI board snapshots are kept across restarts; empty keeps
    # them only in memory.
    SNAPSHOT_DIR: str = ""
    # The read-only `ask_reader` login for query_data; empty leaves the tool out.
    ASK_DATABASE_URL: str = ""

    APP_REVISION: str = ""

    POSTHOG_KEY: str = ""
    POSTHOG_HOST: str = "https://eu.i.posthog.com"
