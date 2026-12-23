"""Core collection, storage, and deterministic evaluation.

Holds the job/evaluation model, SQLite storage with cross-source
dedupe, public ATS board collection with a short-lived HTTP cache, and
the rule-based scorer. The agent is audit-only: nothing here submits an
application.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import random
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

ROOT = Path(os.environ.get("JOB_AGENT_ROOT") or Path(__file__).resolve().parents[2]).resolve()
DB_PATH = ROOT / "data" / "jobs.sqlite3"
CACHE_DIR = ROOT / "data" / "cache"
# Compatibility: list mutated in place (never rebound) so whoever imports
# the reference sees the last collection's errors. The main path is the
# (jobs, errors) return value of collect_ats.
LAST_COLLECT_ERRORS: list[dict] = []
ATS_SOURCES = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"}
UNKNOWN_COMPANIES = {"", "empresa nao informada", "nao informada", "unknown", "confidencial"}
LOCAL_TZ = ZoneInfo("America/Bahia")
STALE_CACHE_WARNINGS: list[str] = []


def load_env_file(path: Path | None = None) -> int:
    """Load a local ``.env`` file without overriding the real environment.

    Reads ``KEY=VALUE`` lines (M2); variables already present in
    ``os.environ`` keep their existing values.

    Args:
        path: Env file to read; defaults to ``ROOT/.env``.

    Returns:
        How many variables were newly defined.
    """
    path = path or (ROOT / ".env")
    if not path.exists():
        return 0
    defined = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            defined += 1
    return defined


def norm(text: str) -> str:
    """Normalize text for matching: lowercase, strip accents, collapse space.

    Args:
        text: Raw text; ``None`` is treated as empty.

    Returns:
        The normalized text.
    """
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text.lower()).strip()


def strip_html(text: str) -> str:
    # Unescape before removing tags: entity-encoded content (&lt;p&gt;)
    # must not survive as literal tags in the evaluated text.
    """Strip HTML tags and collapse whitespace.

    Unescaping happens before tag removal so entity-encoded content
    (``&lt;p&gt;``) cannot survive as literal tags in the evaluated text.

    Args:
        text: HTML or plain text; ``None`` is treated as empty.

    Returns:
        The plain text with single spaces.
    """
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically via a temp file plus ``os.replace``.

    A concurrent reader never sees a truncated file, and an interruption
    mid-write does not corrupt the previous version.

    Args:
        path: Destination file; parent directories are created.
        content: Full text to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


COMPANY_SUFFIXES = {"ltda", "sa", "s.a", "inc", "ltd", "llc", "eireli", "me", "epp",
                    "tecnologia", "technologies", "tech", "group", "grupo", "brasil", "brazil"}
COMPANY_ALIASES = {"c6": "c6bank", "btg": "btgpactual"}


def normalize_company(company: str) -> str:
    """Normalize a company name into its dedupe key form.

    Corporate suffixes are dropped and words are joined without spaces, so
    a board slug (``c6bank``, ``btgpactual``) and the readable name
    (``C6 Bank``, ``BTG Pactual``) produce the same dedupe hash.

    Args:
        company: Raw company name or board slug.

    Returns:
        The compact normalized company key.
    """
    words = [w for w in re.findall(r"[a-z0-9]+", norm(company)) if w not in COMPANY_SUFFIXES]
    if words[-2:] == ["s", "a"]:
        words = words[:-2]
    # No spaces: board slug ("c6bank", "btgpactual") and readable name
    # ("C6 Bank", "BTG Pactual") must produce the same dedupe hash.
    joined = "".join(words)
    return COMPANY_ALIASES.get(joined, joined)


_TITLE_SYNONYMS = [
    (r"\bpessoa desenvolvedora\b", "desenvolvedor"),
    (r"\bdesenvolvedora\b", "desenvolvedor"),
    (r"\bdeveloper\b", "desenvolvedor"),
    (r"\bengenheira\b", "engenheiro"),
    (r"\bback[ -]end\b", "backend"),
    (r"\bfront[ -]end\b", "frontend"),
]
_MODE_WORDS = {"remoto", "remote", "hibrido", "hybrid", "presencial", "onsite",
               "on-site", "brasil", "brazil", "a", "o"}


def normalize_title(title: str) -> str:
    """Normalize a job title for cross-source dedupe.

    Gendered/synonym title words are canonicalized, and parentheticals
    holding only work-mode, gender, or generic location noise are dropped,
    while seniority/stack parentheticals such as ``(Júnior)`` or ``(C#)``
    are kept because they distinguish postings.

    Args:
        title: Raw job title.

    Returns:
        The normalized title words joined by single spaces.
    """
    text = norm(title)
    for pattern, repl in _TITLE_SYNONYMS:
        text = re.sub(pattern, repl, text)

    def _paren(match: re.Match) -> str:
        """Replace a parenthetical group during title normalization.

        Args:
            match: Regex match whose group 1 or 2 holds the inner text.

        Returns:
            A single space for mode/gender/location-only noise, otherwise the
            inner text padded with spaces so its words survive.
        """
        inner = (match.group(1) or match.group(2) or "").strip()
        words = set(re.findall(r"[a-z0-9+#-]+", inner))
        # A parenthetical with only mode/gender/generic location is source noise;
        # a parenthetical with seniority/stack ("(Júnior)", "(C#)") distinguishes the job.
        if words and words <= _MODE_WORDS:
            return " "
        return f" {inner} "

    text = re.sub(r"\(([^)]*)\)|\[([^\]]*)\]", _paren, text)
    words = re.findall(r"[a-z0-9+#]+", text)
    return " ".join(words)


def canonical_url(url: str) -> str:
    """Canonicalize a URL for identity comparison.

    Tracking query parameters (``utm_*``, ``ref``, ``source``, ``gh_src``)
    and the fragment are dropped; scheme and host are lowercased and the
    remaining query is sorted.

    Args:
        url: Raw URL text.

    Returns:
        The canonical URL, or the normalized text when it has no host.
    """
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return norm(url)
    if not parts.netloc:
        return norm(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query)
             if not k.lower().startswith(("utm_", "ref", "source", "gh_src"))]
    return urllib.parse.urlunsplit((
        parts.scheme.lower(), parts.netloc.lower(),
        parts.path.rstrip("/") or "/", urllib.parse.urlencode(sorted(query)), ""))


def detect_work_mode(*texts: str) -> str:
    """Detect the work mode mentioned in the given texts.

    Hybrid wins over on-site, which wins over remote, when several modes
    are mentioned.

    Args:
        *texts: Title, location, description fragments to scan.

    Returns:
        ``hibrido``, ``presencial``, ``remoto``, or an empty string when no
        mode is mentioned. These values are stored data, kept in Portuguese
        by design.
    """
    text = norm(" ".join(t for t in texts if t))
    if re.search(r"\b(hibrido|hybrid)\b", text):
        return "hibrido"
    if re.search(r"\b(presencial|on-?site|onsite)\b", text):
        return "presencial"
    if re.search(r"\b(remoto|remote|home office|work from home)\b", text):
        return "remoto"
    return ""


@dataclass
class Job:
    """A discovered job posting, normalized across sources.

    Attributes:
        source: Origin key (ATS name, ``github:...``, ``career-ops``, a
            browser source, ``demo``, ...).
        company: Company display name or board slug.
        title: Job title as published.
        url: Posting URL.
        location: Location text as published.
        description: Plain-text description; may be empty when the source
            provides none.
        posted_at: Publication date/datetime text as published.
        work_mode: ``remoto``, ``hibrido``, or ``presencial``; detected from
            title/location when not given.
        contract_type: Contract label as published (e.g. CLT/PJ/full-time).
    """
    source: str
    company: str
    title: str
    url: str
    location: str = ""
    description: str = ""
    posted_at: str = ""
    work_mode: str = ""
    contract_type: str = ""

    def __post_init__(self):
        """Detect the work mode from title/location when not provided."""
        if not self.work_mode:
            self.work_mode = detect_work_mode(self.title, self.location)

    @property
    def dedupe_hash(self) -> str:
        # Cross-source dedupe: the same job on a board and in a post has different URLs,
        # but the same company+title. A distinctive mode (hybrid/on-site)
        # enters the key; remote is the default and merges with undeclared sources.
        # An unknown company does not dedupe by title: it uses the canonical URL.
        """Stable cross-source identity hash for this posting.

        The same job on a board and in a post has different URLs but the same
        company and title. A distinctive mode (hybrid/on-site) enters the key;
        remote is the default and merges with sources that declare no mode. An
        unknown company does not dedupe by title: the canonical URL is used.

        Returns:
            The SHA-256 hex digest of the identity key.
        """
        company_key = normalize_company(self.company)
        if company_key in UNKNOWN_COMPANIES or norm(self.company) in UNKNOWN_COMPANIES:
            raw = f"url|{canonical_url(self.url)}"
        else:
            mode = self.work_mode if self.work_mode in {"hibrido", "presencial"} else ""
            raw = f"{company_key}|{normalize_title(self.title)}|{mode}"
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class Evaluation:
    """Deterministic evaluation outcome for one job.

    Attributes:
        score: Final score from 0 to 100.
        decision: ``priority``, ``review``, ``manual_old``, or ``discard``.
        blockers: Hard blockers found (user-facing text, in Portuguese).
        strengths: Matched skills and positive signals.
        gaps: Gaps and caveats (user-facing text, in Portuguese).
        rationale: One-line score explanation shown to the user.
    """
    score: int
    decision: str
    blockers: list[str] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    rationale: str = ""


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Open the SQLite database, creating and migrating the schema.

    Creates the ``jobs`` and ``runs`` tables when missing, adds newer
    columns to older databases, and drops the dead pre-audit ``evidence``
    column (L2).

    Args:
        db_path: Database file; defaults to ``data/jobs.sqlite3`` under the
            project root.

    Returns:
        An open connection with row access by column name.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dedupe_hash TEXT UNIQUE NOT NULL,
            source TEXT NOT NULL,
            company TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            location TEXT,
            description TEXT,
            posted_at TEXT,
            status TEXT NOT NULL DEFAULT 'discovered',
            score INTEGER,
            decision TEXT,
            blockers TEXT,
            strengths TEXT,
            gaps TEXT,
            rationale TEXT,
            evidence TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            summary TEXT
        );
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    for col in ("last_seen_at", "work_mode", "contract_type", "user_mark",
                "user_mark_at", "nim_opinion", "nim_opinion_hash",
                "note_shown_on"):
        if col not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    if "evidence" in cols:  # dead column from the pre-audit era (L2)
        try:
            conn.execute("ALTER TABLE jobs DROP COLUMN evidence")
        except Exception:
            pass
    run_cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    for col in ("command", "status", "exit_code"):
        if col not in run_cols:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {col} TEXT")
    conn.commit()
    return conn


def record_run(conn: sqlite3.Connection, command: str, status: str,
               summary: str = "", exit_code: int | None = None,
               started_at: str | None = None) -> int:
    """Record a round in the run history (M6/L6).

    Every mutating command records its start and finish.

    Args:
        conn: Open SQLite connection.
        command: Command name that ran.
        status: ``running`` while in flight, otherwise the final status.
        summary: Short human-readable summary, truncated to 500 chars.
        exit_code: Process exit code, when already known.
        started_at: ISO start timestamp; defaults to now.

    Returns:
        The new run row id.
    """
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        "INSERT INTO runs (started_at, finished_at, summary, command, status, exit_code)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (started_at or now, now if status != "running" else None,
         summary[:500], command, status,
         str(exit_code) if exit_code is not None else None))
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, status: str,
               exit_code: int, summary: str = "") -> None:
    """Mark a recorded run as finished.

    Args:
        conn: Open SQLite connection.
        run_id: Row id returned by :func:`record_run`.
        status: Final status (``ok``, ``parcial``, or ``falhou``).
        exit_code: Process exit code for the round.
        summary: Short human-readable summary, truncated to 500 chars.
    """
    conn.execute(
        "UPDATE runs SET finished_at=?, status=?, exit_code=?, summary=? WHERE id=?",
        (datetime.now(timezone.utc).isoformat(), status, str(exit_code),
         summary[:500], run_id))
    conn.commit()


def append_log(message: str) -> None:
    """Append a line to the local append-only log (M6).

    Writes to ``data/audit.log`` with an America/Bahia timestamp. Logging
    never brings the round down: failures are swallowed.

    Args:
        message: Log message to append.
    """
    try:
        log_path = ROOT / "data" / "audit.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(LOCAL_TZ).isoformat(timespec="seconds")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass  # logging never brings the round down


def parse_instant(value: str) -> datetime | None:
    """Parse a stored date/datetime into an aware UTC-comparable instant.

    Accepts epoch seconds/milliseconds and ISO text; naive datetimes are
    treated as UTC.

    Args:
        value: Stored date/datetime text or epoch digits.

    Returns:
        The aware datetime, or ``None`` when empty or unparseable.
    """
    if not value:
        return None
    value = str(value).strip()
    try:
        if value.isdigit():
            ts = int(value)
            if ts > 10_000_000_000:
                ts //= 1000
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def upsert_job(conn: sqlite3.Connection, job: Job) -> bool:
    """Insert a job, or merge it into the existing row for the same posting.

    Same board with distinct URLs means distinct postings, even with
    synonym titles: title normalization is for cross-source dedupe and must
    not merge different postings from the same ATS. The same canonical URL
    is the same job even when the title varied between sources. On merge,
    the richer description, the readable company name over the board slug,
    and the official ATS URL over a discovery URL win.

    Args:
        conn: Open SQLite connection.
        job: Job to insert or merge.

    Returns:
        True when a new row was inserted, False when merged into an
        existing row.
    """
    now = datetime.now(timezone.utc).isoformat()
    dedupe_hash = job.dedupe_hash
    existing = conn.execute("SELECT * FROM jobs WHERE dedupe_hash=?",
                            (dedupe_hash,)).fetchone()
    if (existing is not None and job.source in ATS_SOURCES
            and existing["source"] == job.source
            and canonical_url(existing["url"]) != canonical_url(job.url)):
        # Same board, distinct URLs = distinct jobs, even with a synonym
        # title ("Pessoa Desenvolvedora Back-end" vs "Desenvolvedor
        # Backend"): title normalization is for dedupe ACROSS sources; it
        # must not merge different postings from the same ATS.
        dedupe_hash = hashlib.sha256(
            f"{dedupe_hash}|{canonical_url(job.url)}".encode()).hexdigest()
        existing = conn.execute("SELECT * FROM jobs WHERE dedupe_hash=?",
                                (dedupe_hash,)).fetchone()
    if existing is None and job.url:
        # Same canonical URL = same job, even if the title varied across sources.
        for row in conn.execute("SELECT * FROM jobs WHERE url LIKE ?",
                                (f"%{urllib.parse.urlsplit(job.url).netloc}%",)).fetchall():
            if canonical_url(row["url"]) == canonical_url(job.url):
                existing = row
                break
    if existing is None:
        conn.execute(
            """
            INSERT INTO jobs
            (dedupe_hash, source, company, title, url, location, description, posted_at,
             work_mode, contract_type, created_at, updated_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (dedupe_hash, job.source, job.company, job.title, job.url, job.location,
             job.description[:30000], job.posted_at, job.work_mode, job.contract_type,
             now, now, now),
        )
        conn.commit()
        return True

    updates: dict[str, object] = {"last_seen_at": now, "updated_at": now}
    new_dt, old_dt = parse_instant(job.posted_at), parse_instant(existing["posted_at"] or "")
    if new_dt and (old_dt is None or new_dt > old_dt):
        updates["posted_at"] = job.posted_at
        updates["status"] = "discovered"
    if job.description and len(job.description) > len(existing["description"] or ""):
        updates["description"] = job.description[:30000]
        updates["status"] = "discovered"
    if job.company and job.company != existing["company"] and (
            " " in job.company or normalize_company(job.company) == normalize_company(existing["company"])):
        updates["company"] = job.company  # readable name beats board slug
    if job.location and not existing["location"]:
        updates["location"] = job.location
    if job.work_mode and not (existing["work_mode"] if "work_mode" in existing.keys() else ""):
        updates["work_mode"] = job.work_mode
    if job.contract_type and not (existing["contract_type"] if "contract_type" in existing.keys() else ""):
        updates["contract_type"] = job.contract_type
    # The official ATS URL beats the discovery URL (direct apply link).
    if job.source in ATS_SOURCES and existing["source"] not in ATS_SOURCES:
        updates.update(source=job.source, url=job.url)
        if job.description:
            updates["description"] = job.description[:30000]
    assignments = ", ".join(f"{k}=?" for k in updates)
    conn.execute(f"UPDATE jobs SET {assignments} WHERE id=?",
                 (*updates.values(), existing["id"]))
    conn.commit()
    return False


def save_evaluation(conn: sqlite3.Connection, job_id: int, ev: Evaluation,
                    commit: bool = True) -> None:
    """Persist an evaluation onto a job row.

    Args:
        conn: Open SQLite connection.
        job_id: Row id of the job.
        ev: Evaluation to store; its decision also sets the job status.
        commit: Whether to commit immediately (batch callers pass False).
    """
    status = {"priority": "audit_priority", "review": "audit_review",
              "manual_old": "audit_manual_old", "discard": "filtered_out"}[ev.decision]
    conn.execute(
        """
        UPDATE jobs SET status=?, score=?, decision=?, blockers=?, strengths=?, gaps=?, rationale=?, updated_at=?
        WHERE id=?
        """,
        (status, ev.score, ev.decision, json.dumps(ev.blockers, ensure_ascii=False),
         json.dumps(ev.strengths, ensure_ascii=False), json.dumps(ev.gaps, ensure_ascii=False),
         ev.rationale, datetime.now(timezone.utc).isoformat(), job_id),
    )
    if commit:
        conn.commit()


_HOST_SEMAPHORES: dict[str, threading.Semaphore] = {}
_HOST_LOCK = threading.Lock()


def _host_semaphore(host: str) -> threading.Semaphore:
    """Return the shared per-host concurrency semaphore.

    Args:
        host: URL host to pace requests for.

    Returns:
        A semaphore allowing at most 2 concurrent requests to the host.
    """
    with _HOST_LOCK:
        return _HOST_SEMAPHORES.setdefault(host, threading.Semaphore(2))


def _prune_cache(max_files: int = 200, max_age_days: int = 7) -> None:
    """Enforce the HTTP cache ceiling (M4/L4) by age and count.

    Args:
        max_files: Maximum number of cached responses kept.
        max_age_days: Age after which a cached response is deleted.
    """
    try:
        files = sorted(CACHE_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime)
    except Exception:
        return
    cutoff = time.time() - max_age_days * 86400
    for f in files:
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
    files = [f for f in files if f.exists()]
    for f in files[:-max_files] if len(files) > max_files else []:
        f.unlink(missing_ok=True)


def fetch_json(url: str, timeout: int = 25, retries: int = 2,
               cache_ttl_seconds: int = 1800, headers: dict | None = None,
               max_bytes: int = 20_000_000):
    """Fetch JSON with bounded retries and a short local cache.

    Retries honor ``Retry-After`` with jitter; permanent client errors
    (400/401/404/422, and 403 without ``Retry-After``) are not retried.
    Requests are paced per host (M4). On network failure with an expired
    cache entry, the stale cache is used and a warning is recorded so the
    note can mark the stage partial (stale-if-error).

    Args:
        url: URL to fetch.
        timeout: Per-request timeout in seconds.
        retries: Number of retries after the first attempt.
        cache_ttl_seconds: Cache freshness window; 0 disables the cache.
        headers: Extra request headers (e.g. an Authorization token).
        max_bytes: Response size ceiling.

    Returns:
        The parsed JSON content.

    Raises:
        Exception: The last fetch error, when no usable cache exists.
    """
    cache_file = CACHE_DIR / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    if cache_ttl_seconds and cache_file.exists():
        age = time.time() - cache_file.stat().st_mtime
        if age < cache_ttl_seconds:
            try:
                return json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                pass
    last_error = None
    host = urllib.parse.urlsplit(url).netloc
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "job-agent-audit/0.2", "Accept": "application/json",
                **(headers or {})})
            with _host_semaphore(host):  # per-host pacing (M4)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError(f"resposta maior que {max_bytes} bytes: {url}")
            data = json.loads(raw.decode("utf-8", errors="replace"))
            if cache_ttl_seconds:
                atomic_write_text(cache_file, json.dumps(data))
                _prune_cache()
            return data
        except urllib.error.HTTPError as exc:
            last_error = exc
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if exc.code in (400, 401, 404, 422):
                break
            if exc.code == 403 and not retry_after:
                break  # 403 without Retry-After: permanent (GitHub rate limiting sends the header)
            if attempt < retries:
                wait = min(float(retry_after), 30) if retry_after and retry_after.isdigit() \
                    else 1.5 * (attempt + 1) + random.uniform(0, 0.5)
                time.sleep(wait)
                continue
        except Exception as exc:  # network, timeout, invalid JSON
            last_error = exc
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1) + random.uniform(0, 0.5))
    # Stale-if-error (M4): network down but an expired cache exists -> use the
    # stale cache and record a warning so the note marks the stage partial.
    if cache_ttl_seconds and cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            age_min = int((time.time() - cache_file.stat().st_mtime) / 60)
            STALE_CACHE_WARNINGS.append(
                f"cache velho usado ({age_min} min) para {host}: {last_error}")
            return data
        except Exception:
            pass
    raise last_error


