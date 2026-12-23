"""Importers for career-ops output and exported email alerts.

Both feed the same audit queue as every other stage. This module never
accesses a mailbox: it only reads files the user exported or Hermes
saved.
"""

from __future__ import annotations

import csv
import email
import json
import mailbox
import re
from email import policy
from pathlib import Path

from .core import Job, norm, strip_html
from .discovery import (
    MAX_IMPORT_ROWS,
    parse_posted_at,
    read_import_text,
    validate_imported_job,
)

JOB_WORDS = (
    "java",
    "backend",
    "back-end",
    "desenvolvedor",
    "developer",
    "software",
    "spring",
)


def _looks_like_job(text: str) -> bool:
    """Check whether text mentions a job-related keyword.

    Args:
        text: Candidate title or label text.

    Returns:
        True when a Java/backend/developer keyword is present.
    """
    return any(w in norm(text) for w in JOB_WORDS)


def _job_from_record(record: dict, source: str) -> Job | None:
    """Build a job from a structured import record.

    Accepts title/role/position, company/empresa, and url/link/apply_url
    field aliases; location and description are truncated to safe sizes.

    Args:
        record: Mapping from a JSON/JSONL/CSV import.
        source: Source key stamped on the job.

    Returns:
        The job, or ``None`` when title or URL is missing.
    """
    title = str(
        record.get("title") or record.get("role") or record.get("position") or ""
    ).strip()
    company = str(record.get("company") or record.get("empresa") or "").strip()
    url = str(
        record.get("url") or record.get("link") or record.get("apply_url") or ""
    ).strip()
    if not title or not url:
        return None
    return Job(
        source,
        company or "Empresa não informada",
        title,
        url,
        str(record.get("location") or "")[:200],
        str(record.get("description") or "")[:30000],
        parse_posted_at(record.get("posted_at") or record.get("date")),
    )


def load_career_ops(path: Path, stats: dict | None = None) -> list[Job]:
    """Import career-ops output (file or folder) into the same queue.

    Accepts structured JSON/JSONL/CSV and Markdown with links, including
    the real career-ops pipeline format (``- [ ] {url} | {company} |
    {title}``). career-ops discovers and scores; this pipeline decides
    queue, blockers, and submission (which stays manual).

    Args:
        path: A single export file, or a folder scanned recursively.
        stats: Optional dict filled with ``found``, ``skipped``, and
            ``errors``.

    Returns:
        The valid imported jobs.
    """
    files = (
        [path]
        if path.is_file()
        else sorted(
            p
            for p in path.rglob("*")
            if p.suffix.lower() in {".json", ".jsonl", ".csv", ".md", ".txt"}
        )[:200]
    )
    jobs: list[Job] = []
    skipped = 0
    errors: list[str] = []
    for file in files:
        try:
            text = read_import_text(file)
        except (OSError, ValueError) as exc:
            skipped += 1
            errors.append(f"{file.name}: {exc}")
            continue
        if file.suffix.lower() == ".json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                skipped += 1
                errors.append(f"{file.name}: JSON inválido")
                continue
            records = (data if isinstance(data, list) else data.get("jobs", []))[
                :MAX_IMPORT_ROWS
            ]
            for record in records:
                if isinstance(record, dict) and (
                    job := _job_from_record(record, "career-ops")
                ):
                    jobs.append(job)
        elif file.suffix.lower() == ".jsonl":
            for line in text.splitlines()[:MAX_IMPORT_ROWS]:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1
                    continue
                if isinstance(record, dict) and (
                    job := _job_from_record(record, "career-ops")
                ):
                    jobs.append(job)
        elif file.suffix.lower() == ".csv":
            sample = text[:4096]
            delimiter = ";" if sample.count(";") > sample.count(",") else ","
            for record in list(csv.DictReader(text.splitlines(), delimiter=delimiter))[
                :MAX_IMPORT_ROWS
            ]:
                if job := _job_from_record(
                    {(k or "").lower(): v for k, v in record.items()}, "career-ops"
                ):
                    jobs.append(job)
        else:  # markdown/text
            # Real career-ops format (data/pipeline.md):
            #   - [ ] {url} | {company} | {title}
            for url, company, title in re.findall(
                r"- \[[ xX]\]\s*(https?://[^\s|]+)\s*\|\s*([^|]+?)\s*\|\s*(.+)", text
            ):
                jobs.append(
                    Job("career-ops", company.strip(), title.strip(), url.strip())
                )
            for title, url in re.findall(
                r"\[([^\]]{8,140})\]\((https?://[^)]+)\)", text
            ):
                if _looks_like_job(title):
                    company = (
                        title.split(" - ")[-1].strip()
                        if " - " in title
                        else "Empresa não informada"
                    )
                    jobs.append(Job("career-ops", company, title.strip(), url.strip()))
    valid = []
    for job in jobs:
        problem = validate_imported_job(job)
        if problem:
            skipped += 1
            errors.append(problem)
        else:
            valid.append(job)
    if stats is not None:
        stats.update(found=len(valid), skipped=skipped, errors=errors)
    return valid


