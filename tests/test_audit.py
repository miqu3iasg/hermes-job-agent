import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.audit import render_audit_report, write_audit_report
from job_agent.core import Job, connect, evaluate, save_evaluation, upsert_job

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "config/profile.json").read_text())
SETTINGS = json.loads((ROOT / "config/settings.json").read_text())


class AuditReportTest(unittest.TestCase):
    def _conn_with_jobs(self, tmp):
        conn = connect(Path(tmp) / "t.sqlite3")
        now = datetime.now(timezone.utc)
        jobs = [
            Job("greenhouse", "Empresa Boa", "Desenvolvedor Backend Java Pleno",
                "https://example.com/1", "Remoto - Brasil",
                "Java Spring Boot API REST PostgreSQL JUnit Testcontainers Docker microsserviços PIX",
                now.isoformat()),
            Job("greenhouse", "Empresa Antiga", "Desenvolvedor Backend Java Pleno",
                "https://example.com/2", "Remoto - Brasil",
                "Java Spring Boot API REST PostgreSQL JUnit Docker microsserviços PIX",
                (now - timedelta(days=20)).isoformat()),
            Job("demo", "Outra", "Analista de Suporte", "https://example.com/3",
                "", "Suporte a usuários", now.isoformat()),
        ]
        for job in jobs:
            upsert_job(conn, job)
        for row in conn.execute("SELECT * FROM jobs").fetchall():
            job = Job(row["source"], row["company"], row["title"], row["url"],
                      row["location"] or "", row["description"] or "", row["posted_at"] or "")
            save_evaluation(conn, row["id"], evaluate(job, PROFILE, SETTINGS))
        return conn

    def test_report_sections_and_manual_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = render_audit_report(self._conn_with_jobs(tmp))
        self.assertIn("High Priority", report)
        self.assertIn("Empresa Boa", report)
        self.assertIn("https://example.com/1", report)
        self.assertIn("Empresa Antiga", report)
        self.assertIn("## Discarded Jobs", report)
        self.assertIn("**1**", report)

    def test_write_audit_report_files(self):
        from datetime import date
        with tempfile.TemporaryDirectory() as tmp:
            conn = self._conn_with_jobs(tmp)
            path = write_audit_report(conn, out_dir=Path(tmp) / "reports",
                                      stage="script", note_date=date(2026, 12, 19))
            self.assertEqual(path.name, "2026-12-19.md")
            self.assertTrue(path.exists())
            self.assertTrue((Path(tmp) / "reports" / "auditoria-vagas.md").exists())
            text = path.read_text()
            self.assertIn("Script", text)
            self.assertIn("Last Updated:", text)
            self.assertIn("Career Ops", text)
            self.assertIn("Pending", text)

    def test_dated_note_incremental_preserves_marks(self):
        from datetime import date
        with tempfile.TemporaryDirectory() as tmp:
            conn = self._conn_with_jobs(tmp)
            out = Path(tmp) / "reports"
            path = write_audit_report(conn, out_dir=out, stage="script",
                                      note_date=date(2026, 12, 19))
            marked = path.read_text().replace(
                "- [ ] Applied", "- [x] Applied", 1)
            path.write_text(marked)
            # etapa seguinte no mesmo dia: mesma nota, marca preservada
            path2 = write_audit_report(conn, out_dir=out, stage="hermes",
                                       note_date=date(2026, 12, 19))
            self.assertEqual(path, path2)
            text = path2.read_text()
            self.assertIn("- [x] Applied", text)
            self.assertEqual(text.count("Empresa Boa"), 1)

    def test_no_apply_command_or_module(self):
        self.assertFalse((ROOT / "src/job_agent/applier.py").exists())
        cli = (ROOT / "src/job_agent/cli.py").read_text()
        self.assertNotIn("run_apply", cli)
        self.assertNotIn("playwright", cli.lower())


if __name__ == "__main__":
    unittest.main()