def _s(value) -> str:
    """Coerce an untrusted JSON value to text.

    Args:
        value: Value from an external payload.

    Returns:
        The value when it is a string, else an empty string.
    """
    return value if isinstance(value, str) else ""


def ats_base(ats: str, default: str) -> str:
    """Return the API base URL for an ATS.

    Overridable via ``JOB_AGENT_<ATS>_BASE`` only for local E2E tests or a
    mirror; the default is the official public API and the doctor command
    warns when an override is active.

    Args:
        ats: ATS key, e.g. ``greenhouse``.
        default: Official public API base URL.

    Returns:
        The effective base URL without a trailing slash.
    """
    return os.environ.get(f"JOB_AGENT_{ats.upper()}_BASE", default).rstrip("/")


def _collect_board(ats: str, slug: str) -> list[Job]:
    """Collect one ATS board with a defensive per-item parser.

    A malformed item is skipped; it does not bring the whole board down.
    The SmartRecruiters listing API carries no description, so it enters
    empty and evaluation routes it to explicit review instead of discarding
    it (C1).

    Args:
        ats: ATS key (greenhouse, lever, ashby, workable, smartrecruiters).
        slug: Board slug on that ATS.

    Returns:
        The board's jobs.

    Raises:
        ValueError: If the ATS is not supported.
    """
    jobs: list[Job] = []
    if ats == "greenhouse":
        data = fetch_json(f"{ats_base(ats, 'https://boards-api.greenhouse.io')}/v1/boards/{slug}/jobs?content=true")
        for item in data.get("jobs", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            loc = item.get("location") if isinstance(item.get("location"), dict) else {}
            jobs.append(Job("greenhouse", slug, _s(item.get("title")), _s(item.get("absolute_url")),
                            _s(loc.get("name")), strip_html(_s(item.get("content"))),
                            _s(item.get("first_published")) or _s(item.get("updated_at"))))
    elif ats == "lever":
        data = fetch_json(f"{ats_base(ats, 'https://api.lever.co')}/v0/postings/{slug}?mode=json")
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict) or not item.get("text"):
                continue
            cats = item.get("categories") if isinstance(item.get("categories"), dict) else {}
            extra = []
            for lst in item.get("lists") or []:
                if isinstance(lst, dict):
                    extra.append(strip_html(_s(lst.get("text")) + " " + _s(lst.get("content"))))
            desc = strip_html(_s(item.get("descriptionPlain")) or _s(item.get("description")))
            desc = (desc + " " + " ".join(extra) + " " +
                    strip_html(_s(item.get("additionalPlain")) or _s(item.get("additional")))).strip()
            jobs.append(Job("lever", slug, _s(item.get("text")), _s(item.get("hostedUrl")),
                            _s(cats.get("location")), desc, str(item.get("createdAt", "")),
                            work_mode=detect_work_mode(_s(item.get("workplaceType")), _s(cats.get("location"))),
                            contract_type=_s(cats.get("commitment"))))
    elif ats == "ashby":
        data = fetch_json(f"{ats_base(ats, 'https://api.ashbyhq.com')}/posting-api/job-board/{slug}")
        for item in data.get("jobs", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            desc = _s(item.get("descriptionPlain")) or strip_html(_s(item.get("descriptionHtml")))
            mode = "remoto" if item.get("isRemote") else detect_work_mode(
                _s(item.get("workplaceType")), _s(item.get("location")))
            jobs.append(Job("ashby", slug, _s(item.get("title")),
                            _s(item.get("jobUrl")) or _s(item.get("applyUrl")),
                            _s(item.get("location")), desc, _s(item.get("publishedAt")),
                            work_mode=mode, contract_type=_s(item.get("employmentType"))))
    elif ats == "workable":
        data = fetch_json(f"{ats_base(ats, 'https://apply.workable.com')}/api/v1/widget/accounts/{slug}")
        for item in data.get("jobs", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            loc = item.get("location") if isinstance(item.get("location"), dict) else {}
            mode = "remoto" if item.get("telecommuting") else detect_work_mode(_s(loc.get("location_str")))
            jobs.append(Job("workable", slug, _s(item.get("title")), _s(item.get("url")),
                            _s(loc.get("location_str")), strip_html(_s(item.get("description"))),
                            _s(item.get("published_on")), work_mode=mode,
                            contract_type=_s(item.get("employment_type"))))
    elif ats == "smartrecruiters":
        offset = 0
        while True:
            data = fetch_json(
                f"{ats_base(ats, 'https://api.smartrecruiters.com')}/v1/companies/{slug}/postings?limit=100&offset={offset}")
            content = data.get("content", []) if isinstance(data, dict) else []
            for item in content:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                loc = item.get("location") if isinstance(item.get("location"), dict) else {}
                exp = item.get("experienceLevel") if isinstance(item.get("experienceLevel"), dict) else {}
                typ = item.get("typeOfEmployment") if isinstance(item.get("typeOfEmployment"), dict) else {}
                # The listing API carries no description: it enters empty and evaluation
                # routes it to explicit review instead of discarding it (C1).
                desc = " ".join(filter(None, [_s(exp.get("label")), _s(typ.get("label"))]))
                jobs.append(Job("smartrecruiters", slug, _s(item.get("name")),
                                f"https://jobs.smartrecruiters.com/{slug}/{item.get('id','')}",
                                ", ".join(str(loc.get(k, "")) for k in ("city", "region", "country") if loc.get(k)),
                                desc, _s(item.get("releasedDate")),
                                work_mode="remoto" if loc.get("remote") else detect_work_mode(_s(loc.get("city"))),
                                contract_type=_s(typ.get("label"))))
            total = data.get("totalFound") if isinstance(data, dict) else None
            offset += len(content)
            if not content or (isinstance(total, int) and offset >= total) or len(content) < 100:
                break
    else:
        raise ValueError(f"ATS não suportado: {ats}")
    return jobs


def collect_ats(companies: dict, max_workers: int = 8) -> tuple[list[Job], list[dict]]:
    """Collect boards in parallel; a board being down does not kill the round.

    Args:
        companies: Mapping of ATS key to board slugs to collect.
        max_workers: Thread pool size for parallel board collection.

    Returns:
        A ``(jobs, errors)`` tuple; the caller is required to look at the
        errors. Stale-cache warnings are included as errors.
    """
    errors: list[dict] = []
    STALE_CACHE_WARNINGS.clear()
    tasks = [(ats, slug) for ats, slugs in companies.items() for slug in slugs]
    jobs: list[Job] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_collect_board, ats, slug): (ats, slug) for ats, slug in tasks}
        for future in as_completed(futures):
            ats, slug = futures[future]
            try:
                jobs.extend(future.result())
            except Exception as exc:
                errors.append({"ats": ats, "slug": slug, "error": str(exc)[:300]})
    for warning in STALE_CACHE_WARNINGS:
        errors.append({"ats": "cache", "slug": "stale", "error": warning})
    LAST_COLLECT_ERRORS.clear()
    LAST_COLLECT_ERRORS.extend(errors)
    return jobs, errors


