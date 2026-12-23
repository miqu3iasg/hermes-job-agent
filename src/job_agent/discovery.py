"""Discovery outside the mapped companies.

Collects GitHub Issues from configured job repositories and imports
postings extracted by Hermes in the browser (JSON/JSONL/CSV), with size
caps and validation against forged external content. Imported sources
cannot impersonate an ATS or career-ops.
"""
from __future__ import annotations

import csv
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import Job, fetch_json, norm, skill_pattern, strip_html

JAVA_TERMS = ["java", "spring", "kotlin", "backend", "back-end", "back end"]
RESERVED_SOURCES = {"greenhouse", "lever", "ashby", "workable",
                    "smartrecruiters", "career-ops", "demo"}
MAX_TITLE, MAX_COMPANY, MAX_URL, MAX_DESC = 300, 200, 2000, 30000
MAX_IMPORT_BYTES = 10_000_000
MAX_IMPORT_ROWS = 5000


def read_import_text(path: Path) -> str:
    """Read an import file with a size cap and tolerant encoding.

    Decodes as utf-8-sig, falling back to latin-1 for Brazilian Excel
    exports (M10/M15).

    Args:
        path: Import file to read.

    Returns:
        The file text.

    Raises:
        ValueError: If the file exceeds ``MAX_IMPORT_BYTES``.
    """
    raw = path.read_bytes()
    if len(raw) > MAX_IMPORT_BYTES:
        raise ValueError(f"arquivo de importação maior que {MAX_IMPORT_BYTES} bytes: {path.name}")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_posted_at(value, now: datetime | None = None) -> str:
    """Normalize a discovery date to ISO format (M15).

    Accepts ISO dates/datetimes, dd/mm/yyyy, dd-mm-yyyy, and relative
    Portuguese/English expressions (``há N dias``, ``ontem``, ``hoje``,
    ``N days ago``, ``yesterday``, ``today``).

    Args:
        value: Raw date value from an external source.
        now: Reference instant for relative dates; defaults to now (UTC).

    Returns:
        The ISO date/datetime, or an empty string when invalid (unknown
        age, routed to review) instead of free text the scorer cannot
        understand.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    now = now or datetime.now(timezone.utc)
    low = norm(text)
    if low in ("hoje", "today"):
        return now.date().isoformat()
    if low in ("ontem", "yesterday"):
        return (now - timedelta(days=1)).date().isoformat()
    m = re.search(r"ha\s+(\d{1,3})\s+dias?", low) or re.search(r"(\d{1,3})\s+days? ago", low)
    if m:
        return (now - timedelta(days=int(m.group(1)))).date().isoformat()
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if m:
        day, month, year = (int(x) for x in m.groups())
        try:
            return datetime(year, month, day, tzinfo=timezone.utc).date().isoformat()
        except ValueError:
            return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.isoformat()
    except ValueError:
        return ""


def _recent(iso_date: str, lookback_days: int) -> bool:
    """Check whether an ISO date is within the lookback window.

    Args:
        iso_date: ISO date/datetime text.
        lookback_days: Window size in days, counted back from now.

    Returns:
        True when the date parses and is recent enough; an invalid date is
        not recent by default.
    """
    try:
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except Exception:
        return False  # an invalid date is not "recent" by default
    return dt >= datetime.now(timezone.utc) - timedelta(days=lookback_days)


def collect_github_issues(sources: dict, stats: dict | None = None) -> list[Job]:
    """Collect job issues from the configured repositories.

    Each repository is isolated: a rate limit or failure in one becomes a
    recorded error and does not bring the round down (H4). Pull requests,
    stale issues, and issues without Java/backend terms are skipped.

    Args:
        sources: Parsed ``config/sources.json`` content.
        stats: Optional dict filled with ``errors`` and ``found`` counts.

    Returns:
        The collected jobs.
    """
    jobs: list[Job] = []
    errors: list[str] = []
    lookback = int(sources.get("lookback_days", 14))
    headers = {}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for source in sources.get("sources", []):
        if not source.get("enabled", True) or source.get("type") != "github_issues":
            continue
        repo = source["repo"]
        try:
            data = []
            for page in (1, 2, 3):
                github_base = os.environ.get(
                    "JOB_AGENT_GITHUB_API_BASE", "https://api.github.com").rstrip("/")
                batch = fetch_json(
                    f"{github_base}/repos/{repo}/issues"
                    f"?state=open&per_page=100&page={page}&sort=created&direction=desc",
                    headers=headers or None)
                if not isinstance(batch, list) or not batch:
                    break
                data.extend(batch)
                if len(batch) < 100:
                    break
        except Exception as exc:
            errors.append(f"github:{repo}: {str(exc)[:200]}")
            continue
        for issue in data:
            if not isinstance(issue, dict) or "pull_request" in issue:
                continue
            title = issue.get("title", "")
            body = strip_html(issue.get("body") or "")
            text = norm(f"{title} {body}")
            if not _recent(issue.get("created_at", ""), lookback):
                continue
            if not any(skill_pattern(t).search(text) for t in JAVA_TERMS):
                continue
            labels = [norm(l.get("name", "")) for l in issue.get("labels") or []
                      if isinstance(l, dict)]
            company = "empresa não informada"
            match = re.search(r"@\s*([A-Za-z0-9 ._-]+)$", title)
            if match:
                company = match.group(1).strip()
            location = ""
            label_text = " ".join(labels)
            if "remoto" in label_text or "remote" in label_text:
                location = "Remoto (label da issue)"
            elif "hibrido" in label_text or "hybrid" in label_text:
                location = "Híbrido (label da issue)"
            elif "presencial" in label_text:
                location = "Presencial (label da issue)"
            desc = body
            if labels:
                desc = (desc + f" Labels: {', '.join(labels)}").strip()
            jobs.append(Job(
                source=f"github:{repo}",
                company=company,
                title=title,
                url=issue.get("html_url", ""),
                location=location,
                description=desc,
                posted_at=issue.get("created_at", ""),
            ))
    if stats is not None:
        stats.update(errors=errors, found=len(jobs))
    return jobs


def validate_imported_job(job: Job) -> str | None:
    """Validate an imported job against forged external content (H5/H7).

    Args:
        job: Imported job; an over-long description is truncated in place.

    Returns:
        A rejection reason (user-facing, in Portuguese), or ``None`` when
        the job is acceptable. URLs must be http/https with a host.
    """
    if not job.title.strip() or len(job.title) > MAX_TITLE:
        return "título vazio ou longo demais"
    if len(job.company) > MAX_COMPANY or len(job.url) > MAX_URL:
        return "empresa/URL longa demais"
    if not re.match(r"https?://[^\s/]+", job.url or ""):
        return f"URL inválida: {job.url[:80]}"
    if len(job.description) > MAX_DESC:
        job.description = job.description[:MAX_DESC]
    return None


def load_discovered_file(path: Path, stats: dict | None = None) -> list[Job]:
    """Load postings extracted by Hermes in the browser.

    Accepted fields: source, company, title, url, location, description,
    posted_at. Invalid rows are counted in ``stats`` (skipped/errors),
    never silent. A declared source cannot impersonate an ATS or
    career-ops: it becomes ``browser:<source>``.

    Args:
        path: JSON, JSONL, or CSV import file.
        stats: Optional dict filled with ``found``, ``skipped``, and
            ``errors``.

    Returns:
        The valid imported jobs.

    Raises:
        ValueError: If the file format is not .json, .jsonl, or .csv, or
            the file exceeds the import size cap.
    """
    suffix = path.suffix.lower()
    rows: list[dict] = []
    skipped = 0
    errors: list[str] = []
    text = read_import_text(path)
    if suffix == ".jsonl":
        for line in text.splitlines()[:MAX_IMPORT_ROWS]:
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                skipped += 1
                errors.append("linha JSONL inválida pulada")
    elif suffix == ".json":
        data = json.loads(text)
        rows = (data if isinstance(data, list) else data.get("jobs", []))[:MAX_IMPORT_ROWS]
    elif suffix == ".csv":
        sample = text[:4096]
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        rows = list(csv.DictReader(text.splitlines(), delimiter=delimiter))[:MAX_IMPORT_ROWS]
    else:
        raise ValueError("Formato não suportado. Use .json, .jsonl ou .csv")
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("title") or not row.get("url"):
            skipped += 1
            continue
        source = re.sub(r"[^a-z0-9:_-]", "", str(row.get("source") or "browser").lower())[:40] or "browser"
        if source in RESERVED_SOURCES or source.startswith("github:"):
            source = f"browser:{source}"
        job = Job(
            source=source,
            company=str(row.get("company") or "empresa não informada")[:MAX_COMPANY],
            title=str(row["title"])[:MAX_TITLE],
            url=str(row["url"]).strip(),
            location=str(row.get("location") or "")[:200],
            description=strip_html(str(row.get("description") or "")),
            posted_at=parse_posted_at(row.get("posted_at") or row.get("date")),
        )
        problem = validate_imported_job(job)
        if problem:
            skipped += 1
            errors.append(problem)
            continue
        jobs.append(job)
    if stats is not None:
        stats.update(found=len(jobs), skipped=skipped, errors=errors)
    return jobs
