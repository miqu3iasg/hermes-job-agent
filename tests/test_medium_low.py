"""Regressões Medium/Low da auditoria de 19/12/2026 (M1-M16, L1-L6)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from job_agent import core
from job_agent.audit import write_audit_report
from job_agent.companies import enabled_by_ats, new_company
from job_agent.core import Job, connect, evaluate, job_age_days, save_evaluation, upsert_job
from job_agent.discovery import load_discovered_file, parse_posted_at
from job_agent.integrations import load_career_ops, load_email_alerts
from job_agent.nim import NimClient

PROFILE = {
    "target_titles": ["desenvolvedor backend", "desenvolvedor java"],
    "scoring_skills": {"java": 25, "spring boot": 15, "postgresql": 8, "sql": 5,
                       "pix": 6, "jwt": 4, "oauth2": 4, "mtls": 4, "outbox": 3,
                       "opentelemetry": 4, "prometheus": 4, "docker": 5, "junit": 6},
    "skills_studying": ["kubernetes"],
    "work_modes": {"hybrid_cities": ["Salvador"]},
    "salary_expectation_brl_month": {"junior": {"clt": 5000}},
}
SETTINGS = {"audit_min_score": 60, "review_min_score": 55, "max_job_age_days": 14}
NOW = datetime.now(timezone.utc).isoformat()
DESC = "Java 21, Spring Boot, APIs REST, PostgreSQL, JUnit, Docker, microsserviços."


def job(title="Desenvolvedor Backend Java Pleno", desc=DESC, **kw):
    return Job(kw.pop("source", "greenhouse"), kw.pop("company", "Empresa"),
               title, kw.pop("url", "https://example.com/1"),
               kw.pop("location", "Remoto - Brasil"), desc,
               kw.pop("posted_at", NOW), **kw)


class TestM1MarksInDb(unittest.TestCase):
    def test_mark_in_copy_survives_url_promotion_and_discard_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reports"
            conn = connect(Path(tmp) / "db.sqlite3")
            j = job(source="linkedin", url="https://example.com/post")
            upsert_job(conn, j)
            save_evaluation(conn, 1, evaluate(j, PROFILE, SETTINGS))
            note = write_audit_report(conn, out_dir=out)
            # Marca na CÓPIA fila.md, não na nota datada
            fila = out / "fila.md"
            fila.write_text(fila.read_text().replace(
                "- [ ] Applied", "- [x] Applied"), encoding="utf-8")
            # URL promovida para ATS + vaga vira discard e volta
            upsert_job(conn, job(source="greenhouse", url="https://example.com/ats"))
            conn.execute("UPDATE jobs SET decision='discard'")
            conn.commit()
            write_audit_report(conn, out_dir=out)
            conn.execute("UPDATE jobs SET decision='priority'")
            conn.commit()
            content = write_audit_report(conn, out_dir=out).read_text()
            self.assertIn("- [x] Applied", content)
            self.assertIn("https://example.com/ats", content)


class TestM2Env(unittest.TestCase):
    def test_dotenv_loaded_without_overriding(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("# comentário\nexport FOO_TESTE=bar\nJA_EXISTE=novo\n",
                           encoding="utf-8")
            with mock.patch.dict(os.environ, {"JA_EXISTE": "original"}, clear=False):
                os.environ.pop("FOO_TESTE", None)
                self.assertEqual(core.load_env_file(env), 1)
                self.assertEqual(os.environ["FOO_TESTE"], "bar")
                self.assertEqual(os.environ["JA_EXISTE"], "original")
                del os.environ["FOO_TESTE"]


class TestM3Nim(unittest.TestCase):
    def test_cap_retry_and_status(self):
        with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "x"}):
            nim = NimClient("https://api.example.com/v1", "fast", "strong",
                            max_calls=1)
            ok = mock.Mock()
            ok.read.return_value = json.dumps(
                {"choices": [{"message": {"content": "opinião"}}]}).encode()
            ok.__enter__ = mock.Mock(return_value=ok)
            ok.__exit__ = mock.Mock(return_value=False)
            with mock.patch("job_agent.nim.urllib.request.urlopen", return_value=ok) as call:
                self.assertEqual(nim.review_ambiguous("perfil", "vaga", "desc"), "opinião")
                payload = json.loads(call.call_args[0][0].data)
                self.assertEqual(payload["model"], "fast")  # modelo rápido
                self.assertIsNone(nim.review_ambiguous("p", "v", "d"))  # teto
            self.assertIn("ok", nim.status)

    def test_http_base_url_disables_key(self):
        with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "x"}):
            nim = NimClient("http://evil.example.com/v1", "f", "s")
            self.assertFalse(nim.enabled)
            self.assertIn("https", nim.status)


class TestM4StaleCache(unittest.TestCase):
    def test_stale_if_error_marks_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            url = "https://boards.example.com/jobs"
            import hashlib
            f = cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")
            f.write_text('{"jobs": []}', encoding="utf-8")
            old = datetime.now().timestamp() - 7200
            os.utime(f, (old, old))
            core.STALE_CACHE_WARNINGS.clear()
            with mock.patch.object(core, "CACHE_DIR", cache), \
                 mock.patch("job_agent.core.urllib.request.urlopen",
                            side_effect=OSError("rede caiu")), \
                 mock.patch("job_agent.core.time.sleep", return_value=None):
                data = core.fetch_json(url, retries=0)
            self.assertEqual(data, {"jobs": []})
            self.assertTrue(any("cache velho" in w for w in core.STALE_CACHE_WARNINGS))


class TestM6RunsLog(unittest.TestCase):
    def test_record_and_finish_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "db.sqlite3")
            rid = core.record_run(conn, "audit", "running")
            core.finish_run(conn, rid, "parcial", 2, "github rate-limit")
            row = conn.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
            self.assertEqual(row["status"], "parcial")
            self.assertEqual(row["exit_code"], "2")
            self.assertIsNotNone(row["finished_at"])


class TestM10M15Imports(unittest.TestCase):
    def test_parse_posted_at_ptbr(self):
        now = datetime(2026, 12, 19, tzinfo=timezone.utc)
        self.assertEqual(parse_posted_at("19/12/2026", now), "2026-12-19")
        self.assertEqual(parse_posted_at("há 3 dias", now), "2026-12-16")
        self.assertEqual(parse_posted_at("ontem", now), "2026-12-18")
        self.assertEqual(parse_posted_at("semana passada", now), "")

    def test_csv_excel_br_semicolon_latin1(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "vagas.csv"
            f.write_bytes("title;company;url;posted_at\n"
                          "Desenvolvedor Java Pleno;Açaí Tech;https://example.com/9;há 2 dias\n"
                          .encode("latin-1"))
            stats = {}
            jobs = load_discovered_file(f, stats=stats)
            self.assertEqual(len(jobs), 1)
            self.assertTrue(jobs[0].posted_at)
            self.assertEqual(stats["skipped"], 0)

    def test_import_size_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "big.jsonl"
            f.write_bytes(b"x" * 10_000_001)
            with self.assertRaises(ValueError):
                load_discovered_file(f)

    def test_career_ops_csv_semicolon(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "out.csv"
            f.write_text("title;company;url\nDev Java Pleno;Empresa;https://example.com/2\n",
                         encoding="utf-8")
            self.assertEqual(len(load_career_ops(f)), 1)

    def test_email_malformed_part_does_not_kill_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "alertas.html"
            f.write_text('<a href="https://example.com/job/1">Desenvolvedor Java Pleno</a>',
                         encoding="utf-8")
            jobs = load_email_alerts(f)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].posted_at, "")  # data do alerta != data da vaga


class TestM11Seniority(unittest.TestCase):
    def test_intern_with_java_discarded(self):
        ev = evaluate(job(title="Estagiário Java"), PROFILE, SETTINGS)
        self.assertEqual(ev.decision, "discard")

    def test_leadership_in_description_is_gap(self):
        ev = evaluate(job(desc=DESC + " Você vai liderar a squad de pagamentos."),
                      PROFILE, SETTINGS)
        self.assertTrue(any("technical leadership" in g for g in ev.gaps))

    def test_midia_does_not_gain_mid_bonus(self):
        ev = evaluate(job(title="Desenvolvedor Java Mídia", desc="Java."),
                      PROFILE, SETTINGS)
        self.assertNotIn("senioridade compatível", ev.strengths)


class TestM12Subscores(unittest.TestCase):
    def test_peripheral_boilerplate_capped(self):
        desc = "Pix, JWT, OAuth2, mTLS, outbox, OpenTelemetry, Prometheus."
        ev = evaluate(job(desc=desc), PROFILE, SETTINGS)
        self.assertIn("subscores", ev.rationale)
        self.assertNotEqual(ev.decision, "priority")  # núcleo <40 nunca prioriza

    def test_old_with_blocker_visible(self):
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        ev = evaluate(job(desc=DESC + " Graduação completa obrigatória.", posted_at=old),
                      PROFILE, SETTINGS)
        self.assertEqual(ev.decision, "manual_old")
        self.assertTrue(any("old AND with blocker" in g for g in ev.gaps))


class TestL3Dates(unittest.TestCase):
    def test_future_date_unknown_age(self):
        future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        self.assertIsNone(job_age_days(future))

    def test_age_boundary_injectable_clock(self):
        posted = "2026-12-05T12:00:00+00:00"
        now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        self.assertEqual(job_age_days(posted, now=now), 14)
        self.assertEqual(job_age_days(posted, now=now + timedelta(days=1)), 15)


class TestL5ConfigValidation(unittest.TestCase):
    def test_bad_slug_rejected(self):
        with self.assertRaises(ValueError):
            new_company("X", "greenhouse", "../etc/passwd")

    def test_priority_orders_collection(self):
        registry = {"companies": [
            {"name": "B", "ats": "greenhouse", "slug": "b", "enabled": True, "priority": 3},
            {"name": "A", "ats": "greenhouse", "slug": "a", "enabled": True, "priority": 1},
        ]}
        self.assertEqual(enabled_by_ats(registry)["greenhouse"], ["a", "b"])


class TestM16CliE2E(unittest.TestCase):
    def test_cli_audit_via_temp_root(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "config").mkdir()
            (tmp / "assets").mkdir()
            profile = dict(PROFILE, name="Teste", resume_path="assets/cv.pdf",
                           summary="Backend Java.")
            (tmp / "config" / "profile.json").write_text(json.dumps(profile))
            (tmp / "config" / "settings.json").write_text(json.dumps(SETTINGS))
            (tmp / "config" / "companies.json").write_text('{"version":2,"companies":[]}')
            (tmp / "config" / "sources.json").write_text('{"sources":[],"google_queries":[]}')
            (tmp / "assets" / "cv.pdf").write_bytes(b"%PDF-fake")
            discovered = tmp / "discovered.jsonl"
            discovered.write_text(json.dumps({
                "source": "remotar", "company": "Empresa Boa",
                "title": "Desenvolvedor Backend Java Pleno",
                "url": "https://example.com/vaga", "location": "Remoto - Brasil",
                "description": DESC, "posted_at": "há 1 dia"}) + "\n")
            env = {**os.environ, "JOB_AGENT_ROOT": str(tmp),
                   "PYTHONPATH": str(root / "src")}
            result = subprocess.run(
                [sys.executable, "-m", "job_agent.cli", "discover", "import",
                 str(discovered)], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            notes = list((tmp / "reports").glob("20*.md"))
            self.assertEqual(len(notes), 1)
            self.assertIn("Empresa Boa", notes[0].read_text())
            self.assertTrue(list((tmp / "data" / "archive").glob("discovered-*.jsonl")))
            self.assertTrue((tmp / "data" / "audit.log").exists())


if __name__ == "__main__":
    unittest.main()
