"""Sync evaluation criteria from the resume, the source of truth.

A skill that leaves the resume leaves the criteria; a new skill in the
resume starts scoring. Mentions in a studying context never become
strong skills, and the profile's ``truth_limits`` also veto strong
skills.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .core import ROOT, atomic_write_text, norm, skill_pattern

PROFILE_PATH = ROOT / "config" / "profile.json"

# Known taxonomy: resume term -> score weight when it appears in a job.
# The resume is the source of truth: a skill leaving it leaves the criteria;
# a new skill entering it starts scoring. A mention in a studying
# context ("estudando X", "em estudo") does NOT become a strong skill: it goes to
# skills_studying. The profile's truth_limits also veto strong skills.
SKILL_TAXONOMY = {
    "java": 25,
    "kotlin": 18,
    "spring boot": 15,
    "spring security": 8,
    "spring": 10,
    "api rest": 8,
    "rest api": 8,
    "apis rest": 8,
    "postgresql": 8,
    "sql": 5,
    "mysql": 5,
    "redis": 5,
    "flyway": 4,
    "jpa": 5,
    "hibernate": 5,
    "junit": 6,
    "testcontainers": 6,
    "mockito": 5,
    "wiremock": 4,
    "docker": 5,
    "kubernetes": 6,
    "github actions": 4,
    "ci/cd": 4,
    "microsservicos": 5,
    "microservices": 5,
    "arquitetura hexagonal": 5,
    "clean architecture": 4,
    "rabbitmq": 4,
    "kafka": 5,
    "jwt": 4,
    "oauth2": 4,
    "mtls": 4,
    "opentelemetry": 4,
    "prometheus": 4,
    "grafana": 3,
    "pix": 6,
    "boleto": 4,
    "idempotencia": 4,
    "outbox": 3,
    "aws": 5,
    "azure": 5,
    "angular": 6,
    "react": 5,
    "typescript": 5,
    "python": 6,
    "fastapi": 5,
    "langchain": 5,
    "rag": 5,
    "pgvector": 5,
    "terraform": 4,
    "linux": 3,
    "git": 3,
    "mongodb": 4,
    "elasticsearch": 4,
    # Real resume skills that were missing from the taxonomy:
    "totp": 3,
    "localstack": 3,
    "s3": 3,
    "sqs": 3,
    "sns": 3,
    "modular monolith": 3,
    "spec-driven development": 2,
}
_STUDYING_CONTEXT = re.compile(
    r"\b(estudando|em estudo|aprendendo|cursando|em aprendizado|"
    r"atualmente estudando|foco de estudo)\b"
)


def resume_path(profile: dict) -> Path:
    """Resolve the resume path configured in the profile.

    Args:
        profile: Parsed profile, optionally carrying ``resume_path``.

    Returns:
        Absolute path to the resume file.
    """
    raw = profile.get(
        "resume_path", "assets/Miqueias-Medeiros-desenvolvedor-backend.pdf"
    )
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def file_hash(path: Path) -> str:
    """Compute the SHA-256 hex digest of a file.

    Args:
        path: File to hash.

    Returns:
        The hex digest.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_resume_text(path: Path) -> str | None:
    """Extract plain text from a resume file.

    Text/Markdown resumes are read directly; PDFs go through
    ``pdftotext -layout`` when poppler is installed.

    Args:
        path: Resume file (.txt, .md, or .pdf).

    Returns:
        The extracted text, or ``None`` when extraction is unavailable or
        yields nothing.
    """
    if path.suffix.lower() in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".pdf" and shutil.which("pdftotext"):
        out = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return out.stdout if out.returncode == 0 and out.stdout.strip() else None
    return None


def detect_skills(text: str, profile: dict) -> tuple[dict, set]:
    """Detect strong (weighted) and studying skills from resume text.

    Uses word boundaries (java != javascript), per-line studying context,
    and the ``truth_limits`` veto: a skill declared as being studied in the
    profile never becomes strong from an incidental mention. AWS mentioned
    only via LocalStack is test experience, not production; a named AWS
    service outside a LocalStack context counts.

    Args:
        text: Extracted resume text.
        profile: Parsed profile, read for ``truth_limits``.

    Returns:
        A ``(strong_skills_with_weights, studying_skills)`` tuple.
    """
    lines = [norm(seg) for seg in re.split(r"[\n.;•|]", text) if seg.strip()]
    strong_text = "\n".join(l for l in lines if not _STUDYING_CONTEXT.search(l))
    studying_text = "\n".join(l for l in lines if _STUDYING_CONTEXT.search(l))
    vetoed = set()
    for limit in profile.get("truth_limits", []):
        limit_norm = norm(limit)
        if "em estudo" in limit_norm:
            vetoed |= {
                skill
                for skill in SKILL_TAXONOMY
                if skill_pattern(skill).search(limit_norm)
            }
    detected = {
        skill: weight
        for skill, weight in SKILL_TAXONOMY.items()
        if skill_pattern(skill).search(strong_text) and skill not in vetoed
    }
    studying = {
        skill for skill in SKILL_TAXONOMY if skill_pattern(skill).search(studying_text)
    } | vetoed
    if "spring boot" in detected:
        detected.pop("spring", None)
    if "apis rest" in detected:
        detected.pop("api rest", None)
        detected.pop("rest api", None)
    # AWS mentioned only via LocalStack is test experience, not production.
    # With a named AWS service outside a LocalStack context, it counts.
    if "aws" in detected:
        aws_lines = [l for l in lines if skill_pattern("aws").search(l)]
        real_aws = any("localstack" not in l for l in aws_lines) or bool(
            re.search(r"\b(s3|sqs|sns|ec2|lambda|dynamodb|rds)\b", strong_text)
            and any("aws" in l and "localstack" not in l for l in lines)
        )
        if not real_aws:
            detected.pop("aws", None)
    studying -= set(detected)
    return detected, studying


