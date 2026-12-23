"""Local end-to-end audit check (no network, no browser).

Exercises the full path against a temporary database: imported discovery,
cross-source dedupe, evaluation, and the generated audit report. No
application is ever submitted; the deliverable is the report.

Usage: PYTHONPATH=src python3 scripts/e2e_local.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from job_agent.audit import render_audit_report
from job_agent.core import ROOT, Job, connect, evaluate, save_evaluation, upsert_job

_profile_path = ROOT / "config/profile.json"
if not _profile_path.exists():  # the distribution zip carries no personal data (M7)
    _profile_path = ROOT / "config/profile.example.json"
profile = json.loads(_profile_path.read_text(encoding="utf-8"))
settings = json.loads((ROOT / "config/settings.json").read_text(encoding="utf-8"))
now = datetime.now(timezone.utc)
old = (now - timedelta(days=20)).isoformat()

jobs = [
    Job("greenhouse", "Empresa Boa", "Desenvolvedor Backend Java Pleno",
        "https://example.com/vagas/1", "Remoto - Brasil",
        "Java 21, Spring Boot, APIs REST, PostgreSQL, JUnit, Testcontainers, Docker, microsserviços e PIX.",
        now.isoformat()),
    # same job from another source: dedupe must keep only one
    Job("linkedin", "Empresa Boa S.A.", "Desenvolvedor Backend Java Pleno (Remoto)",
        "https://example.com/post/xyz", "Remoto", "Java Spring Boot", now.isoformat()),
    Job("greenhouse", "Empresa Antiga", "Desenvolvedor Backend Java Pleno",
        "https://example.com/vagas/2", "Remoto - Brasil",
        "Java, Spring Boot, APIs REST, PostgreSQL, JUnit, Docker, microsserviços e PIX.", old),
    Job("demo", "Outra", "Analista de Suporte", "https://example.com/vagas/3",
        "Presencial", "Suporte a usuários.", now.isoformat()),
]

with tempfile.TemporaryDirectory() as tmp:
    conn = connect(Path(tmp) / "e2e.sqlite3")
    for job in jobs:
        upsert_job(conn, job)
    for row in conn.execute("SELECT * FROM jobs").fetchall():
        job = Job(row["source"], row["company"], row["title"], row["url"],
                  row["location"] or "", row["description"] or "", row["posted_at"] or "")
        save_evaluation(conn, row["id"], evaluate(job, profile, settings))
    report = render_audit_report(conn)
    total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

assert total == 3, f"dedupe falhou: {total} vagas"
assert "## High Priority" in report and "Empresa Boa" in report
low = report.split("## Low Priority")[1].split("## Discarded Jobs")[0]
assert "Empresa Antiga" in low  # >14 days demotes to Low Priority
assert "\nhttps://example.com/vagas/1\n" in report  # bare URL
print(report)
print("E2E audit local OK: descoberta, dedupe, avaliação e report.")
