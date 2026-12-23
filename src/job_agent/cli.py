"""Command-line interface for the audit-only job agent.

Wires the collection stages (ATS boards and GitHub Issues, Hermes
discovery imports, and the vendored career-ops scan), evaluation, and
the daily audit note. Nothing here submits an application; applying is
manual, one posting at a time, from the note.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .audit import MAIN_DECISIONS, effective_decision, today_local, write_audit_report
from .companies import (
    SUPPORTED_ATS,
    add_company,
    enabled_by_ats,
    import_csv,
    load_registry,
    new_company,
    remove_company,
    save_registry,
    set_enabled,
)
from .core import (
    LOCAL_TZ,
    ROOT,
    Job,
    append_log,
    atomic_write_text,
    collect_ats,
    connect,
    evaluate,
    finish_run,
    load_env_file,
    record_run,
    save_evaluation,
    upsert_job,
)
from .discovery import collect_github_issues, load_discovered_file
from .integrations import load_career_ops, load_email_alerts
from .nim import NimClient
from .profile_sync import sync_profile_from_resume

COMPANIES_PATH = ROOT / "config" / "companies.json"
CAREER_OPS_DIR = ROOT / "vendor" / "career-ops"
# Exit codes: 0 ok · 1 failure · 2 partial (ran with errors) · 3 another round running
EXIT_OK, EXIT_FAIL, EXIT_PARTIAL, EXIT_LOCKED = 0, 1, 2, 3


@contextmanager
def round_lock():
    """Hold the exclusive per-round lock for the project folder.

    Two 17:00 crons in the same folder must not collide on SQLite, the
    note, or the registry; the second one exits with code 3.

    Yields:
        Nothing; the lock is held for the duration of the ``with`` block.

    Raises:
        RuntimeError: If another round already holds the lock.
    """
    lock_path = ROOT / "data" / ".rodada.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise RuntimeError(
            "outra rodada do job-agent já está em execução nesta pasta; "
            "aguarde terminar (lock em data/.rodada.lock)"
        )
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def load_json(path):
    """Load a JSON file, resolving relative paths against the project root.

    Args:
        path: Absolute path, or a path relative to ``ROOT``.

    Returns:
        The parsed JSON content.
    """
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    return json.loads(path.read_text(encoding="utf-8"))


def demo_jobs() -> list[Job]:
    """Build the fixed sample jobs used by the isolated demo.

    Returns:
        A list of demo :class:`~job_agent.core.Job` postings.
    """
    return [
        Job(
            "demo",
            "Empresa Exemplo",
            "Desenvolvedor Backend Java Pleno",
            "https://example.com/jobs/1",
            "Remoto - Brasil",
            "Java 21, Spring Boot, APIs REST, PostgreSQL, JUnit, Testcontainers, Docker, microsserviços e PIX.",
        ),
        Job(
            "demo",
            "Outra Empresa",
            "Desenvolvedor Java Júnior",
            "https://example.com/jobs/2",
            "Remoto - Brasil",
            "Java, Spring, SQL, APIs REST e testes automatizados. Graduação completa obrigatória e inglês fluente.",
        ),
        Job(
            "demo",
            "Terceira Empresa",
            "Analista de Suporte",
            "https://example.com/jobs/3",
            "Presencial",
            "Atendimento a usuários e suporte técnico.",
        ),
    ]


def auto_sync_profile() -> None:
    """Sync evaluation criteria from the resume when it changed.

    Prints a summary when criteria were updated, or a warning when the
    resume changed but could not be synced.
    """
    result = sync_profile_from_resume()
    if result["synced"]:
        print(
            f"Currículo atualizado: critérios sincronizados (+{result['added']} -{result['removed']})."
        )
    elif result["changed"]:
        print(f"AVISO: {result['reason']}")


def derive_profile_summary(profile: dict) -> str:
    """Derive the NIM profile summary from the profile (M3).

    A single source of truth, with no duplicated hardcoded string drifting
    away from the resume.

    Args:
        profile: Parsed ``config/profile.json`` content.

    Returns:
        A summary of at most 600 characters.
    """
    if profile.get("summary"):
        return str(profile["summary"])[:600]
    skills = ", ".join(profile.get("skills_strong", [])[:10])
    levels = "/".join(profile.get("target_levels", ["júnior", "pleno"]))
    return (
        f"{profile.get('headline', 'Desenvolvedor backend')} ({levels}). "
        f"Skills: {skills}. Em estudo: {', '.join(profile.get('skills_studying', []))}."
    )[:600]


def evaluate_all(
    conn,
    profile: dict,
    settings: dict,
    use_nim: bool = False,
    nim_only_new: bool = True,
    stats: dict | None = None,
) -> int:
    """Re-evaluate every job in the database on each round.

    Current age, profile, and description decide, not the frozen evaluation
    from first collection (C2). Optionally asks NVIDIA NIM for a second
    opinion on review-decision jobs; the opinion is appended to the
    rationale and never changes score or decision.

    Args:
        conn: Open SQLite connection to the jobs database.
        profile: Parsed profile with scoring criteria.
        settings: Parsed settings (NIM endpoint/models, thresholds).
        use_nim: Whether to request NIM opinions for review jobs.
        nim_only_new: When true, only newly discovered review jobs get a
            fresh NIM opinion (cached opinions are reused either way).
        stats: Optional dict filled with the NIM status under ``nim``.

    Returns:
        The number of jobs evaluated.
    """
    rows = conn.execute("SELECT * FROM jobs").fetchall()
    nim = NimClient(
        settings.get("nim_base_url", ""),
        settings.get("nim_fast_model", ""),
        settings.get("nim_strong_model", ""),
        timeout_seconds=int(settings.get("nim_timeout_seconds", 45)),
        max_calls=int(settings.get("nim_max_calls_per_round", 20)),
    )
    summary = derive_profile_summary(profile)
    for row in rows:
        job = Job(
            row["source"],
            row["company"],
            row["title"],
            row["url"],
            row["location"] or "",
            row["description"] or "",
            row["posted_at"] or "",
            work_mode=row["work_mode"] or "",
            contract_type=row["contract_type"] or "",
        )
        ev = evaluate(job, profile, settings)
        was_new = row["status"] == "discovered" or not row["decision"]
        if use_nim and ev.decision == "review" and (was_new or not nim_only_new):
            desc_hash = hashlib.sha256(
                (job.title + job.description).encode()
            ).hexdigest()
            cached = row["nim_opinion"] if "nim_opinion" in row.keys() else None
            cached_hash = (
                row["nim_opinion_hash"] if "nim_opinion_hash" in row.keys() else None
            )
            if cached and cached_hash == desc_hash:
                ev.rationale += f" | NIM: {cached[:800]}"
            elif nim.enabled:
                opinion = nim.review_ambiguous(summary, job.title, job.description)
                if opinion:
                    ev.rationale += f" | NIM: {opinion[:800]}"
                    conn.execute(
                        "UPDATE jobs SET nim_opinion=?, nim_opinion_hash=? WHERE id=?",
                        (opinion[:2000], desc_hash, row["id"]),
                    )
        save_evaluation(conn, row["id"], ev, commit=False)
    conn.commit()
    if stats is not None:
        stats["nim"] = nim.status if use_nim else "não solicitado"
    if use_nim:
        print(f"NIM: {nim.status}")
    return len(rows)


def _update_registry_after_collect(registry, jobs, errors) -> None:
    """Update registry check metadata after a board collection.

    ``last_checked_at``/``last_jobs_found`` are set only for boards that
    answered; a failed board gets ``last_error`` instead of pretending it
    has zero jobs.

    Args:
        registry: Company registry dict, mutated and saved in place.
        jobs: Jobs collected in this round.
        errors: Per-board collection errors with ``ats``, ``slug``, and
            ``error`` keys.
    """
    counts: dict[tuple[str, str], int] = {}
    for job in jobs:
        counts[(job.source, job.company)] = counts.get((job.source, job.company), 0) + 1
    failed = {(e["ats"], e["slug"]): e["error"] for e in errors}
    now = datetime.now(timezone.utc).isoformat()
    for company in registry["companies"]:
        if not company.get("enabled", True):
            continue
        key = (company["ats"], company["slug"])
        if key in failed:
            company["last_error"] = failed[key]
            company["last_error_at"] = now
        else:
            company["last_checked_at"] = now
            company["last_jobs_found"] = counts.get(key, 0)
            company.pop("last_error", None)
            company.pop("last_error_at", None)
    save_registry(COMPANIES_PATH, registry)


def run_collect(args, mark_stage: bool = True) -> tuple[int, dict, list]:
    """Run stage 1 board collection (or the demo/reevaluate variants).

    Collecting boards alone does not include GitHub Issues, so when the
    stage is marked here it stays partial until ``audit --collect``
    completes both halves.

    Args:
        args: Parsed CLI namespace with ``demo``, ``use_nim``, and optional
            ``reevaluate_only`` attributes.
        mark_stage: Whether to record the script stage status in the note.

    Returns:
        An ``(exit_code, counts, errors)`` tuple.
    """
    if args.demo:
        return run_demo(args)
    auto_sync_profile()
    conn = connect()
    profile = load_json(ROOT / "config" / "profile.json")
    settings = load_json(ROOT / "config" / "settings.json")
    registry = load_registry(COMPANIES_PATH)
    if getattr(args, "reevaluate_only", False):
        evaluated = evaluate_all(conn, profile, settings, use_nim=args.use_nim)
        print(f"Reavaliadas: {evaluated} | audit-only (nenhuma candidatura enviada)")
        write_report(
            conn, stage=None, max_age_days=int(settings.get("max_job_age_days", 14))
        )
        write_run_summary(conn, f"reevaluate: {evaluated} vagas")
        return EXIT_OK, {"avaliadas": evaluated}, []

    jobs, errors = collect_ats(
        enabled_by_ats(registry), max_workers=int(settings.get("collect_workers", 8))
    )
    _update_registry_after_collect(registry, jobs, errors)
    names = {(c["ats"], c["slug"]): c["name"] for c in registry["companies"]}
    for (
        job
    ) in jobs:  # board returns the slug (c6bank); the note shows the name (C6 Bank)
        job.company = names.get((job.source, job.company), job.company)
    new = sum(1 for job in jobs if upsert_job(conn, job))
    nim_stats: dict = {}
    evaluated = evaluate_all(
        conn, profile, settings, use_nim=args.use_nim, stats=nim_stats
    )
    print(
        f"Coletadas: {len(jobs)} | novas: {new} | avaliadas: {evaluated} | "
        f"audit-only (nenhuma candidatura enviada)"
    )
    for err in errors:
        print(f"ERRO board {err['ats']}/{err['slug']}: {err['error']}")
    counts = {
        "coletadas": len(jobs),
        "novas": new,
        "boards_com_erro": len(errors),
        "nim": nim_stats.get("nim", "não solicitado"),
    }
    error_lines = [f"{e['ats']}/{e['slug']}: {e['error']}" for e in errors]
    total_boards = sum(1 for c in registry["companies"] if c.get("enabled", True))
    if errors and len(errors) >= total_boards:
        status, code = "falhou", EXIT_FAIL
    elif errors or mark_stage:
        # collect alone does not include GitHub Issues: stage 1 stays partial
        # until audit --collect completes both halves.
        status, code = "parcial", EXIT_PARTIAL if errors else EXIT_OK
        if mark_stage and not errors:
            error_lines.append(
                "GitHub Issues não coletado neste comando "
                "(use audit --collect para a etapa 1 completa)"
            )
    else:
        status, code = "ok", EXIT_OK
    if mark_stage:
        write_report(
            conn,
            stage="script",
            stage_status=status,
            stage_counts=counts,
            stage_errors=error_lines,
            max_age_days=int(settings.get("max_job_age_days", 14)),
        )
    write_run_summary(
        conn,
        f"collect: {len(jobs)} coletadas, {new} novas, {len(errors)} boards com erro",
        status=status,
        exit_code=code,
    )
    return code, counts, error_lines


def run_demo(args) -> tuple[int, dict, list]:
    """Run the isolated demo against a temporary database.

    Marks no stage and does not pollute the real database or daily note.

    Args:
        args: Parsed CLI namespace (unused beyond dispatch).

    Returns:
        An ``(exit_code, counts, errors)`` tuple.
    """
    profile = load_json(ROOT / "config" / "profile.json")
    settings = load_json(ROOT / "config" / "settings.json")
    with tempfile.TemporaryDirectory() as tmp:
        conn = connect(Path(tmp) / "demo.sqlite3")
        jobs = demo_jobs()
        for job in jobs:
            upsert_job(conn, job)
        evaluate_all(conn, profile, settings)
        for row in conn.execute(
            "SELECT score, decision, title FROM jobs ORDER BY score DESC"
        ):
            print(f"- [{row['score']}] {row['decision']}: {row['title']}")
    print("Demo isolado: nada foi gravado no banco real nem na nota do dia.")
    return EXIT_OK, {"demo": len(jobs)}, []


def write_run_summary(conn, event: str, status: str = "ok", exit_code: int = 0) -> Path:
    """Write the round summary report and record the run.

    Args:
        conn: Open SQLite connection to the jobs database.
        event: Event description; the part before ``:`` names the command.
        status: Run status recorded in the history (``ok``, ``parcial``,
            or ``falhou``).
        exit_code: Process exit code for the round.

    Returns:
        Path of the written ``reports/resumo-rodada.md``.
    """
    counts = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT decision, COUNT(*) FROM jobs GROUP BY decision"
        ).fetchall()
    }
    top = conn.execute(
        """SELECT score, company, title, url FROM jobs
           WHERE decision IN ('priority','auto_apply','review') ORDER BY score DESC LIMIT 5"""
    ).fetchall()
    record_run(conn, event.split(":")[0], status, event, exit_code)
    append_log(f"{event} | status={status} exit={exit_code}")
    lines = [
        "# Resumo da rodada",
        "",
        f"Gerado em {datetime.now(LOCAL_TZ).isoformat(timespec='seconds')} (America/Bahia)",
        f"Evento: {event}",
        "",
        f"Fila principal: {counts.get('priority', 0) + counts.get('auto_apply', 0) + counts.get('review', 0)} | "
        f"manual antiga: {counts.get('manual_old', 0)} | descartadas: {counts.get('discard', 0)}",
        "Report completo: reports/auditoria-vagas.md (aplicação é manual, vaga por vaga).",
        "",
        "## Top vagas da fila principal",
        "",
    ]
    for score, company, title, url in top:
        lines.append(f"- {score} — {title} @ {company}: {url}")
    if not top:
        lines.append("- Nenhuma vaga na fila principal.")
    path = ROOT / "reports" / "resumo-rodada.md"
    atomic_write_text(path, "\n".join(lines) + "\n")
    print(f"Resumo: {path}")
    return path


def write_report(
    conn,
    stage: str | None = None,
    stage_status: str = "ok",
    stage_counts: dict | None = None,
    stage_errors: list | None = None,
    max_age_days: int = 14,
) -> Path:
    """Regenerate the audit note, optionally recording a stage outcome.

    Args:
        conn: Open SQLite connection to the jobs database.
        stage: Stage that just finished, or ``None`` to only regenerate.
        stage_status: ``ok``, ``parcial``, or ``falhou`` for ``stage``.
        stage_counts: Counters to merge into the stage record.
        stage_errors: Error messages to record for the stage.
        max_age_days: Age above which a job leaves the main queue.

    Returns:
        Path of the dated note that was written.
    """
    return write_audit_report(
        conn,
        stage=stage,
        stage_status=stage_status,
        stage_counts=stage_counts,
        stage_errors=stage_errors,
        max_age_days=max_age_days,
    )


def run_companies(args) -> int:
    """Dispatch the ``companies`` subcommands against the registry.

    Args:
        args: Parsed CLI namespace with an ``action`` attribute (``list``,
            ``add``, ``enable``, ``disable``, ``remove``, ``import-csv``, or
            ``validate``) plus the action's own options.

    Returns:
        The process exit code.
    """
    registry = load_registry(COMPANIES_PATH)
    if args.action == "list":
        if not registry["companies"]:
            print("Nenhuma empresa-alvo cadastrada ainda.")
        for c in registry["companies"]:
            state = "ativa" if c.get("enabled", True) else "pausada"
            extra = f" ERRO: {c['last_error']}" if c.get("last_error") else ""
            print(
                f"[{state}] p{c.get('priority', 3)} {c['name']} — {c['ats']}/{c['slug']} "
                f"tags={','.join(c.get('tags', []))} vagas={c.get('last_jobs_found')}{extra}"
            )
        return EXIT_OK
    if args.action == "add":
        company = new_company(
            args.name,
            args.ats,
            args.slug,
            tags=[t for t in args.tags.split(",") if t.strip()],
            priority=args.priority,
            careers_url=args.careers_url,
            notes=args.notes,
        )
        created = add_company(registry, company)
        save_registry(COMPANIES_PATH, registry)
        print(
            f"{'Adicionada' if created else 'Atualizada'}: {company['name']} ({company['ats']}/{company['slug']})"
        )
        return EXIT_OK
    if args.action in {"enable", "disable"}:
        ok = set_enabled(registry, args.ats, args.slug, args.action == "enable")
        save_registry(COMPANIES_PATH, registry)
        print("OK" if ok else "Empresa não encontrada")
        return EXIT_OK if ok else EXIT_FAIL
    if args.action == "remove":
        ok = remove_company(registry, args.ats, args.slug)
        save_registry(COMPANIES_PATH, registry)
        print("Removida" if ok else "Empresa não encontrada")
        return EXIT_OK if ok else EXIT_FAIL
    if args.action == "import-csv":
        added, updated = import_csv(registry, Path(args.file))
        save_registry(COMPANIES_PATH, registry)
        print(f"Importação concluída: {added} adicionadas, {updated} atualizadas")
        return EXIT_OK
    if args.action == "validate":
        settings = load_json(ROOT / "config" / "settings.json")
        jobs, errors = collect_ats(
            enabled_by_ats(registry),
            max_workers=int(settings.get("collect_workers", 8)),
        )
        _update_registry_after_collect(registry, jobs, errors)
        counts: dict[tuple[str, str], int] = {}
        for job in jobs:
            counts[(job.source, job.company)] = (
                counts.get((job.source, job.company), 0) + 1
            )
        for c in registry["companies"]:
            if c.get("enabled", True):
                print(
                    f"{c['name']}: {counts.get((c['ats'], c['slug']), 0)} vagas"
                    + (f" (ERRO: {c['last_error']})" if c.get("last_error") else "")
                )
        return EXIT_PARTIAL if errors else EXIT_OK
    return EXIT_FAIL


def ingest_jobs(
    jobs: list[Job],
    use_nim: bool = False,
    stage: str = "hermes",
    stats: dict | None = None,
    stage_status: str | None = None,
    extra_errors: list | None = None,
) -> int:
    """Ingest one stage's jobs and mark its honest status in the note.

    Zero valid imported jobs means the stage failed; it is never reported
    as updated with zero jobs.

    Args:
        jobs: Jobs discovered by the stage.
        use_nim: Whether to request NIM opinions during re-evaluation.
        stage: Stage key to record (``script``, ``hermes``, ``career-ops``).
        stats: Optional import stats with ``skipped``/``errors`` counters.
        stage_status: Explicit stage status; derived from jobs/errors when
            ``None``.
        extra_errors: Additional error lines to record for the stage.

    Returns:
        The process exit code for the stage outcome.
    """
    auto_sync_profile()
    conn = connect()
    profile = load_json(ROOT / "config" / "profile.json")
    settings = load_json(ROOT / "config" / "settings.json")
    new = sum(1 for job in jobs if upsert_job(conn, job))
    nim_stats: dict = {}
    evaluated = evaluate_all(conn, profile, settings, use_nim=use_nim, stats=nim_stats)
    stats = stats or {}
    stats.setdefault("nim", nim_stats.get("nim"))
    skipped = int(stats.get("skipped", 0))
    errors = list(stats.get("errors", [])) + list(extra_errors or [])
    print(
        f"Descobertas: {len(jobs)} | novas: {new} | puladas/inválidas: {skipped} | "
        f"avaliadas: {evaluated} | audit-only (nenhuma candidatura enviada)"
    )
    for err in errors:
        print(f"ERRO: {err}")
    if stage_status is None:
        if not jobs:
            stage_status = "falhou"
            errors.append("nenhuma vaga válida importada nesta etapa")
        elif errors or skipped:
            stage_status = "parcial"
        else:
            stage_status = "ok"
    counts = {
        "descobertas": len(jobs),
        "novas": new,
        "puladas": skipped,
        "nim": stats.get("nim") or "não solicitado",
    }
    write_report(
        conn,
        stage=stage,
        stage_status=stage_status,
        stage_counts=counts,
        stage_errors=errors,
        max_age_days=int(settings.get("max_job_age_days", 14)),
    )
    write_run_summary(
        conn,
        f"discover/{stage}: {len(jobs)} descobertas, {new} novas, "
        f"status {stage_status}",
        status=stage_status,
        exit_code={"ok": EXIT_OK, "parcial": EXIT_PARTIAL, "falhou": EXIT_FAIL}[
            stage_status
        ],
    )
    return {"ok": EXIT_OK, "parcial": EXIT_PARTIAL, "falhou": EXIT_FAIL}[stage_status]


def run_discover(args) -> int:
    """Dispatch the ``discover`` subcommands.

    Covers the discovery plan, GitHub Issues collection, Hermes import
    files, career-ops import/scan, and email-alert import. GitHub alone is
    half of stage 1, so it is partial by definition.

    Args:
        args: Parsed CLI namespace with an ``action`` attribute plus the
            action's own options.

    Returns:
        The process exit code.
    """
    sources = load_json(ROOT / "config" / "sources.json")
    if args.action == "plan":
        print("Fontes de descoberta fora das empresas mapeadas:")
        for s in sorted(sources["sources"], key=lambda x: x.get("priority", 3)):
            if s.get("enabled", True):
                print(
                    f"- P{s.get('priority', 3)} {s['name']} [{s['type']}] {s.get('url') or s.get('repo') or ''} — {s.get('notes', '')}"
                )
        from datetime import timedelta

        cutoff = (datetime.now(LOCAL_TZ).date() - timedelta(days=14)).isoformat()
        print("\nQueries Google (after: calculado para 14 dias atrás):")
        for q in sources.get("google_queries", []):
            print(
                f"- {re.sub(r'after:(\{14d\}|\d{4}-\d{2}-\d{2})', f'after:{cutoff}', q)}"
            )
        if sources.get("queries"):
            print("\nQueries gerais de busca:")
            for q in sources["queries"]:
                print(f"- {q}")
        return EXIT_OK
    if args.action == "github":
        stats: dict = {}
        jobs = collect_github_issues(sources, stats=stats)
        # GitHub alone is half of stage 1: partial by definition.
        return ingest_jobs(
            jobs,
            use_nim=args.use_nim,
            stage="script",
            stats=stats,
            stage_status="parcial" if jobs else "falhou",
            extra_errors=[
                "boards ATS não coletados neste comando "
                "(use audit --collect para a etapa 1 completa)"
            ],
        )
    if args.action == "import":
        stats = {}
        jobs = load_discovered_file(Path(args.file), stats=stats)
        try:  # archive what Hermes found, dated, for auditing (L6)
            archive = ROOT / "data" / "archive"
            archive.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d-%H%M%S")
            shutil.copyfile(
                args.file, archive / f"discovered-{stamp}{Path(args.file).suffix}"
            )
        except Exception:
            pass
        return ingest_jobs(jobs, use_nim=args.use_nim, stats=stats)
    if args.action == "career-ops-scan":
        return run_career_ops_scan(args)
    if args.action == "career-ops":
        stats = {}
        jobs = load_career_ops(Path(args.path), stats=stats)
        return ingest_jobs(jobs, use_nim=args.use_nim, stage="career-ops", stats=stats)
    if args.action == "email":
        stats = {}
        jobs = load_email_alerts(Path(args.file), stats=stats)
        return ingest_jobs(
            jobs,
            use_nim=args.use_nim,
            stats=stats,
            stage_status="parcial" if jobs else "falhou",
            extra_errors=["só alertas de email; busca do Hermes no browser não rodou"],
        )
    return EXIT_FAIL


def _vendor_version() -> str:
    """Return the vendored career-ops short git revision.

    Returns:
        The short commit hash, or the unknown marker when git or the vendor
        checkout is unavailable.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(CAREER_OPS_DIR), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.stdout.strip() or "desconhecida"
    except Exception:
        return "desconhecida"