# ---------------------------------------------------------------- evaluation

BLOCKER_PATTERNS = [
    (r"gradua[cç][aã]o completa|superior completo|bacharelado completo|"
     r"forma[cç][aã]o superior (conclu[ií]da|completa)|bacharel em|"
     r"ensino superior (completo|conclu[ií]do)", "requires completed degree"),
    (r"ingl[eê]s fluente|fluent english|english fluency|\bc1\b|\bc2\b|"
     r"ingl[eê]s avan[cç]ado (obrigat[oó]rio|imprescind[ií]vel)|"
     r"reuni[oõ]es (di[aá]rias )?em ingl[eê]s", "requires fluent English/C1"),
    (r"angular.*(s[eê]nior|senior|especialista)|especialista.*angular",
     "senior Angular/specialist as central requirement"),
    (r"kubernetes.*(s[eê]nior|senior|especialista)|especialista.*kubernetes",
     "senior Kubernetes/specialist as central requirement"),
]
_NEGATION = re.compile(r"\b(nao|não|sem|nunca|dispensavel|dispensável|opcional)\b[^.]{0,40}$")
_DESIRABLE = re.compile(r"\b(diferencial|desejavel|desejável|nice to have|plus|bonus|bônus)\b")
_REQUIRED = re.compile(r"\b(obrigatorio|obrigatório|requisito|exigido|exige|necessario|necessário|"
                       r"experiencia (com|em)|experiência (com|em)|dominio|domínio)\b")


