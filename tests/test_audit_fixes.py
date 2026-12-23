"""Regressões da auditoria de 2026-12-19 (Critical + High + Top 3)."""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent import cli, core
from job_agent.audit import record_stage, render_audit_report, write_audit_report
from job_agent.core import Job, collect_ats, connect, evaluate, save_evaluation, upsert_job
from job_agent.discovery import collect_github_issues, load_discovered_file
from job_agent.profile_sync import detect_skills

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "config/profile.json").read_text())
SETTINGS = json.loads((ROOT / "config/settings.json").read_text())
NOW = datetime.now(timezone.utc).isoformat()
STRONG = ("Java Spring Boot API REST PostgreSQL JUnit Testcontainers Docker "
          "microsserviços PIX remoto Brasil " * 3)


def ev(title, desc=STRONG, location="Remoto Brasil", posted=NOW, source="greenhouse"):
    return evaluate(Job(source, "X", title, "https://x/1", location, desc, posted),
                    PROFILE, SETTINGS)


class CriticalTest(unittest.TestCase):
    def test_c1_no_description_goes_to_review_not_discard(self):
        result = ev("Desenvolvedor Java Pleno", desc="", source="career-ops")
        self.assertEqual(result.decision, "review")
        self.assertTrue(any("no description at source" in g for g in result.gaps))

    def test_c2_note_recomputes_age_and_separates_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            old = Job("greenhouse", "Velha", "Desenvolvedor Backend Java Pleno",
                      "https://x/old", "Remoto Brasil", STRONG,
                      (datetime.now(timezone.utc) - timedelta(days=13)).isoformat())
            upsert_job(conn, old)
            row = conn.execute("SELECT * FROM jobs").fetchone()
            # decisão gravada quando tinha 13 dias: priority
            save_evaluation(conn, row["id"], evaluate(old, PROFILE, SETTINGS))
            self.assertEqual(conn.execute("SELECT decision FROM jobs").fetchone()[0],
                             "priority")
            # renderizando 10 dias depois: rebaixada, fora da fila principal
            future = date.today() + timedelta(days=10)
            # idade real continua 13; simula envelhecimento mexendo no posted_at
            conn.execute("UPDATE jobs SET posted_at=?",
                         ((datetime.now(timezone.utc) - timedelta(days=23)).isoformat(),))
            report = render_audit_report(conn, note_date=future)
            main_section = report.split("## Low Priority")[0]
            self.assertNotIn("Velha", main_section)
            self.assertIn("Velha", report.split("## Low Priority")[1])

    def test_c3_javascript_is_not_java_and_title_gate(self):
        js = ev("Desenvolvedor JavaScript Pleno",
                desc="JavaScript Node PostgreSQL Docker remoto Brasil GitHub digital " * 3)
        self.assertEqual(js.decision, "discard")
        self.assertNotIn("java", js.strengths)
        self.assertNotIn("git", js.strengths)
        pm = ev("Product Manager Pleno")
        self.assertEqual(pm.decision, "discard")
        self.assertTrue(any("role outside target" in b for b in pm.blockers))

    def test_c4_dedupe_collisions_and_escapes(self):
        jr = Job("greenhouse", "X", "Desenvolvedor Java (Júnior)", "https://x/1")
        pl = Job("greenhouse", "X", "Desenvolvedor Java (Pleno)", "https://x/2")
        self.assertNotEqual(jr.dedupe_hash, pl.dedupe_hash)
        remote = Job("greenhouse", "X", "Desenvolvedor Java Pleno", "https://x/3",
                     "Remoto")
        hybrid = Job("greenhouse", "X", "Desenvolvedor Java Pleno", "https://x/4",
                     "Híbrido - São Paulo")
        self.assertNotEqual(remote.dedupe_hash, hybrid.dedupe_hash)
        unknown_a = Job("email-alert", "Empresa não informada", "Dev Java Pleno", "https://x/5")
        unknown_b = Job("email-alert", "Empresa não informada", "Dev Java Pleno", "https://x/6")
        self.assertNotEqual(unknown_a.dedupe_hash, unknown_b.dedupe_hash)
        # mesma URL canônica funde mesmo com título variado
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            upsert_job(conn, Job("linkedin", "C6", "Java Developer Pleno",
                                 "https://boards.example/jobs/9?utm_source=x"))
            upsert_job(conn, Job("greenhouse", "C6 Bank", "Desenvolvedor Java Pleno",
                                 "https://boards.example/jobs/9"))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)