def _minimal_env() -> dict:
    """Build a minimal environment for third-party code.

    Contains no ``NVIDIA_API_KEY`` or any other user credential.

    Returns:
        Environment mapping with only basic locale/path variables and
        ``NODE_ENV=production``.
    """
    keep = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["NODE_ENV"] = "production"
    return env


def _mark_stage_failed(stage: str, reason: str) -> None:
    """Record a stage as failed in the note and print the reason.

    Args:
        stage: Stage key to mark failed.
        reason: Human-readable failure reason recorded as the stage error.
    """
    conn = connect()
    settings = load_json(ROOT / "config" / "settings.json")
    write_report(
        conn,
        stage=stage,
        stage_status="falhou",
        stage_counts={},
        stage_errors=[reason],
        max_age_days=int(settings.get("max_job_age_days", 14)),
    )
    print(f"ERRO: {reason}")


def run_career_ops_scan(args) -> int:
    """Run stage 3: vendored career-ops scan, pipeline import, note.

    A failed scan never imports a stale pipeline as if it succeeded: the
    stage is marked failed in the note and the exit code is 1. Profile
    criteria are synced before the stage runs (L1).

    Args:
        args: Parsed CLI namespace with ``skip_scan`` and ``use_nim``.

    Returns:
        The process exit code.
    """
    auto_sync_profile()  # criteria synced BEFORE the stage (L1)
    pipeline = CAREER_OPS_DIR / "data" / "pipeline.md"
    if not CAREER_OPS_DIR.exists():
        _mark_stage_failed("career-ops", "career-ops não instalado (rode ./setup.sh)")
        return EXIT_FAIL
    stale_note = None
    if not args.skip_scan:
        if not shutil.which("node"):
            _mark_stage_failed(
                "career-ops", "Node.js não encontrado (career-ops pede Node 22.13+)"
            )
            return EXIT_FAIL
        print(
            f"Rodando scan do career-ops (vendor {_vendor_version()}, node scan.mjs)..."
        )
        try:
            result = subprocess.run(
                ["node", "scan.mjs"],
                cwd=CAREER_OPS_DIR,
                env=_minimal_env(),
                timeout=900,
            )
        except subprocess.TimeoutExpired:
            _mark_stage_failed("career-ops", "scan.mjs excedeu 900s e foi encerrado")
            return EXIT_FAIL
        if result.returncode != 0:
            _mark_stage_failed(
                "career-ops",
                f"scan.mjs saiu com código {result.returncode}; pipeline antigo NÃO foi importado",
            )
            return EXIT_FAIL
    if not pipeline.exists():
        _mark_stage_failed(
            "career-ops",
            f"pipeline não encontrado: {pipeline} (confira portals.yml no vendor)",
        )
        return EXIT_FAIL
    if args.skip_scan:
        age_hours = (
            datetime.now(timezone.utc).timestamp() - pipeline.stat().st_mtime
        ) / 3600
        if age_hours > 24:
            stale_note = (
                f"pipeline importado sem scan, gerado há {age_hours:.0f}h (dado velho)"
            )
    stats: dict = {}
    jobs = load_career_ops(pipeline, stats=stats)
    status = None
    extra = [stale_note] if stale_note else []
    if stale_note and jobs:
        status = "parcial"
    code = ingest_jobs(
        jobs,
        use_nim=args.use_nim,
        stage="career-ops",
        stats=stats,
        stage_status=status,
        extra_errors=extra,
    )
    print(f"career-ops vendor: {_vendor_version()}")
    return code


