import json, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.core import Job, connect, upsert_job, evaluate
from job_agent.discovery import load_discovered_file, _recent
from job_agent.integrations import load_career_ops, _iso_email_date

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "config/profile.json").read_text())

class BugRegressionTest(unittest.TestCase):
    def test_career_ops_pipeline_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "pipeline.md"
            f.write_text("# Pipeline\n\n## Pending\n\n"
                         "- [ ] https://boards.example/1 | C6 Bank | Desenvolvedor Java Pleno\n"
                         "- [x] https://boards.example/2 | BTG | Engenheiro Java\n")
            jobs = load_career_ops(f)
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0].company, "C6 Bank")
            self.assertEqual(jobs[0].source, "career-ops")

    def test_discovered_jsonl_bad_line_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "d.jsonl"
            f.write_text('{"title":"Dev Java Pleno","url":"https://x/1"}\n'
                         'linha quebrada\n'
                         '{"title":"Dev Java Jr","url":"https://x/2"}\n')
            self.assertEqual(len(load_discovered_file(f)), 2)

    def test_recent_naive_datetime_no_crash(self):
        naive = (datetime.now(timezone.utc) - timedelta(days=1)).replace(tzinfo=None).isoformat()
        self.assertTrue(_recent(naive, 14))

    def test_email_date_parsed_to_iso(self):
        self.assertTrue(_iso_email_date("Sat, 19 Dec 2026 10:00:00 -0300").startswith("2026-12-19"))

    def test_upsert_refreshes_posted_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
            new = datetime.now(timezone.utc).isoformat()
            upsert_job(conn, Job("greenhouse", "X", "Dev Java Pleno", "https://x/1", "", "Java", old))
            upsert_job(conn, Job("greenhouse", "X", "Dev Java Pleno", "https://x/1", "", "Java Spring", new))
            row = conn.execute("SELECT posted_at, status FROM jobs").fetchone()
            self.assertEqual(row["posted_at"], new)
            self.assertEqual(row["status"], "discovered")

    def test_evaluate_without_review_min_score_setting(self):
        job = Job("demo", "X", "Desenvolvedor Backend Java Pleno", "https://x/1",
                  "Remoto", "Java Spring Boot PostgreSQL",
                  datetime.now(timezone.utc).isoformat())
        ev = evaluate(job, PROFILE, {})  # settings vazio não pode quebrar
        self.assertIn(ev.decision, {"priority", "review", "discard", "manual_old"})

if __name__ == "__main__":
    unittest.main()

class CompanySlugDedupeTest(unittest.TestCase):
    def test_slug_and_display_name_same_hash(self):
        a = Job("greenhouse", "c6bank", "Dev Java Pleno", "https://x/1")
        b = Job("greenhouse", "C6 Bank", "Dev Java Pleno", "https://x/1")
        self.assertEqual(a.dedupe_hash, b.dedupe_hash)