def _degree_completed(profile: dict, normalized: str) -> bool:
    # Primary source: the structured education field. A completed technical
    # course is not a degree; an in-progress ADS is not a completed degree.
    """Determine whether the profile holds a completed degree.

    The structured ``education`` field is the primary source: a completed
    technical course is not a degree, and an in-progress degree is not a
    completed one. Resume text is only a fallback when no structured
    education exists.

    Args:
        profile: Parsed profile with optional ``education`` entries.
        normalized: Normalized resume text for the fallback check.

    Returns:
        True when a completed degree is evidenced.
    """
    for edu in profile.get("education", []):
        course = norm(edu.get("course", ""))
        status = norm(edu.get("status", ""))
        is_degree = any(
            w in course
            for w in (
                "analise e desenvolvimento",
                "bacharel",
                "licenciatura",
                "engenharia",
                "ciencia da computacao",
                "sistemas de informacao",
            )
        )
        if is_degree and status in {"concluido", "concluida", "completo", "completa"}:
            return True
    if profile.get("education"):
        return False
    return any(
        term in normalized
        for term in ("graduacao completa", "superior completo", "bacharelado concluido")
    )


def _english_fluent(profile: dict, normalized: str) -> bool:
    """Determine whether the profile claims fluent English.

    Args:
        profile: Parsed profile with optional ``languages.english``.
        normalized: Normalized resume text for the fallback check.

    Returns:
        True when fluent English is claimed (intermediate does not count).
    """
    english = norm((profile.get("languages") or {}).get("english", ""))
    if english:
        return "fluente" in english and "intermediario" not in english
    return "ingles fluente" in normalized or "fluent english" in normalized


def sync_profile_from_resume(force: bool = False) -> dict:
    """Sync ``config/profile.json`` criteria from the resume file.

    Skips work when the resume hash is unchanged. Studying skills are the
    union of what was already recorded, the resume's studying context, and
    ``truth_limits``, minus whatever became a genuinely strong skill.

    Args:
        force: Re-sync even when the resume hash is unchanged.

    Returns:
        Result dict with ``changed``, ``synced``, ``added``, ``removed``,
        and a user-facing ``reason`` (in Portuguese).
    """
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    path = resume_path(profile)
    result = {
        "changed": False,
        "synced": False,
        "added": [],
        "removed": [],
        "reason": "",
    }
    if not path.exists():
        result["reason"] = f"currículo não encontrado: {path}"
        return result
    digest = file_hash(path)
    if not force and profile.get("resume_sha256") == digest:
        result["reason"] = "currículo sem alteração"
        return result
    result["changed"] = True
    text = extract_resume_text(path)
    if not text:
        result["reason"] = (
            "currículo mudou, mas não consegui extrair texto (instale poppler/pdftotext ou peça ao Hermes para atualizar profile.json)"
        )
        return result
    normalized = norm(text)
    detected, studying = detect_skills(text, profile)
    old = set(profile.get("skills_strong", []))
    new = set(detected)
    result["added"] = sorted(new - old)
    result["removed"] = sorted(old - new)
    profile["skills_strong"] = sorted(new)
    profile["scoring_skills"] = detected
    # Studying: union of what was already there, the resume's studying context,
    # and truth_limits, minus whatever became a genuinely strong skill.
    profile["skills_studying"] = sorted(
        ({norm(s) for s in profile.get("skills_studying", [])} | studying) - new
    )
    profile["degree_completed"] = _degree_completed(profile, normalized)
    profile["english_fluent"] = _english_fluent(profile, normalized)
    profile["resume_sha256"] = digest
    profile["profile_synced_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_text(
        PROFILE_PATH, json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
    )
    result["synced"] = True
    result["reason"] = "critérios atualizados a partir do currículo"
    return result