def run_audit(args) -> int:
    """Run the full audit, optionally collecting stage 1 first.

    With ``--collect`` this collects the mapped boards plus GitHub Issues,
    re-evaluates everything, and records the combined honest stage status
    before generating the note.

    Args:
        args: Parsed CLI namespace with ``collect`` and ``use_nim``.

    Returns:
        The process exit code.
    """
    code = EXIT_OK
    if args.collect:
        collect_args = argparse.Namespace(
            demo=False, use_nim=args.use_nim, reevaluate=False, reevaluate_only=False
        )
        code, counts, errors = run_collect(collect_args, mark_stage=False)
        sources = load_json(ROOT / "config" / "sources.json")
        gh_stats: dict = {}
        gh_jobs = collect_github_issues(sources, stats=gh_stats)
        gh_errors = list(gh_stats.get("errors", []))
        conn = connect()
        profile = load_json(ROOT / "config" / "profile.json")
        settings = load_json(ROOT / "config" / "settings.json")
        gh_new = sum(1 for job in gh_jobs if upsert_job(conn, job))
        evaluate_all(conn, profile, settings, use_nim=args.use_nim)
        all_errors = errors + gh_errors
        counts = {**counts, "github_issues": len(gh_jobs), "github_novas": gh_new}
        if code == EXIT_FAIL and not gh_jobs:
            status = "falhou"
        elif all_errors:
            status = "parcial"
            code = EXIT_PARTIAL if code == EXIT_OK else code
        else:
            status = "ok"
        write_report(
            conn,
            stage="script",
            stage_status=status,
            stage_counts=counts,
            stage_errors=all_errors,
            max_age_days=int(settings.get("max_job_age_days", 14)),
        )
        for err in gh_errors:
            print(f"ERRO GitHub: {err}")
    conn = connect()
    settings = load_json(ROOT / "config" / "settings.json")
    if args.use_nim and not args.collect:
        profile = load_json(ROOT / "config" / "profile.json")
        evaluate_all(conn, profile, settings, use_nim=True, nim_only_new=False)
    write_run_summary(
        conn,
        "audit" + (" --collect" if args.collect else ""),
        status={0: "ok", 2: "parcial"}.get(code, "falhou"),
        exit_code=code,
    )
    path = write_audit_report(
        conn, max_age_days=int(settings.get("max_job_age_days", 14))
    )
    main = [
        r
        for r in conn.execute("SELECT * FROM jobs ORDER BY score DESC").fetchall()
        if effective_decision(
            r, today_local(), int(settings.get("max_job_age_days", 14))
        )
        in MAIN_DECISIONS
    ][:10]
    main = [(r["score"], r["company"], r["title"], r["url"]) for r in main]
    print(f"\nFila principal ({len(main)} vagas no topo):")
    for score, company, title, url in main:
        print(f"- [{score}] {title} @ {company}: {url}")
    if not main:
        print("- Nenhuma vaga na fila principal.")
    print(f"\nAbra a nota do dia ({path}) e aplique manualmente, vaga por vaga.")
    return code


