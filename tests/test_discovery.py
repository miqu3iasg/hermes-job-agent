import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.discovery import load_discovered_file


class DiscoveryTest(unittest.TestCase):
    def test_load_jsonl_from_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "discovered.jsonl"
            path.write_text(
                '{"source":"remotar","company":"X","title":"Backend Java Pleno",'
                '"url":"https://example.com/1","location":"Remoto","description":"Java Spring"}\n',
                encoding="utf-8",
            )
            jobs = load_discovered_file(path)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].source, "remotar")
            self.assertEqual(jobs[0].company, "X")


if __name__ == "__main__":
    unittest.main()
