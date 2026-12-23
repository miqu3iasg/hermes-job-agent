"""Registry of target companies and their ATS boards.

The registry (``config/companies.json``) lists which Greenhouse, Lever,
Ashby, Workable, and SmartRecruiters boards stage 1 collects, with
priority ordering and enable/disable state per company.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .core import atomic_write_text

SUPPORTED_ATS = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"}


def _now() -> str:
    """Return the current UTC time as an ISO timestamp.

    Returns:
        ISO 8601 timestamp with UTC offset.
    """
    return datetime.now(timezone.utc).isoformat()


def load_registry(path: Path) -> dict:
    """Load the company registry, tolerating the legacy format.

    Args:
        path: Registry JSON file; a missing file yields an empty registry.

    Returns:
        Registry dict with ``version`` and ``companies`` keys. The legacy
        ``{"greenhouse": ["slug"], ...}`` shape is converted on load.
    """
    if not path.exists():
        return {"version": 2, "companies": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if "companies" in data:
        return data
    # Legacy format compatibility: {"greenhouse": ["slug"], ...}
    companies = []
    for ats, slugs in data.items():
        if ats in SUPPORTED_ATS:
            for slug in slugs or []:
                companies.append(new_company(slug, ats, slug))
    return {"version": 2, "companies": companies}


def save_registry(path: Path, registry: dict) -> None:
    """Persist the company registry atomically.

    Args:
        path: Registry JSON file to write.
        registry: Registry dict to serialize.
    """
    atomic_write_text(path, json.dumps(registry, ensure_ascii=False, indent=2) + "\n")


def slugify(value: str) -> str:
    """Normalize a board slug or careers URL into a bare slug.

    Args:
        value: Raw slug or URL pasted by the user.

    Returns:
        Lowercase slug with unsupported characters replaced by dashes.
    """
    value = value.strip().lower()
    value = re.sub(r"^https?://[^/]+/", "", value)
    value = value.split("/")[0].split("?")[0]
    return re.sub(r"[^a-z0-9._-]", "-", value).strip("-")


def new_company(name: str, ats: str, slug: str, tags: list[str] | None = None,
                priority: int = 3, careers_url: str = "", notes: str = "") -> dict:
    """Build a validated registry entry for a target company.

    Args:
        name: Human-readable company name.
        ats: ATS key; must be one of ``SUPPORTED_ATS``.
        slug: Board slug on that ATS.
        tags: Optional tags, stored trimmed, lowercased, and deduplicated.
        priority: Collection priority; 1 is collected first.
        careers_url: Optional careers page URL (http/https only).
        notes: Optional free-text notes.

    Returns:
        The registry entry dict, enabled and stamped with ``added_at``.

    Raises:
        ValueError: If the ATS is unsupported, the slug is invalid, or the
            careers URL is not http/https.
    """
    ats = ats.strip().lower()
    if ats not in SUPPORTED_ATS:
        raise ValueError(f"ATS não suportado: {ats}. Use: {', '.join(sorted(SUPPORTED_ATS))}")
    slug = slugify(slug)
    if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", slug):
        raise ValueError(f"Slug inválido: {slug!r} (use letras, números, . _ -)")
    if careers_url and not careers_url.startswith(("https://", "http://")):
        raise ValueError("careers_url precisa ser http/https")
    return {
        "name": name.strip(),
        "ats": ats,
        "slug": slug,
        "enabled": True,
        "priority": int(priority),
        "tags": sorted({t.strip().lower() for t in (tags or []) if t.strip()}),
        "careers_url": careers_url.strip(),
        "notes": notes.strip(),
        "added_at": _now(),
        "last_checked_at": None,
        "last_jobs_found": None,
    }


def add_company(registry: dict, company: dict) -> bool:
    """Add a company to the registry, updating an existing entry in place.

    An entry with the same ATS and slug is refreshed (keeping its original
    ``added_at``) and re-enabled instead of duplicated.

    Args:
        registry: Registry dict, mutated in place.
        company: Entry built by :func:`new_company`.

    Returns:
        True when a new entry was added, False when an existing one was
        updated.
    """
    for existing in registry["companies"]:
        if existing["ats"] == company["ats"] and existing["slug"] == company["slug"]:
            existing.update({k: v for k, v in company.items() if k not in {"added_at"}})
            existing["enabled"] = True
            return False
    registry["companies"].append(company)
    registry["companies"].sort(key=lambda c: (c.get("priority", 3), c["name"].lower()))
    return True


def set_enabled(registry: dict, ats: str, slug: str, enabled: bool) -> bool:
    """Enable or disable a registry entry.

    Args:
        registry: Registry dict, mutated in place.
        ats: ATS key of the entry.
        slug: Board slug of the entry.
        enabled: New enabled state.

    Returns:
        True when the entry was found and updated.
    """
    slug = slugify(slug)
    for company in registry["companies"]:
        if company["ats"] == ats.lower() and company["slug"] == slug:
            company["enabled"] = enabled
            return True
    return False


def remove_company(registry: dict, ats: str, slug: str) -> bool:
    """Remove a registry entry.

    Args:
        registry: Registry dict, mutated in place.
        ats: ATS key of the entry.
        slug: Board slug of the entry.

    Returns:
        True when an entry was removed.
    """
    slug = slugify(slug)
    before = len(registry["companies"])
    registry["companies"] = [c for c in registry["companies"]
                             if not (c["ats"] == ats.lower() and c["slug"] == slug)]
    return len(registry["companies"]) != before


def import_csv(registry: dict, csv_path: Path) -> tuple[int, int]:
    """Import companies from a CSV file into the registry.

    Rows missing ``name``, ``ats``, or ``slug`` are skipped; ``tags`` are
    split on ``;`` or ``|``.

    Args:
        registry: Registry dict, mutated in place.
        csv_path: CSV file with name/ats/slug columns.

    Returns:
        An ``(added, updated)`` count tuple.

    Raises:
        ValueError: If a row has an unsupported ATS, invalid slug, or bad
            careers URL (propagated from :func:`new_company`).
    """
    added = updated = 0
    with csv_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not row.get("name") or not row.get("ats") or not row.get("slug"):
                continue
            tags = [t for t in re.split(r"[;|]", row.get("tags") or "") if t.strip()]
            company = new_company(
                row["name"], row["ats"], row["slug"], tags=tags,
                priority=int(row.get("priority") or 3),
                careers_url=row.get("careers_url") or "", notes=row.get("notes") or "",
            )
            if add_company(registry, company):
                added += 1
            else:
                updated += 1
    return added, updated


def enabled_by_ats(registry: dict) -> dict[str, list[str]]:
    """Group enabled board slugs by ATS, in collection order.

    Priority orders collection (1 first); tags and careers_url are
    metadata. An unknown ATS is passed through as-is so ``collect_ats``
    records the error instead of raising ``KeyError`` or staying silent.

    Args:
        registry: Registry dict to read.

    Returns:
        Mapping of ATS key to its enabled slugs, ordered by priority then
        company name.
    """
    result: dict[str, list[str]] = {ats: [] for ats in SUPPORTED_ATS}
    # priority orders collection (1 = first); tags/careers_url are metadata.
    ordered = sorted(registry.get("companies", []),
                     key=lambda c: (c.get("priority", 3), c.get("name", "").lower()))
    for company in ordered:
        if company.get("enabled", True):
            # An unknown ATS passes through as-is: collect_ats records the error
            # instead of KeyError or silence.
            result.setdefault(company["ats"], []).append(company["slug"])
    return result
