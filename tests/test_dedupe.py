import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.core import Job, connect, upsert_job, normalize_company, normalize_title

class DedupeTest(unittest.TestCase):
    def test_same_job_different_sources(self):
        a = Job("greenhouse", "C6 Bank", "Pessoa Desenvolvedora Back-end Java Pleno", "https://boards.example/1")
        b = Job("linkedin", "C6 Bank S.A.", "Pessoa Desenvolvedora Back-end Java Pleno (Remoto)", "https://linkedin.example/xyz")
        self.assertEqual(a.dedupe_hash, b.dedupe_hash)
    def test_different_roles_differ(self):
        a = Job("greenhouse", "C6 Bank", "Desenvolvedor Java Júnior", "https://x/1")
        b = Job("greenhouse", "C6 Bank", "Desenvolvedor Java Pleno", "https://x/2")
        self.assertNotEqual(a.dedupe_hash, b.dedupe_hash)
    def test_ats_url_promoted_over_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "t.sqlite3")
            upsert_job(conn, Job("linkedin", "BTG Pactual", "Engenheiro Java Pleno", "https://linkedin.example/1"))
            upsert_job(conn, Job("greenhouse", "BTG Pactual", "Engenheiro Java Pleno", "https://boards.example/9"))
            rows = conn.execute("SELECT source, url FROM jobs").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source"], "greenhouse")

if __name__ == "__main__":
    unittest.main()
