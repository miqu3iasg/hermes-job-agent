import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent import core
from job_agent.core import Job, collect_ats


class CollectTest(unittest.TestCase):
    def test_one_board_failure_does_not_kill_round(self):
        def fake(ats, slug):
            if slug == "bad":
                raise RuntimeError("board fora do ar")
            return [Job(ats, slug, "Java Pleno", f"https://example.com/{slug}")]

        with patch.object(core, "_collect_board", side_effect=fake):
            jobs, errors = collect_ats(
                {"greenhouse": ["good", "bad"], "lever": ["also-good"]}
            )
        self.assertEqual(len(jobs), 2)
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(core.LAST_COLLECT_ERRORS), 1)
        self.assertEqual(core.LAST_COLLECT_ERRORS[0]["slug"], "bad")


if __name__ == "__main__":
    unittest.main()
