"""Job audit report: the project's central deliverable.

The project is audit-only: it collects and evaluates postings through
three channels (script, Hermes in the browser, career-ops) and generates
this report. The user applies manually, one posting at a time, from the
links here. No code in this project fills in forms or submits
applications.

The note never fakes success: the Execution Log records each stage as
Completed/Partial/Failed/Pending with a timestamp and errors, and
priority is recomputed at render time (age and last-seen date), not only
at first evaluation.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import ATS_SOURCES, ROOT, atomic_write_text, job_age_days, parse_instant

MAIN_DECISIONS = {"priority", "auto_apply", "review"}
# Stage display order and names in the note (Execution Log and Found by).
STAGES = {
    "script": "Script",
    "hermes": "Hermes",
    "career-ops": "Career Ops",
}
STAGE_STATUS_LABEL = {
    "ok": "Completed",
    "parcial": "Partial",
    "falhou": "Failed",
}
TZ = ZoneInfo("America/Bahia")
_MONTHS_FULL = ["January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November",
                "December"]
_MONTHS_ABBR = [m[:3] for m in _MONTHS_FULL]


def sanitize(text) -> str:
    """Make an external field safe for the note: one line, no live Markdown.

    Only characters with formatting power mid-line are escaped (backslash,
    backtick, ``*``, ``_``, ``[ ]``); parentheses, ``|``, ``#``, and ``<>``
    mid-text are harmless, and escaping them would only litter the note with
    visible backslashes.

    Args:
        text: External value to flatten; ``None`` becomes an empty string.

    Returns:
        The single-line, Markdown-escaped text.
    """
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    return re.sub(r"([\\`*_\[\]])", r"\\\1", flat)


def safe_url(url) -> str | None:
    """Validate a URL for display in the note.

    Args:
        url: Candidate URL; whitespace is stripped before parsing.

    Returns:
        The URL with parentheses percent-encoded, or ``None`` when it is not
        an http/https URL with a host.
    """
    raw = re.sub(r"\s+", "", str(url or ""))
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return raw.replace("(", "%28").replace(")", "%29")


def _format_day(day: date) -> str:
    """Format a date in full, e.g. ``December 23, 2026``.

    Args:
        day: Date to format.

    Returns:
        The full English month name, day, and year.
    """
    return f"{_MONTHS_FULL[day.month - 1]} {day.day}, {day.year}"


def _format_day_abbr(day: date) -> str:
    """Format a date abbreviated, e.g. ``Dec 23, 2026``.

    Args:
        day: Date to format.

    Returns:
        The abbreviated English month name, day, and year.
    """
    return f"{_MONTHS_ABBR[day.month - 1]} {day.day}, {day.year}"


def _parse_local_instant(value) -> datetime | None:
    """Parse a stage timestamp into America/Bahia time.

    Naive values are treated as local time (``record_stage`` writes an
    offset; the legacy format may not have one).

    Args:
        value: ISO timestamp text, possibly empty or ``None``.

    Returns:
        The aware datetime in America/Bahia, or ``None`` when unparseable.
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return parse_instant(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def _format_timestamp(dt: datetime) -> str:
    """Format a datetime for the Execution Log.

    Args:
        dt: Datetime to render, converted to America/Bahia first.

    Returns:
        Text such as ``Dec 23, 2026, 17:00:00 BRT``.
    """
    local = dt.astimezone(TZ)
    return (f"{_format_day_abbr(local.date())}, "
            f"{local:%H:%M:%S} BRT")


def _published_label(posted_at) -> str:
    """Build the ``Published:`` label from ``posted_at``.

    A plain date (YYYY-MM-DD) or naive datetime counts by its literal day,
    without slipping a day through timezone conversion.

    Args:
        posted_at: Stored publication date or datetime text.

    Returns:
        An abbreviated date such as ``Dec 18, 2026``, or ``Not provided``
        when there is no valid date.
    """
    text = str(posted_at or "").strip()
    if not text:
        return "Not provided"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        dt = parse_instant(text)
        if dt is None:
            return "Not provided"
    day = dt.astimezone(TZ).date() if dt.tzinfo else dt.date()
    return _format_day_abbr(day)


def stage_of(source: str) -> str:
    """Map a job source to its audit stage.

    Args:
        source: Stored source name (ATS, ``github:...``, ``career-ops``,
            ``demo``, or a browser/discovery source).

    Returns:
        One of ``script``, ``hermes``, or ``career-ops``.
    """
    if source == "career-ops":
        return "career-ops"
    if source in ATS_SOURCES or source.startswith("github:") or source == "demo":
        return "script"
    return "hermes"


def today_local() -> date:
    """Return today's date in America/Bahia.

    Returns:
        The current local date.
    """
    return datetime.now(TZ).date()


def _stages_path(out_dir: Path) -> Path:
    """Return the stage-state file path for a reports directory.

    Args:
        out_dir: Reports directory holding the daily notes.

    Returns:
        Path of the ``.etapas.json`` file inside ``out_dir``.
    """
    return out_dir / ".etapas.json"


def load_stages(out_dir: Path) -> dict:
    """Load recorded stage state, tolerating a missing or corrupt file.

    A corrupt file is not silently dropped: a copy is preserved next to it
    and a warning is printed.

    Args:
        out_dir: Reports directory holding ``.etapas.json``.

    Returns:
        Mapping of ISO date to per-stage entries, or an empty dict.
    """
    path = _stages_path(out_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        # A corrupt file does not vanish silently: keep a copy and warn.
        backup = path.with_suffix(".json.corrompido")
        try:
            backup.write_text(path.read_text(encoding="utf-8", errors="replace"),
                              encoding="utf-8")
        except Exception:
            pass
        print(f"AVISO: {path} corrompido; cópia em {backup}. Etapas voltam a pendente.")
        return {}


def record_stage(out_dir: Path, stage: str, note_date: date,
                 status: str = "ok", counts: dict | None = None,
                 errors: list | None = None) -> dict:
    """Record a stage's honest outcome: ``ok``, ``parcial``, or ``falhou``.

    Counts are merged so a partial command (GitHub only, boards only) does
    not erase what the full stage already recorded today; status and errors
    are the latest ones. Errors are stored raw and sanitized only at render
    time, avoiding double escaping.

    Args:
        out_dir: Reports directory holding ``.etapas.json``.
        stage: Stage key: ``script``, ``hermes``, or ``career-ops``.
        note_date: Date of the note the stage belongs to.
        status: ``ok``, ``parcial``, or ``falhou``.
        counts: Optional counters merged into any counts recorded earlier
            today for this stage.
        errors: Optional error messages; each is truncated and at most 20
            are kept.

    Returns:
        The full stage-state mapping after the update.
    """
    stages = load_stages(out_dir)
    day = stages.setdefault(note_date.isoformat(), {})
    previous = day.get(stage) if isinstance(day.get(stage), dict) else {}
    # Count merge: a partial command (GitHub only, boards only) does not erase
    # what the full stage already recorded today; status/errors are the latest.
    # Errors are stored raw and sanitized only at render time (no double escaping).
    day[stage] = {
        "status": status,
        "finished_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "counts": {**(previous.get("counts") or {}), **(counts or {})},
        "errors": [str(e)[:300] for e in (errors or [])][:20],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(_stages_path(out_dir),
                      json.dumps(stages, ensure_ascii=False, indent=2))
    return stages


def _execution_log(day_stages: dict) -> list[str]:
    """Build the Execution Log lines for one day's stages.

    Honest status survives the compact format: Partial/Failed and the error
    line stay in the note; counts live in ``.etapas.json``.

    Args:
        day_stages: Mapping of stage key to its recorded entry for the day.

    Returns:
        Markdown lines for the Script/Hermes/Career Ops blocks plus the
        Last Updated/Updated By footer.
    """
    lines = ["## Execution Log", ""]
    latest: tuple[datetime, int, str] | None = None
    for index, (key, label) in enumerate(STAGES.items()):
        entry = day_stages.get(key)
        if isinstance(entry, str):  # legacy format: timestamp only
            entry = {"status": "ok", "finished_at": entry, "errors": []}
        if not isinstance(entry, dict) or not entry:
            lines += [f"**{label}:** Pending  ",
                      "**Last Run:** Not run yet", ""]
            continue
        status = STAGE_STATUS_LABEL.get(entry.get("status", "ok"),
                                        sanitize(entry.get("status")))
        finished = _parse_local_instant(entry.get("finished_at"))
        lines += [f"**{label}:** {status}  ",
                  "**Last Run:** " + (_format_timestamp(finished)
                                       if finished else "Not run yet")]
        errors = entry.get("errors") or []
        if errors:
            detail = "; ".join(sanitize(e) for e in errors[:5])
            if len(errors) > 5:
                detail += f"; … and {len(errors) - 5} more"
            lines.append(f"**Errors:** {detail}")
        lines.append("")
        if finished and (latest is None
                         or (finished, index) >= (latest[0], latest[1])):
            latest = (finished, index, label)
    if latest:
        updated_at, updated_by = latest[0], latest[2]
    else:
        updated_at, updated_by = datetime.now(TZ), "—"
    lines += [f"**Last Updated:** {_format_timestamp(updated_at)}  ",
              f"**Updated By:** {updated_by}", ""]
    return lines


# Current checkbox: a single "- [ ] Applied". Earlier formats (two
# EN/PT checkboxes) stay readable so existing marks migrate.
_CHECKBOX_RE = re.compile(
    r"^- \[( |x|X)\] (Applied|Apliquei)"
    r"(?:\s+\[( |x|X)\] (Skipped|Pulei))?\s*$")
_OLD_CHECKBOX_RE = re.compile(r"^- \[x\] (Applied|Skipped|Apliquei|Pulei)\b", re.I)


def _unescape(text: str) -> str:
    """Remove backslashes added by :func:`sanitize`.

    Args:
        text: Sanitized text read back from a note.

    Returns:
        The text with every backslash removed.
    """
    return text.replace("\\", "")


def _marks_from_note(note_path: Path) -> dict[str, str]:
    """Read checked checkboxes, only in the exact formats we generate.

    The current format is a full block (**title**/Company:/bare URL); the
    legacy one is ``### N. [score] title — company`` plus an apply-manually
    line. A forged line inside an external field cannot hijack mark
    preservation: title/company are sanitized onto a single line and the
    current block requires the complete title, Company, Published, Found by,
    URL, checkbox sequence.

    Args:
        note_path: Note file to scan; a missing file yields no marks.

    Returns:
        Mapping of URL (and fallback ``heading:title — company`` keys) to
        the raw checked checkbox line.
    """
    marks: dict[str, str] = {}
    if not note_path.exists():
        return marks
    lines = [line.rstrip() for line in
             note_path.read_text(encoding="utf-8", errors="replace").splitlines()]

    def save(url, heading, mark_line):
        """Store a mark under its URL and fallback heading keys.

        The fallback title-company key survives a URL promotion even if the
        promotion happens before the next note generation.

        Args:
            url: Job URL key, or ``None``/empty when unknown.
            heading: ``title — company`` fallback key, or ``None``/empty.
            mark_line: Raw checked checkbox line to store.
        """
        if url:
            marks[url] = mark_line
        if heading:
            # Fallback title-company key: survives URL promotion
            # even if it happens before the next note generation.
            marks[f"heading:{heading}"] = mark_line

    current_url = None      # legacy format
    current_heading = None  # legacy format
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        # --- current format: full block in exact sequence ---
        title = re.match(r"^\*\*(.+)\*\*$", line)
        if title and i + 7 < len(lines):
            company = re.match(r"^Company: (.+?)\s*$", lines[i + 2].strip())
            published = re.match(r"^Published: .+$", lines[i + 3].strip())
            found = re.match(r"^Found by: (Script|Hermes|Career Ops)$",
                             lines[i + 4].strip())
            url_line = lines[i + 6].strip()
            checkbox = _CHECKBOX_RE.match(lines[i + 8].strip()) \
                if i + 8 < len(lines) else None
            if (lines[i + 1].strip() == "" and company and published
                    and found and lines[i + 5].strip() == ""
                    and lines[i + 7].strip() == "" and checkbox):
                if "x" in (checkbox.group(1).lower(),
                           (checkbox.group(3) or " ").lower()):
                    url = url_line if safe_url(url_line) == url_line else None
                    heading = (f"{_unescape(title.group(1))} — "
                               f"{_unescape(company.group(1))}")
                    save(url, heading, lines[i + 8].strip())
                current_url = current_heading = None
                i += 9
                continue
        # --- legacy format ---
        h = re.match(r"^### \d+\. \[[^\]]*\] (.+)$", line)
        if h:
            current_heading = _unescape(h.group(1))
            current_url = None
        elif line.startswith("## "):
            current_url = current_heading = None
        else:
            m = re.search(r"Aplicar manualmente:\*\*\s*(\S+)", line)
            checkbox = _CHECKBOX_RE.match(line)
            marked = bool(_OLD_CHECKBOX_RE.match(line)) or bool(
                checkbox and "x" in (checkbox.group(1).lower(),
                                     (checkbox.group(3) or " ").lower()))
            if m:
                current_url = m.group(1)
            elif marked and (current_url or current_heading):
                save(current_url, current_heading, line)
        i += 1
    return marks


def sync_marks_to_db(conn, out_dir: Path, note_date: date) -> dict[str, str]:
    """Persist Applied marks in SQLite, keyed by ``dedupe_hash`` (M1).

    Marking any copy (dated note, ``fila.md``, ``auditoria-vagas.md``)
    persists, survives URL promotion, and survives the job leaving and
    re-entering the queue. The most recent previous dated note is read too,
    since the user may mark Applied at night after that day's note.

    Args:
        conn: Open SQLite connection to the jobs database.
        out_dir: Reports directory holding the notes.
        note_date: Date of the note being generated.

    Returns:
        Mapping of ``dedupe_hash`` to the stored user mark for every marked
        job.
    """
    found: dict[str, str] = {}
    # The mark may have been made in yesterday's note (the user marks
    # Applied at night and the next generation is already today's note): read the
    # most recent previous dated note, today's note, and the copies.
    previous = sorted(
        f.name for f in out_dir.glob("????-??-??.md")
        if f.name < f"{note_date.isoformat()}.md")
    names = ([previous[-1]] if previous else []) + [
        f"{note_date.isoformat()}.md", "fila.md", "auditoria-vagas.md"]
    for name in names:
        found.update(_marks_from_note(out_dir / name))
    if found:
        now = datetime.now(timezone.utc).isoformat()
        for row in conn.execute("SELECT id, url, title, company FROM jobs").fetchall():
            mark = found.get(safe_url(row["url"]) or "") or found.get(
                f"heading:{row['title']} — {row['company']}")
            if mark:
                conn.execute("UPDATE jobs SET user_mark=?, user_mark_at=? WHERE id=?",
                             (_normalize_mark(mark), now, row["id"]))
        conn.commit()
    return {r["dedupe_hash"]: r["user_mark"] for r in conn.execute(
        "SELECT dedupe_hash, user_mark FROM jobs WHERE user_mark IS NOT NULL")}


def _row_get(row, key, default=None):
    """Read a column from a database row, tolerating missing columns.

    Args:
        row: SQLite row (or mapping-like object) to read from.
        key: Column name to fetch.
        default: Value returned when the column is absent or unreadable.

    Returns:
        The column value, or ``default``.
    """
    try:
        return row[key]
    except Exception:
        return default


def effective_decision(row, note_date: date, max_age_days: int = 14) -> str:
    """Recompute a decision's freshness at render time.

    Age is recalculated today and the last-seen date is honored: a priority
    job from 13 days ago does not stay in the main queue at 20 days, and a
    board job missing from recent collections leaves the main queue.

    Args:
        row: Job row with ``decision``, ``posted_at``, ``score``, ``source``,
            and ``last_seen_at`` columns.
        note_date: Date of the note being rendered.
        max_age_days: Age above which a job leaves the main queue.

    Returns:
        The effective decision string for rendering.
    """
    decision = row["decision"]
    if decision not in MAIN_DECISIONS:
        return decision
    age = job_age_days(row["posted_at"] or "")
    if age is not None and age > max_age_days:
        return "manual_old" if (row["score"] or 0) >= 55 else "discard"
    last_seen = parse_instant(_row_get(row, "last_seen_at") or "")
    if row["source"] in ATS_SOURCES and last_seen is not None:
        if last_seen.astimezone(TZ).date() < note_date - timedelta(days=3):
            return "manual_old"
    return decision


def _mark_state(mark: str | None) -> str | None:
    """Interpret a stored mark as ``applied``, ``skipped``, or ``None``.

    Reads every format ever generated: the single Applied checkbox, the
    two-checkbox EN/PT format, and the legacy checked apply/skip line. When
    both boxes are checked, Applied wins (the application happened).

    Args:
        mark: Raw stored checkbox line, or ``None``.

    Returns:
        ``applied``, ``skipped``, or ``None`` when unmarked/unrecognized.
    """
    if not mark:
        return None
    text = mark.strip()
    checkbox = _CHECKBOX_RE.match(text)
    if checkbox:
        if checkbox.group(1).lower() == "x":
            return "applied"
        if (checkbox.group(3) or " ").lower() == "x":
            return "skipped"
        return None
    old = _OLD_CHECKBOX_RE.match(text)
    if old:
        return ("applied" if old.group(1).lower() in ("applied", "apliquei")
                else "skipped")
    return None


def _normalize_mark(mark: str) -> str:
    """Return the canonical SQLite representation of a mark.

    A legacy Skipped mark is not lost in migration even though it is no
    longer rendered.

    Args:
        mark: Raw checkbox line in any generated format.

    Returns:
        ``- [x] Applied``, ``- [x] Skipped``, or the input unchanged when
        unrecognized.
    """
    state = _mark_state(mark)
    if state == "applied":
        return "- [x] Applied"
    if state == "skipped":
        return "- [x] Skipped"
    return mark


def _checkbox_line(mark: str | None) -> str:
    """Render the job's single checkbox line.

    Leaving it unchecked is an implicit Skipped: the job drops out of the
    following days' notes (see ``note_shown_on``).

    Args:
        mark: Stored mark for the job, or ``None``.

    Returns:
        ``- [x] Applied`` when marked applied, else ``- [ ] Applied``.
    """
    applied = _mark_state(mark) == "applied"
    return f"- [{'x' if applied else ' '}] Applied"


def _job_block(row, marks: dict | None = None) -> list[str]:
    """Render one job's Markdown block for the note.

    Args:
        row: Job row with title, company, URL, posted date, and source.
        marks: Optional mapping of ``dedupe_hash``/URL to stored marks;
            falls back to the row's own ``user_mark``.

    Returns:
        Markdown lines for the block, ending with the Applied checkbox.
    """
    url = safe_url(row["url"])
    mark = (marks or {}).get(_row_get(row, "dedupe_hash") or "") \
        or (marks or {}).get(url or "") or _row_get(row, "user_mark")
    return [
        "---",
        "",
        f"**{sanitize(row['title'])}**",
        "",
        f"Company: {sanitize(row['company'])}  ",
        f"Published: {_published_label(row['posted_at'])}  ",
        f"Found by: {STAGES[stage_of(row['source'])]}",
        "",
        url if url else "(invalid URL removed)",
        "",
        _checkbox_line(mark),
        "",
    ]


def _shown_before(row, note_date: date) -> bool:
    """Check whether a job already appeared in an earlier day's note.

    Args:
        row: Job row, possibly carrying a ``note_shown_on`` column.
        note_date: Date of the note being rendered.

    Returns:
        True when ``note_shown_on`` parses to a date before ``note_date``.
    """
    raw = str(_row_get(row, "note_shown_on") or "").strip()
    if not raw:
        return False
    try:
        shown = date.fromisoformat(raw[:10])
    except ValueError:
        return False
    return shown < note_date


def _render_audit_report(conn, note_date: date | None = None,
                         stages: dict | None = None,
                         marks: dict | None = None,
                         max_age_days: int = 14) -> tuple[str, list[int]]:
    """Render the note and also return the ids included in it.

    Single-checkbox semantics: a job shown one day and not marked Applied
    is an implicit Skipped and does not return in later notes (it stays in
    the database, outside the discarded count). A job marked Applied keeps
    appearing while valid. A legacy Skipped mark excludes it from the next
    generation on.

    Args:
        conn: Open SQLite connection to the jobs database.
        note_date: Date of the note; defaults to today in America/Bahia.
        stages: Stage-state mapping as returned by :func:`load_stages`.
        marks: Mapping of ``dedupe_hash``/URL to stored marks.
        max_age_days: Age above which a job leaves the main queue.

    Returns:
        A ``(markdown, included_ids)`` tuple.
    """
    note_date = note_date or today_local()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    shown_expr = "note_shown_on" if "note_shown_on" in cols \
        else "NULL AS note_shown_on"
    mark_expr = "user_mark" if "user_mark" in cols else "NULL AS user_mark"
    # Render without description: the note does not need it and the DB grows.
    rows = conn.execute(
        f"""SELECT id, dedupe_hash, source, company, title, url,
                  posted_at, score, decision, last_seen_at, {mark_expr},
                  {shown_expr}
           FROM jobs ORDER BY score DESC, id DESC""").fetchall()
    # Priority from the effective decision (freshness recomputed today):
    # High = priority/auto_apply; Medium = review with score >= 55;
    # Low = review with score < 55 and manual_old. Discarded are only counted.
    sections: dict[str, list] = {"High Priority": [],
                                 "Medium Priority": [],
                                 "Low Priority": []}
    discarded = 0
    for row in rows:
        eff = effective_decision(row, note_date, max_age_days)
        if eff == "discard":
            discarded += 1
            continue
        if eff not in ("priority", "auto_apply", "review", "manual_old"):
            continue
        mark = (marks or {}).get(_row_get(row, "dedupe_hash") or "") \
            or (marks or {}).get(safe_url(row["url"]) or "") \
            or _row_get(row, "user_mark")
        state = _mark_state(mark)
        if state == "skipped":
            continue  # explicitly skipped (legacy format)
        if state != "applied" and _shown_before(row, note_date):
            continue  # Implicit Skipped: shown before, not marked
        if eff in ("priority", "auto_apply"):
            sections["High Priority"].append(row)
        elif eff == "review":
            key = ("Medium Priority" if (row["score"] or 0) >= 55
                   else "Low Priority")
            sections[key].append(row)
        else:  # manual_old
            sections["Low Priority"].append(row)
    day_stages = (stages or {}).get(note_date.isoformat(), {})
    lines = [f"# {_format_day(note_date)}", ""]
    lines += _execution_log(day_stages)
    included: list[int] = []
    for name, jobs in sections.items():
        lines += [f"## {name}", ""]
        for row in jobs:
            included.append(row["id"])
            lines += _job_block(row, marks)
    lines += ["## Discarded Jobs", "", f"**{discarded:,}**", ""]
    return "\n".join(lines), included


def render_audit_report(conn, note_date: date | None = None,
                        stages: dict | None = None,
                        marks: dict | None = None,
                        max_age_days: int = 14) -> str:
    """Render the daily audit note as Markdown.

    Args:
        conn: Open SQLite connection to the jobs database.
        note_date: Date of the note; defaults to today in America/Bahia.
        stages: Stage-state mapping as returned by :func:`load_stages`.
        marks: Mapping of ``dedupe_hash``/URL to stored marks.
        max_age_days: Age above which a job leaves the main queue.

    Returns:
        The note's Markdown content.
    """
    content, _included = _render_audit_report(
        conn, note_date, stages, marks, max_age_days)
    return content


def write_audit_report(conn, out_dir: Path | None = None,
                       stage: str | None = None,
                       note_date: date | None = None,
                       stage_status: str = "ok",
                       stage_counts: dict | None = None,
                       stage_errors: list | None = None,
                       max_age_days: int = 14) -> Path:
    """Write the dated note ``reports/YYYY-MM-DD.md`` and its copies.

    Writing is incremental, idempotent, and atomic; the honest status of
    the stage that just finished is recorded first. First display is
    recorded in ``note_shown_on`` and never overwritten, which is what makes
    an unmarked job disappear from the next day's note.

    Args:
        conn: Open SQLite connection to the jobs database.
        out_dir: Reports directory; defaults to ``ROOT/reports``.
        stage: Stage that just finished, or ``None`` to only regenerate.
        note_date: Date of the note; defaults to today in America/Bahia.
        stage_status: ``ok``, ``parcial``, or ``falhou`` for ``stage``.
        stage_counts: Counters to merge into the stage record.
        stage_errors: Error messages to record for the stage.
        max_age_days: Age above which a job leaves the main queue.

    Returns:
        Path of the dated note that was written.
    """
    out_dir = out_dir or (ROOT / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    note_date = note_date or today_local()
    stages = record_stage(out_dir, stage, note_date, stage_status,
                          stage_counts, stage_errors) if stage else load_stages(out_dir)
    note_path = out_dir / f"{note_date.isoformat()}.md"
    marks = sync_marks_to_db(conn, out_dir, note_date)
    content, included = _render_audit_report(
        conn, note_date, stages, marks, max_age_days)
    if included:
        # First display is recorded; regenerating on the same day or
        # on later days does not overwrite it. This is what makes a job not
        # marked Applied disappear from the next day's note.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "note_shown_on" not in cols:  # database opened without connect()
            conn.execute("ALTER TABLE jobs ADD COLUMN note_shown_on TEXT")
        placeholders = ",".join("?" * len(included))
        conn.execute(
            f"UPDATE jobs SET note_shown_on=? WHERE id IN ({placeholders}) "
            "AND (note_shown_on IS NULL OR note_shown_on='')",
            [note_date.isoformat(), *included])
        conn.commit()
    atomic_write_text(note_path, content)
    atomic_write_text(out_dir / "auditoria-vagas.md", content)
    atomic_write_text(out_dir / "fila.md", content)
    print(f"Nota do dia: {note_path}")
    return note_path