def _iso_email_date(raw: str) -> str:
    """Convert an email ``Date`` header to ISO format.

    Args:
        raw: Raw header value.

    Returns:
        The ISO datetime, or the raw value when it cannot be parsed.
    """
    try:
        from email.utils import parsedate_to_datetime

        return parsedate_to_datetime(raw).isoformat()
    except Exception:
        return raw or ""


def _jobs_from_email_text(subject: str, body: str, date: str) -> list[Job]:
    # The alert date is not the posting date (an old digest would look fresh):
    # posted_at stays empty and evaluation routes it to review for its date.
    """Extract job links from an email subject/body pair.

    The alert date is not the posting date (an old digest would look
    fresh), so ``posted_at`` stays empty and evaluation routes the job to
    review for its unknown date. HTML anchor labels are preferred as
    titles, with surrounding text as the likely title.

    Args:
        subject: Email subject, used as fallback title/description.
        body: Email body in HTML or plain text.
        date: Email date header; deliberately not used as posting date.

    Returns:
        Jobs extracted from job-looking links.
    """
    date = ""
    jobs = []
    # Links in HTML or plain text, with surrounding text as the likely title.
    for match in re.finditer(
        r'href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', body, re.I | re.S
    ):
        url, label = match.group(1), strip_html(match.group(2))
        if _looks_like_job(label) and len(label) >= 8:
            jobs.append(
                Job(
                    "email-alert",
                    "Empresa não informada",
                    label[:160],
                    url,
                    "",
                    subject,
                    date,
                )
            )
    if not jobs:
        for url in re.findall(r"https?://[^\s\"'<>]+", body):
            if any(
                w in url.lower()
                for w in ("job", "vaga", "career", "greenhouse", "lever", "ashby")
            ):
                jobs.append(
                    Job(
                        "email-alert",
                        "Empresa não informada",
                        subject[:160] or "Vaga de alerta de email",
                        url.rstrip(").,"),
                        "",
                        body[:2000],
                        date,
                    )
                )
    return jobs


def load_email_alerts(path: Path, stats: dict | None = None) -> list[Job]:
    """Import job alerts from exported .eml, .mbox, .html, or .txt files.

    No mailbox is accessed: only files the user exported or Hermes saved
    are read. Unsubscribe and tracking links are ignored, and a malformed
    message does not bring the import down (M10).

    Args:
        path: Exported alert file (at most 20 MB).
        stats: Optional dict filled with ``found``, ``skipped``, and
            ``errors``.

    Returns:
        The valid imported jobs.

    Raises:
        ValueError: If the file is larger than 20 MB.
    """
    jobs: list[Job] = []
    errors: list[str] = []
    if path.stat().st_size > 20_000_000:
        raise ValueError("arquivo de alertas maior que 20 MB")
    if path.suffix.lower() == ".mbox":
        for message in list(mailbox.mbox(str(path)))[:500]:
            try:
                subject = str(message.get("Subject", ""))
                date = str(message.get("Date", ""))
                body = ""
                if message.is_multipart():
                    for part in message.walk():
                        if part.get_content_type() in ("text/html", "text/plain"):
                            payload = part.get_payload(decode=True) or b""
                            body += payload.decode("utf-8", errors="replace")
                else:
                    payload = message.get_payload(decode=True) or b""
                    body = payload.decode("utf-8", errors="replace")
                jobs.extend(_jobs_from_email_text(subject, body[:200_000], date))
            except (
                Exception
            ) as exc:  # a malformed message does not bring the import down (M10)
                errors.append(f"mensagem pulada: {str(exc)[:120]}")
    elif path.suffix.lower() == ".eml":
        message = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        subject = str(message.get("Subject", ""))
        date = str(message.get("Date", ""))
        body = ""
        for part in message.walk():
            if part.get_content_type() in ("text/html", "text/plain"):
                body += part.get_content()
        jobs.extend(_jobs_from_email_text(subject, body, date))
    else:
        text = read_import_text(path)
        jobs.extend(_jobs_from_email_text(path.stem, text[:500_000], ""))
    cleaned = []
    skipped = 0
    for job in jobs:
        if any(
            w in job.url.lower()
            for w in ("unsubscribe", "descadastrar", "optout", "preferences")
        ):
            skipped += 1
            continue
        if validate_imported_job(job):
            skipped += 1
            continue
        cleaned.append(job)
    if stats is not None:
        stats.update(found=len(cleaned), skipped=skipped, errors=errors)
    return cleaned