def _context_flags(text: str, start: int, end: int) -> tuple[bool, bool]:
    """Inspect the window around a match for negation/desirable context.

    Args:
        text: Normalized text being searched.
        start: Match start offset.
        end: Match end offset.

    Returns:
        A ``(negated, desirable)`` tuple of booleans.
    """
    before = text[max(0, start - 60):start]
    around = text[max(0, start - 60):end + 60]
    return bool(_NEGATION.search(before)), bool(_DESIRABLE.search(around))


@lru_cache(maxsize=512)
def skill_pattern(skill: str) -> re.Pattern:
    """Compile a word-boundary pattern for a skill term.

    Boundaries keep ``java`` from matching ``javascript``, ``sql`` from
    matching ``postgresql``, and ``git`` from matching ``github``.

    Args:
        skill: Skill term to match in normalized text.

    Returns:
        The compiled, cached regex pattern.
    """
    return re.compile(r"(?<![a-z0-9])" + re.escape(norm(skill)) + r"(?![a-z0-9])")


def _contains(text: str, skill: str) -> bool:
    """Check whether normalized text contains a skill term.

    Args:
        text: Normalized text to search.
        skill: Skill term to look for.

    Returns:
        True when the skill appears as a whole term.
    """
    return bool(skill_pattern(skill).search(text))