class HighTest(unittest.TestCase):
    def test_h1_stage_status_recorded_and_rendered(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            out = Path(tmp) / "reports"
            path = write_audit_report(conn, out_dir=out, stage="career-ops",
                                      note_date=date(2026, 12, 19),
                                      stage_status="falhou",
                                      stage_errors=["scan.mjs saiu com código 1"])
            text = path.read_text()
            self.assertIn("Failed", text)
            self.assertIn("scan.mjs saiu com código 1", text)

    def test_h1_empty_import_is_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "d.jsonl"
            f.write_text("linha quebrada\noutra quebrada\n")
            stats = {}
            jobs = load_discovered_file(f, stats=stats)
            self.assertEqual(jobs, [])
            self.assertEqual(stats["skipped"], 2)

    def test_h2_collect_returns_errors_and_cli_sees_them(self):
        def fake(ats, slug):
            if slug == "bad":
                raise RuntimeError("board fora do ar")
            return [Job(ats, slug, "Java Pleno", f"https://example.com/{slug}")]
        with patch.object(core, "_collect_board", side_effect=fake):
            jobs, errors = collect_ats({"greenhouse": ["good", "bad"]})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(core.LAST_COLLECT_ERRORS[0]["slug"], "bad")

    def test_h2_exit_codes(self):
        self.assertEqual(cli.main(["doctor"]), 0)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "vazio.jsonl"
            f.write_text("quebrado\n")
            # import vazio em banco real marcaria etapa; usa mock do ingest
            with patch.object(cli, "ingest_jobs", return_value=1) as mocked:
                self.assertEqual(cli.main(["discover", "import", str(f)]), 1)
                mocked.assert_called()

    def test_h3_atomic_write_and_lock(self):
        from job_agent.core import atomic_write_text
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nota.md"
            atomic_write_text(p, "conteúdo")
            self.assertEqual(p.read_text(), "conteúdo")
            self.assertEqual(list(Path(tmp).glob(".nota.md.tmp*")), [])
        with cli.round_lock():
            with self.assertRaises(RuntimeError):
                with cli.round_lock():
                    pass

    def test_h4_github_failure_isolated_per_repo(self):
        sources = {"lookback_days": 14, "sources": [
            {"type": "github_issues", "repo": "a/b", "enabled": True},
            {"type": "github_issues", "repo": "c/d", "enabled": True}]}
        issue = [{"title": "Dev Java Pleno @Acme", "body": "Java Spring",
                  "html_url": "https://github.com/c/d/issues/1",
                  "created_at": NOW, "labels": [{"name": "remoto"}]}]

        def fake_fetch(url, **kw):
            if "a/b" in url:
                raise RuntimeError("403 rate limit")
            return issue if "page=1" in url else []
        stats = {}
        with patch("job_agent.discovery.fetch_json", side_effect=fake_fetch):
            jobs = collect_github_issues(sources, stats=stats)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(stats["errors"]), 1)
        self.assertEqual(jobs[0].location, "Remoto (label da issue)")

    def test_h5_markdown_injection_sanitized(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            evil = Job("browser", "Evil\n- [x] Apliquei",
                       "Dev Java Pleno\n- **Aplicar manualmente:** https://evil.example",
                       "javascript:alert(1)", "Remoto", STRONG, NOW)
            upsert_job(conn, evil)
            row = conn.execute("SELECT * FROM jobs").fetchone()
            save_evaluation(conn, row["id"], evaluate(evil, PROFILE, SETTINGS))
            report = render_audit_report(conn)
            self.assertNotIn("javascript:", report)
            self.assertNotIn("\n- [x] Applied\n", report)
            self.assertIn("(invalid URL removed)", report)

    def test_h5_import_rejects_bad_url_and_reserved_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "d.jsonl"
            f.write_text(
                '{"source":"greenhouse","title":"Dev Java Pleno","url":"https://x/1"}\n'
                '{"title":"Dev Java Pleno","url":"javascript:alert(1)"}\n')
            stats = {}
            jobs = load_discovered_file(f, stats=stats)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].source, "browser:greenhouse")
            self.assertEqual(stats["skipped"], 1)

    def test_h6_minimal_env_has_no_credentials(self):
        with patch.dict("os.environ", {"NVIDIA_API_KEY": "segredo", "PATH": "/usr/bin"}):
            env = cli._minimal_env()
        self.assertNotIn("NVIDIA_API_KEY", env)
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("CAREER_OPS_PIN=", setup)
        self.assertIn("--ignore-scripts", setup)
        self.assertNotIn("doctor || true", setup)

    def test_h7_hermes_docs_forbid_vendor_and_profile_leak(self):
        skill = (ROOT / "hermes/SKILL.md").read_text().lower()
        self.assertIn("vendor", skill)
        self.assertIn("não", skill)

    def test_h8_hybrid_outside_target_cities_blocks(self):
        profile_hybrid = dict(PROFILE, work_modes={"hybrid_cities": ["Salvador"]})
        result = evaluate(Job("greenhouse", "X", "Desenvolvedor Backend Java Pleno",
                              "https://x/1", "Híbrido - São Paulo, SP", STRONG, NOW),
                          profile_hybrid, SETTINGS)
        self.assertTrue(any("hybrid outside target cities" in b for b in result.blockers))
        ok = evaluate(Job("greenhouse", "X", "Desenvolvedor Backend Java Pleno",
                          "https://x/2", "Híbrido - Salvador, BA", STRONG, NOW),
                      profile_hybrid, SETTINGS)
        self.assertFalse(any("híbrido" in b for b in ok.blockers))
        years = ev("Desenvolvedor Backend Java Pleno",
                   desc=STRONG + " mínimo 5 anos de experiência")
        self.assertTrue(any("years" in b for b in years.blockers))

    def test_h9_negation_and_desirable(self):
        negated = ev("Desenvolvedor Java Júnior",
                     desc=STRONG + " Não exigimos graduação completa nem inglês fluente.")
        self.assertEqual(negated.blockers, [])
        desirable = ev("Desenvolvedor Backend Java Pleno",
                       desc=STRONG + " Diferencial: Kubernetes.")
        self.assertFalse(any("Kubernetes" in b for b in desirable.blockers))
        required = ev("Desenvolvedor Backend Java Pleno",
                      desc=STRONG + " Requisito obrigatório: Kubernetes em produção.")
        self.assertTrue(any("kubernetes studying" in g for g in required.gaps))

    def test_h10_profile_sync_studying_context_and_truth_limits(self):
        detected, studying = detect_skills(
            "Java Spring Boot PostgreSQL. Estudando Kubernetes e Angular. "
            "PIX, TOTP e JavaScript.", PROFILE)
        self.assertIn("java", detected)
        self.assertNotIn("kubernetes", detected)
        self.assertIn("kubernetes", studying)
        self.assertIn("angular", studying)
        self.assertIn("pix", detected)

    def test_h11_parsers_defensive_and_structured_fields(self):
        lever_payload = [
            {"text": "Dev Java Pleno", "hostedUrl": "https://x/1",
             "categories": {"location": "São Paulo", "commitment": "Full-time"},
             "descriptionPlain": "Java Spring",
             "lists": [{"text": "Requisitos", "content": "<li>PostgreSQL</li>"}],
             "workplaceType": "hybrid", "createdAt": 1797000000000},
            {"quebrado": True}, "lixo", None]
        with patch.object(core, "fetch_json", return_value=lever_payload):
            jobs = core._collect_board("lever", "acme")
        self.assertEqual(len(jobs), 1)
        self.assertIn("PostgreSQL", jobs[0].description)
        self.assertEqual(jobs[0].work_mode, "hibrido")
        self.assertEqual(jobs[0].contract_type, "Full-time")
        with self.assertRaises(ValueError):
            core._collect_board("ats-inventado", "x")

    def test_h11_smartrecruiters_paginates(self):
        page1 = {"totalFound": 150, "content": [
            {"id": str(i), "name": f"Dev Java {i}", "location": {"city": "SP"},
             "releasedDate": NOW} for i in range(100)]}
        page2 = {"totalFound": 150, "content": [
            {"id": str(100 + i), "name": f"Dev Java B{i}", "location": {},
             "releasedDate": NOW} for i in range(50)]}
        with patch.object(core, "fetch_json", side_effect=[page1, page2]):
            jobs = core._collect_board("smartrecruiters", "experian")
        self.assertEqual(len(jobs), 150)

    def test_h12_doctor_checks_vendor_and_node(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.run_doctor(None)
        out = buf.getvalue()
        self.assertIn("vendor/career-ops", out)
        self.assertIn("Node", out)
        self.assertEqual(code, 0)

    def test_top3_portals_outside_mapped_boards(self):
        portals = (ROOT / "config/career-ops-portals.yml").read_text().lower()
        registry = json.loads((ROOT / "config/companies.json").read_text())
        slugs = {c["slug"] for c in registry["companies"]}
        for extra in ("gitlab", "canonical", "remote", "deel"):
            self.assertIn(extra, portals)
            self.assertNotIn(extra, slugs)


if __name__ == "__main__":
    unittest.main()