def run_maintenance(args) -> int:
    """Dispatch maintenance actions: dated backup or description pruning.

    Args:
        args: Parsed CLI namespace with ``action`` (``backup`` or
            ``prune``) and, for pruning, ``days``.

    Returns:
        The process exit code.
    """
    conn = connect()
    if args.action == "backup":
        backups = ROOT / "data" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        dest = backups / f"jobs-{datetime.now(LOCAL_TZ).date().isoformat()}.sqlite3"
        with __import__("sqlite3").connect(dest) as target:
            conn.backup(target)
        old = sorted(backups.glob("jobs-*.sqlite3"))[:-7]
        for f in old:
            f.unlink(missing_ok=True)
        print(f"Backup: {dest} (mantidos os 7 mais recentes)")
        append_log(f"maintenance backup -> {dest.name}")
        return EXIT_OK
    if args.action == "prune":
        days = int(args.days)
        cur = conn.execute(
            """UPDATE jobs SET description='' WHERE decision='discard'
               AND description != '' AND date(created_at) < date('now', ?)""",
            (f"-{days} days",),
        )
        conn.commit()
        conn.execute("VACUUM")
        print(
            f"Poda: descrições removidas de {cur.rowcount} vagas descartadas "
            f"com mais de {days} dias (dedupe/histórico preservados)."
        )
        append_log(f"maintenance prune days={days} rows={cur.rowcount}")
        return EXIT_OK
    return EXIT_FAIL