def job_age_days(posted_at: str, now: datetime | None = None) -> int | None:
    """Compute job age in America/Bahia calendar days (L3).

    A future date more than 1 day ahead is invalid data and yields unknown
    age, never ``fresh forever``.

    Args:
        posted_at: Stored publication date/datetime text.
        now: Reference instant; defaults to the current UTC time.

    Returns:
        Age in whole calendar days, or ``None`` when unknown/invalid.
    """
    dt = parse_instant(posted_at or "")
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    if dt > now + timedelta(days=1):
        return None
    return max(0, (now.astimezone(LOCAL_TZ).date() - dt.astimezone(LOCAL_TZ).date()).days)


def evaluate(job: Job, profile: dict, settings: dict,
             now: datetime | None = None) -> Evaluation:
    """Evaluate a job deterministically against the profile and settings.

    Applies blocker patterns (with negation/desirable context), title and
    stack gates, capped per-group skill subscores (M12: peripheral
    boilerplate does not compensate for a missing core), work-mode/city/
    contract/salary/years criteria from the profile (H8), and freshness
    rules. A blocker on an irrelevant job does not promote it into the
    review queue, and a source without a description is missing data, not
    missing fit, so it is never born discarded (C1). User-facing blockers,
    gaps, and rationale stay in Portuguese by design.

    Args:
        job: Job to evaluate.
        profile: Parsed profile with scoring skills and criteria.
        settings: Parsed settings with score/age thresholds.
        now: Reference instant for age computation; defaults to now.

    Returns:
        The :class:`Evaluation` with score, decision, blockers, strengths,
        gaps, and rationale.
    """
    title = norm(job.title)
    text = norm(f"{job.title} {job.location} {job.description}")
    blockers, strengths, gaps = [], [], []

    for pattern, label in BLOCKER_PATTERNS:
        if "requires completed degree" in label and profile.get("degree_completed"):
            continue
        if "requires fluent English/C1" in label and profile.get("english_fluent"):
            continue
        for m in re.finditer(pattern, text):
            negated, desirable = _context_flags(text, m.start(), m.end())
            if negated:
                continue
            if desirable:
                gaps.append(f"{label} (cited as differential)")
            else:
                blockers.append(label)
            break

    if re.search(r"\b(senior|sênior|sr\.?|spec|especialista|specialist|principal|staff|lead|líder|lider|master|arquiteto|architect)\b", title):
        blockers.append("seniority above junior/mid target")
    title_on_target = any(skill_pattern(t).search(title)
                          for t in profile.get("target_titles", [])) or (
        "backend" in title or "back-end" in title or (
            bool(skill_pattern("java").search(title))
            and any(w in title for w in ["desenvolved", "developer", "engineer", "engenheir"])))
    if not title_on_target:
        gaps.append("title outside backend/Java target")
    primary_stack_mismatch = bool(re.search(
        r"c#|\.net|asp\.net|python|golang|\bgo\b|ruby|php|node\.?js|react|angular|vue|front-?end|ios|android|flutter|data engineer|engenheir\w* de dados",
        title)) and not skill_pattern("java").search(title)
    if primary_stack_mismatch:
        blockers.append("primary stack outside Java/backend target")
    intern_role = bool(re.search(r"\b(estagiario|estagiaria|trainee|aprendiz)\b", title))
    if intern_role:
        blockers.append("internship/trainee outside junior/mid target")
    other_role = bool(re.search(
        r"\b(product manager|product owner|designer|ux|ui designer|analista de suporte|"
        r"suporte tecnico|qa|quality assurance|testador|scrum master|gerente|coordenador|"
        r"recrutador|vendedor|marketing|estagiario|estagiária|trainee)\b", title)) \
        and not skill_pattern("java").search(title) and "backend" not in title
    if other_role:
        blockers.append("role outside target (not backend/Java development)")

    scoring = profile.get("scoring_skills") or {norm(s): 4 for s in profile.get("skills_strong", [])}
    score = 0
    matched: set[str] = set()
    for skill, points in scoring.items():
        if _contains(text, skill):
            matched.add(norm(skill))
    # Variants of the same skill count once (the highest weight).
    for group in ({"spring", "spring boot"}, {"api rest", "apis rest", "rest api"}):
        present = group & matched
        if len(present) > 1:
            matched -= present - {max(present, key=lambda s: scoring.get(s, 0))}
    # Capped per-group subscores (M12): peripheral boilerplate does not offset a
    # missing core; a lean, perfect job does not lose to a long, mediocre one.
    groups = {
        "núcleo": ({"java", "spring boot", "spring", "spring security", "apis rest",
                    "api rest", "rest api", "kotlin"}, 55),
        "dados": ({"postgresql", "sql", "redis", "flyway", "jpa", "hibernate",
                   "mongodb", "mysql"}, 20),
        "qualidade/devops": ({"junit", "testcontainers", "wiremock", "docker",
                              "github actions", "git", "opentelemetry", "prometheus"}, 20),
        "domínio": ({"pix", "boleto", "idempotencia", "outbox", "jwt", "oauth2",
                     "mtls", "rabbitmq", "kafka"}, 20),
        "arquitetura": ({"arquitetura hexagonal", "clean architecture"}, 8),
    }
    subscores: dict[str, int] = {}
    counted: set[str] = set()
    for group_name, (members, cap) in groups.items():
        present = matched & members
        if present:
            subscores[group_name] = min(cap, sum(int(scoring.get(k, 4)) for k in present))
            counted |= present
    rest = matched - counted
    if rest:
        subscores["outros"] = min(15, sum(int(scoring.get(k, 4)) for k in rest))
    score += sum(subscores.values())
    strengths.extend(sorted(matched))
    java_present = "java" in matched or _contains(text, "java")
    if not java_present:
        gaps.append("Java does not appear")
        score -= 15
    if re.search(r"\b(junior|júnior|jr|pleno|pl|mid|mid-level)\b", title):
        score += 10
        strengths.append("compatible seniority")

    # Mode/city/contract/salary/years (profile criteria, H8).
    work_modes = profile.get("work_modes") or {}
    hybrid_cities = [norm(c) for c in work_modes.get("hybrid_cities", [])]
    mode = job.work_mode or detect_work_mode(job.title, job.location, job.description[:400])
    negated_remote = bool(re.search(r"\b(nao|não) (e|é) remoto\b|\bsem (opcao|opção) (de )?remoto\b", text))
    if mode == "remoto" and not negated_remote:
        if re.search(r"\b(us only|usa only|apenas (eua|estados unidos)|residentes? (nos|em) (eua|usa)|"
                     r"must be (based|located) in the (us|usa|united states))\b", text):
            blockers.append("remoto restrito a outro país")
        else:
            score += 5
            strengths.append("remoto")
    if mode == "hibrido" and hybrid_cities:
        place = norm(f"{job.location} {job.title}")
        if any(city in place for city in hybrid_cities):
            strengths.append("híbrido em cidade-alvo")
        elif place.strip() and not re.search(r"\b(brasil|brazil|remoto)\b", place):
            blockers.append(f"hybrid outside target cities ({job.location or 'location not informed'})")
        else:
            gaps.append("hybrid without confirmed city")
    if "brasil" in text or "brazil" in text:
        score += 3

    salary = profile.get("salary_expectation_brl_month") or {}
    floor_clt = min((v.get("clt", 0) for v in salary.values() if isinstance(v, dict)), default=0)
    amounts = []
    for raw in re.findall(r"r\$\s*([\d.,]+)\s*(mil|k)?", text):
        try:
            value = float(raw[0].replace(".", "").replace(",", "."))
        except ValueError:
            continue
        if raw[1]:
            value *= 1000
        if 500 <= value <= 100000:
            amounts.append(value)
    if amounts and floor_clt and max(amounts) < floor_clt:
        gaps.append(f"salário citado abaixo do piso (R$ {max(amounts):,.0f} < R$ {floor_clt:,.0f})".replace(",", "."))
    contract = norm(job.contract_type)
    if re.search(r"\b(pj|pessoa juridica)\b", contract) or re.search(r"\bcontrata[cç][aã]o pj\b|\bmodelo pj\b", text):
        gaps.append("PJ contract (CLT is the preference)")
    years = [int(y) for y in re.findall(
        r"(?:minimo|min\.?|pelo menos|mais de|acima de)\s*(\d{1,2})\s*anos", text)]
    years += [int(y) for y in re.findall(r"(\d{1,2})\+?\s*anos de experiencia", text)]
    if years:
        required_years = max(years)
        if required_years >= 5:
            blockers.append(f"requires {required_years}+ years of experience")
        elif required_years >= 3:
            gaps.append(f"requires {required_years} years of experience")

    if re.search(r"\b(liderar|lideranca tecnica|liderança técnica)\b[^.]{0,40}\b(squad|time|equipe|tech lead)\b", text) \
            or re.search(r"\btech lead\b|\blider tecnico\b|\blíder técnico\b", text):
        gaps.append("description asks for technical leadership (above junior/mid target)")
    for skill in profile.get("skills_studying", []):
        m = skill_pattern(skill).search(text)
        if not m:
            continue
        negated, desirable = _context_flags(text, m.start(), m.end())
        if negated:
            continue
        gaps.append(f"{skill} studying")
        around = text[max(0, m.start() - 60):m.end() + 60]
        if _REQUIRED.search(around) and not desirable:
            score -= 4

    score = max(0, min(100, score))
    age_days = job_age_days(job.posted_at, now=now)
    max_age = int(settings.get("max_job_age_days", 14))
    review_min = int(settings.get("review_min_score", 55))
    if age_days is None:
        gaps.append("publication date not provided")
    elif age_days > max_age:
        gaps.append(f"old job: {age_days} days")
    no_description = len((job.description or "").strip()) < 80
    if no_description:
        gaps.append("no description at source — review manually via link")
    mixed_level = bool(re.search(r"\b(pleno|pl|junior|júnior|jr|mid)\b", title))
    hard_blocker = primary_stack_mismatch or other_role or intern_role or (
        any("seniority above" in b for b in blockers) and not mixed_level)
    if hard_blocker:
        decision = "discard"
    elif age_days is not None and age_days > max_age:
        if blockers:
            gaps.append("old AND with blocker — check before investing time")
        decision = "manual_old" if score >= review_min or (no_description and title_on_target) else "discard"
    elif score < 50 and not (no_description and title_on_target):
        # A blocker on an irrelevant job does not promote it to the review queue.
        decision = "discard"
    elif blockers:
        decision = "review"
    elif no_description and title_on_target:
        # Source without description (career-ops/SmartRecruiters): a low score is
        # missing data, not missing fit. It is never born discarded (C1).
        decision = "review"
    elif score < 50:
        decision = "discard"
    elif age_days is None and score >= review_min:
        decision = "review"
    elif not title_on_target or not java_present or subscores.get("núcleo", 0) < 40:
        # Title/Java/core gate: peripheral skills do not offset a missing core;
        # review at most, never priority (C3/M12).
        decision = "review" if score >= review_min else "discard"
    elif score >= int(settings.get("audit_min_score", 60)):
        decision = "priority"
    elif score >= review_min:
        decision = "review"
    else:
        decision = "discard"
    sub = ", ".join(f"{k} {v}" for k, v in subscores.items()) or "no skills"
    rationale = (f"Score {score} (subscores: {sub}); strengths: {', '.join(strengths[:6]) or 'none clear'}; "
                 f"gaps: {', '.join(gaps[:4]) or 'none'}.")
    return Evaluation(score, decision, blockers, strengths, gaps, rationale)
