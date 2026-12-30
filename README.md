# FINKI HUB / MCP

Model Context Protocol (MCP) server for FINKI Hub data.

## Structure

- **`local-mcp/`** - Course management MCP server
- **`data/`** - Course participants and staff JSON files

## Quick Start

### Clone

```bash
git clone https://github.com/finki-hub/mcp.git
cd mcp
```

### Local development

```bash
cd local-mcp
uv sync
uv run python -m app.main
```

### Docker

```bash
docker compose up -d
```

Server runs on `http://localhost:8808`

### Environment

- `DIRECTUS_URL` - FINKI Hub Directus base URL, read for the study programs (default `https://data.finki-hub.com`)

## Tools

- Filter courses by program, semester or winter/summer term, name or abbreviation, and enrolled-student range in one call; list outputs are compact, paginated (`limit`/`offset`) and flag truncation
- List FINKI study programs for all three cycles from Directus (`list_study_programs`: names, duration, accreditation, language of instruction where officially confirmed, awarded degree title, total ECTS, master's coordinator; with `details`, the description and curriculum rules, and a master's program's layout: mandatory courses and elective slots per semester, and its elective lists, for at most 5 programs; a longer list gets descriptions only, up to 20 different ones)
- Ask who teaches what, when and where in the latest main timetable (`schedule`: by staff member, course or abbreviation, room and/or class, optionally one day; from Directus, with courses, rooms and staff already matched)
- Plan a week without clashes (`plan_timetable`: for up to 10 courses, one group's lectures and exercises of each from the latest main timetable, with a preferred group, days off and hours; else the courses that always clash)
- Get a course with what is asked for (`get_course`: by name or abbreviation, plus `curricula` per accreditation, `syllabus` objectives and content, `equivalencies` across accreditations, `enrollments` per year, `teaching` from the latest main timetable the course is taught in, `schedule` in the current one, `programs` for the master's programs a course is in, `literature` for the books its syllabus lists per accreditation, `teaching_history` for who taught it in each year, `unlocks` for the courses whose prerequisites name it; master's courses included, same-named courses told apart by cycle)
- Search theses by student (name or index), committee member and role, year and topic (`find_theses`: in titles and abstracts, bachelor's and master's, newest first); `get_diploma`/`get_master` give one thesis in full
- Ranked statistics in one call (`stats`: `top_courses` by enrollment in an academic year, `theses_per_year` overall or for one mentor, `top_mentors`, `teaching_load` and `courses_per_teacher` in the current timetable)
- Get the dean's office (dean and vice deans) or the faculty student assembly (ФСС) of the current or a past term (`get_leadership`)
- List exams from the exam session schedules (`list_exams`: date, time and rooms, or by arrangement; by course or abbreviation in this and the last academic year, by session, by dates, or only upcoming; without filters, the newest session; with `changes`, what new versions of the schedules changed)
- List the internships advertised at FINKI in the last 18 months, by technology (`list_internships`)
- List FINKI's current partners (companies, startups, public institutions, NGOs) by tier or name (`list_partners`)
- List every course with recordings on the recordings site, with their number and years (`list_recordings`)
- Tell which FINKI and UKIM services answer now, from the public Uptime Kuma page (`list_service_status`)
- Read the academic calendar of each cycle: teaching periods, colloquium weeks, exam sessions and non-working days, with their first and last days (`academic_calendar`)
- Get a staff member with what is asked for (`get_staff`: profile, plus `teaching`, `schedule`, `theses` counts and recent mentorships, `programs` they coordinate, `teaching_history` for the courses they taught in each year)
- Fuzzy query matching support
- Course lookup by abbreviation (Cyrillic or Latin, e.g. `АПС`, `БнП`/`БП`, `paps`); shared abbreviations return all matching courses as suggestions
- Search FINKI announcements from finki.ukim.mk (`search_announcements`: deadlines for semester enrollment, exam registration, admission rounds, scholarships; Cyrillic or Latin keywords) and read one in full (`get_announcement`); with `board`, the same for FINKI's events and its job and internship posts

## License

This project is licensed under the terms of the MIT license.