def run_doctor(args) -> int:
    """Check the environment without collecting anything.

    Exit 1 when a required item is missing; stage 3 (Node/vendor) items
    are reported as pending without failing the rest.

    Args:
        args: Parsed CLI namespace (unused beyond dispatch).

    Returns:
        ``EXIT_OK`` when every required check passes, else ``EXIT_FAIL``.
    """
    checks: list[tuple[str, bool, str, bool]] = []  # name, ok, detail, required
    checks.append(
        ("Python 3.11+", sys.version_info >= (3, 11), sys.version.split()[0], True)
    )
    checks.append(
        (
            "pdftotext (sync do currículo)",
            bool(shutil.which("pdftotext")),
            shutil.which("pdftotext") or "instale poppler-utils",
            False,
        )
    )
    configs = {}
    for rel in [
        "config/profile.json",
        "config/settings.json",
        "config/companies.json",
        "config/sources.json",
    ]:
        try:
            configs[rel] = load_json(ROOT / rel)
            checks.append((rel, True, "JSON válido", True))
        except Exception as exc:
            checks.append((rel, False, str(exc)[:120], True))
    profile = configs.get("config/profile.json") or {}
    resume = ROOT / profile.get("resume_path", "")
    checks.append(
        ("Currículo PDF", bool(profile) and resume.exists(), str(resume), True)
    )
    settings = configs.get("config/settings.json") or {}
    for key in ("audit_min_score", "review_min_score", "max_job_age_days"):
        checks.append(
            (f"settings.{key}", key in settings, str(settings.get(key)), True)
        )
    companies = configs.get("config/companies.json") or {}
    enabled = [c for c in companies.get("companies", []) if c.get("enabled", True)]
    bad_ats = [c for c in enabled if c.get("ats") not in SUPPORTED_ATS]
    checks.append(("Empresas mapeadas ativas", bool(enabled), str(len(enabled)), True))
    checks.append(
        (
            "ATS das empresas suportados",
            not bad_ats,
            ", ".join(f"{c.get('name')}:{c.get('ats')}" for c in bad_ats)
            or "todos suportados",
            True,
        )
    )
    node = shutil.which("node")
    node_version = ""
    if node:
        try:
            node_version = subprocess.run(
                [node, "--version"], capture_output=True, text=True, timeout=10
            ).stdout.strip()
        except Exception:
            node_version = "?"
    checks.append(
        (
            "Node 22.13+ (etapa career-ops)",
            bool(node),
            node_version or "não encontrado",
            False,
        )
    )
    checks.append(
        (
            "vendor/career-ops (etapa 3)",
            CAREER_OPS_DIR.exists(),
            f"versão {_vendor_version()}"
            if CAREER_OPS_DIR.exists()
            else "rode ./setup.sh",
            False,
        )
    )
    checks.append(
        (
            "portals.yml do career-ops",
            (CAREER_OPS_DIR / "portals.yml").exists(),
            "presente"
            if (CAREER_OPS_DIR / "portals.yml").exists()
            else "ausente no vendor",
            False,
        )
    )
    reports = ROOT / "reports"
    try:
        reports.mkdir(parents=True, exist_ok=True)
        probe = reports / ".doctor-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except Exception:
        writable = False
    checks.append(("reports/ gravável", writable, str(reports), True))
    placeholder = (
        not profile
        or "preencha" in str(profile.get("name", "")).lower()
        or profile.get("name") in ("", "Seu Nome")
    )
    checks.append(
        (
            "profile.json preenchido (não é o example)",
            not placeholder,
            "copie config/profile.example.json para config/profile.json e preencha"
            if placeholder
            else "preenchido",
            False,
        )
    )
    nim_url = str(settings.get("nim_base_url", ""))
    checks.append(
        (
            "nim_base_url https",
            nim_url.startswith("https://")
            or nim_url.startswith(("http://localhost", "http://127.0.0.1")),
            nim_url or "ausente",
            False,
        )
    )
    sources_cfg = configs.get("config/sources.json") or {}
    bad_repos = [
        s.get("repo")
        for s in sources_cfg.get("sources", [])
        if s.get("type") == "github_issues"
        and not re.fullmatch(r"[\w.-]+/[\w.-]+", str(s.get("repo", "")))
    ]
    checks.append(
        (
            "repos GitHub em formato owner/repo",
            not bad_repos,
            ", ".join(map(str, bad_repos)) or "ok",
            True,
        )
    )
    overrides = [
        k for k in os.environ if k.startswith("JOB_AGENT_") and k.endswith("_BASE")
    ]
    checks.append(
        (
            "Bases de API oficiais (sem override de teste)",
            not overrides,
            ", ".join(sorted(overrides)) + " ativo(s) — só para E2E/espelho"
            if overrides
            else "nenhum override ativo",
            False,
        )
    )
    checks.append(
        (
            "NVIDIA_API_KEY (opcional)",
            True,
            "definida"
            if os.environ.get("NVIDIA_API_KEY")
            else "não definida; sem ela roda só com regras",
            False,
        )
    )
    required_ok = True
    for name, passed, detail, required in checks:
        label = "OK  " if passed else ("FALTA" if required else "PENDENTE")
        print(f"{label} {name}: {detail}")
        if required:
            required_ok = required_ok and passed
    print(
        "\nAmbiente pronto."
        if required_ok
        else "\nCorrija os itens FALTA acima (obrigatórios)."
    )
    return EXIT_OK if required_ok else EXIT_FAIL


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch the selected subcommand.

    Mutating commands run under the round lock and are recorded in the run
    history; an interrupted previous round is flagged and recovered.

    Args:
        argv: Argument list without the program name; defaults to
            ``sys.argv[1:]``.

    Returns:
        The process exit code: 0 ok, 1 failure, 2 partial (ran with
        errors), 3 another round already running.
    """
    parser = argparse.ArgumentParser(prog="job-agent")
    sub = parser.add_subparsers(dest="cmd", required=True)

    doctor = sub.add_parser(
        "doctor", help="Confere ambiente, configs, currículo e dependências"
    )
    doctor.set_defaults(func=run_doctor, mutating=False)

    collect = sub.add_parser(
        "collect", help="Coleta empresas mapeadas, pontua e gera o report de auditoria"
    )
    collect.add_argument(
        "--demo", action="store_true", help="Usa vagas de exemplo (isolado)"
    )
    collect.add_argument(
        "--use-nim",
        action="store_true",
        help="Usa NVIDIA NIM nas vagas em revisão, se NVIDIA_API_KEY existir",
    )
    collect.add_argument(
        "--reevaluate", action="store_true", help="Reavalia também vagas já coletadas"
    )
    collect.set_defaults(func=lambda a: run_collect(a)[0], mutating=True)

    reev = sub.add_parser(
        "reevaluate", help="Reavalia vagas já coletadas sem buscar de novo"
    )
    reev.add_argument("--use-nim", action="store_true")
    reev.set_defaults(
        func=lambda a: run_collect(a)[0],
        demo=False,
        reevaluate=True,
        reevaluate_only=True,
        mutating=True,
    )
    report = sub.add_parser(
        "report", help="Regera o report de auditoria a partir do banco"
    )
    report.set_defaults(
        func=lambda a: (write_report(connect()), EXIT_OK)[1], mutating=True
    )

    companies = sub.add_parser(
        "companies", help="Gerencia a lista expansível de empresas-alvo"
    )
    csub = companies.add_subparsers(dest="action", required=True)
    csub.add_parser("list")
    add = csub.add_parser("add")
    add.add_argument("--name", required=True)
    add.add_argument(
        "--ats",
        required=True,
        help="greenhouse, lever, ashby, workable ou smartrecruiters",
    )
    add.add_argument("--slug", required=True)
    add.add_argument("--tags", default="")
    add.add_argument("--priority", type=int, default=3, help="1=alta, 3=média, 5=baixa")
    add.add_argument("--careers-url", default="")
    add.add_argument("--notes", default="")
    for action in ["enable", "disable", "remove"]:
        p = csub.add_parser(action)
        p.add_argument("--ats", required=True)
        p.add_argument("--slug", required=True)
    imp = csub.add_parser("import-csv")
    imp.add_argument("file")
    csub.add_parser("validate")
    companies.set_defaults(func=run_companies, mutating=True)

    discover = sub.add_parser(
        "discover",
        help="Descoberta fora das empresas mapeadas: GitHub issues e importação do browser",
    )
    dsub = discover.add_subparsers(dest="action", required=True)
    dsub.add_parser(
        "plan", help="Mostra fontes e queries para o Hermes buscar no browser"
    )
    gh = dsub.add_parser(
        "github", help="Coleta issues recentes dos repositórios de vagas configurados"
    )
    gh.add_argument("--use-nim", action="store_true")
    impj = dsub.add_parser(
        "import",
        help="Importa vagas extraídas pelo Hermes no browser (.json, .jsonl ou .csv)",
    )
    impj.add_argument("file")
    impj.add_argument("--use-nim", action="store_true")
    co = dsub.add_parser(
        "career-ops",
        help="Importa saída do career-ops (arquivo ou pasta) para a mesma fila",
    )
    co.add_argument("path")
    co.add_argument("--use-nim", action="store_true")
    cos = dsub.add_parser(
        "career-ops-scan",
        help="Roda o scan do career-ops (vendor/) e atualiza a nota do dia",
    )
    cos.add_argument(
        "--skip-scan",
        action="store_true",
        help="Só importa data/pipeline.md, sem rodar o scan",
    )
    cos.add_argument("--use-nim", action="store_true")
    em = dsub.add_parser(
        "email", help="Importa alertas de vaga de arquivo .eml, .mbox, .html ou .txt"
    )
    em.add_argument("file")
    em.add_argument("--use-nim", action="store_true")
    discover.set_defaults(func=run_discover, mutating=True)

    prof = sub.add_parser(
        "profile", help="Sincroniza critérios de avaliação a partir do currículo"
    )
    psub = prof.add_subparsers(dest="action", required=True)
    sync = psub.add_parser(
        "sync", help="Lê o currículo e atualiza skills/pesos/bloqueios"
    )
    sync.add_argument("--force", action="store_true")
    prof.set_defaults(
        func=lambda a: (print(sync_profile_from_resume(force=a.force)), EXIT_OK)[1],
        mutating=True,
    )

    audit = sub.add_parser(
        "audit",
        help="Gera o report de auditoria (entregável central); aplicação é manual",
    )
    audit.add_argument(
        "--collect",
        action="store_true",
        help="Antes do report: coleta empresas mapeadas + GitHub Issues",
    )
    audit.add_argument(
        "--use-nim",
        action="store_true",
        help="Usa NVIDIA NIM nas vagas em revisão (com --collect)",
    )
    audit.set_defaults(func=run_audit, mutating=True)

    maint = sub.add_parser(
        "maintenance", help="Backup datado do banco e poda de descrições antigas"
    )
    msub = maint.add_subparsers(dest="action", required=True)
    msub.add_parser("backup")
    prune = msub.add_parser("prune")
    prune.add_argument("--days", type=int, default=90)
    maint.set_defaults(func=run_maintenance, mutating=True)

    load_env_file()  # local .env (M2), without overriding the environment
    args = parser.parse_args(argv)
    try:
        if getattr(args, "mutating", False):
            with round_lock():
                conn = connect()
                interrupted = conn.execute(
                    "SELECT COUNT(*) FROM runs WHERE status='running'"
                ).fetchone()[0]
                if interrupted:
                    append_log(
                        f"AVISO: {interrupted} rodada(s) anterior(es) não terminaram "
                        "(status running) — estado recuperado nesta rodada"
                    )
                    conn.execute(
                        "UPDATE runs SET status='interrupted' WHERE status='running'"
                    )
                    conn.commit()
                run_id = record_run(conn, args.cmd, "running")
                try:
                    code = int(args.func(args) or 0)
                except Exception:
                    finish_run(conn, run_id, "falhou", EXIT_FAIL, "exceção não tratada")
                    append_log(f"{args.cmd} FALHOU com exceção")
                    raise
                finish_run(
                    conn, run_id, {0: "ok", 2: "parcial"}.get(code, "falhou"), code
                )
                return code
        return int(args.func(args) or 0)
    except RuntimeError as exc:
        print(f"ERRO: {exc}")
        return EXIT_LOCKED
    except FileNotFoundError as exc:
        print(f"ERRO: arquivo não encontrado: {exc.filename or exc}")
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
