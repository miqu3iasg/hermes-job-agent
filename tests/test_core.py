import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.core import Job, evaluate

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "config/profile.json").read_text())
SETTINGS = json.loads((ROOT / "config/settings.json").read_text())


class EvaluateTest(unittest.TestCase):
    def test_strong_java_job_scores_high(self):
        recent = datetime.now(timezone.utc).isoformat()
        job = Job(
            "demo",
            "X",
            "Desenvolvedor Backend Java Pleno",
            "https://example.com/1",
            "Remoto Brasil",
            "Java Spring Boot API REST PostgreSQL JUnit Testcontainers Docker microsserviços PIX",
            recent,
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertGreaterEqual(ev.score, 80)
        self.assertEqual(ev.decision, "priority")

    def test_old_strong_job_goes_to_manual_queue(self):
        old = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        job = Job(
            "demo",
            "X",
            "Desenvolvedor Backend Java Pleno",
            "https://example.com/old",
            "Remoto Brasil",
            "Java Spring Boot API REST PostgreSQL JUnit Docker microsserviços PIX",
            old,
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertEqual(ev.decision, "manual_old")

    def test_degree_and_fluent_english_are_blockers(self):
        job = Job(
            "demo",
            "X",
            "Desenvolvedor Java Júnior",
            "https://example.com/2",
            "Remoto",
            "Java Spring SQL. Graduação completa obrigatória. Inglês fluente.",
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertTrue(ev.blockers)
        self.assertNotEqual(ev.decision, "priority")

    def test_csharp_title_discarded_even_if_description_cites_java(self):
        recent = datetime.now(timezone.utc).isoformat()
        job = Job(
            "demo",
            "X",
            "Engenheiro de Software Pleno (C#)",
            "https://example.com/cs",
            "São Paulo",
            "C# .NET, integração com sistemas Java Spring Boot PostgreSQL Docker",
            recent,
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertEqual(ev.decision, "discard")

    def test_fullstack_java_title_not_discarded_by_react(self):
        recent = datetime.now(timezone.utc).isoformat()
        job = Job(
            "demo",
            "X",
            "Desenvolvedor Fullstack Java/React Pleno",
            "https://example.com/fs",
            "Remoto Brasil",
            "Java Spring Boot API REST PostgreSQL JUnit Docker microsserviços",
            recent,
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertNotEqual(ev.decision, "discard")

    def test_unrelated_job_discarded(self):
        job = Job(
            "demo",
            "X",
            "Analista de Suporte",
            "https://example.com/3",
            "",
            "Suporte a usuários",
        )
        ev = evaluate(job, PROFILE, SETTINGS)
        self.assertEqual(ev.decision, "discard")


if __name__ == "__main__":
    unittest.main()
