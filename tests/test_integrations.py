import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.integrations import load_career_ops, load_email_alerts

class IntegrationsTest(unittest.TestCase):
    def test_career_ops_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text('[{"company":"Acme","title":"Desenvolvedor Java Pleno","url":"https://example.com/1"}]')
            (root / "report.md").write_text("- [Desenvolvedor Backend Java - Beta](https://example.com/2)\n- [Receitas de bolo](https://example.com/3)")
            jobs = load_career_ops(root)
            self.assertEqual(len(jobs), 2)
            self.assertEqual({j.source for j in jobs}, {"career-ops"})
    def test_email_alert_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "alerta.html"
            f.write_text('<a href="https://example.com/job/1">Desenvolvedor Java Pleno</a>'
                         '<a href="https://example.com/unsubscribe">Descadastrar</a>')
            jobs = load_email_alerts(f)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].source, "email-alert")

if __name__ == "__main__":
    unittest.main()
