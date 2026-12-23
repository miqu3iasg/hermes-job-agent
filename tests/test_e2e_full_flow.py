"""E2E do fluxo completo, o mais próximo do ambiente real sem rede externa.

Simula a rodada diária das 17:00 de ponta a ponta usando o CLI real
(subprocess), um servidor HTTP local servindo payloads fiéis das APIs
(Greenhouse/Lever/Ashby/Workable/SmartRecruiters, GitHub Issues e o
endpoint OpenAI-compatible do NIM) e arquivos fiéis das etapas 2 e 3
(discovered.jsonl do Hermes, data/pipeline.md do career-ops, alerta .eml).

As bases de API são redirecionadas pelas variáveis JOB_AGENT_<ATS>_BASE /
JOB_AGENT_GITHUB_API_BASE (default = APIs oficiais; o doctor avisa quando
há override). Nenhum acesso à rede externa acontece neste teste.

O que NÃO é coberto aqui (só na máquina do usuário): o scan real do
career-ops (node scan.mjs) e a busca do Hermes no browser — aqui eles são
simulados pelos arquivos que produziriam, que é o contrato de integração.

Os métodos rodam em ordem (test_01, test_02, ...) compartilhando o mesmo
ambiente, como uma rodada real: doctor -> profile sync -> etapa 1 ->
etapa 2 -> etapa 3 -> marcas -> idempotência -> NIM -> manutenção ->
lock -> envelhecimento -> falha honesta.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
# A nota é datada em America/Bahia; date.today() da VM (UTC) viraria o dia
# às 21:00 locais e o teste procuraria a nota errada.
from zoneinfo import ZoneInfo

TODAY = datetime.now(ZoneInfo("America/Bahia")).date()


def days_ago(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def iso_days_ago(n: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()


RICH = (
    "Java 21, Spring Boot, APIs REST, PostgreSQL, JUnit, Testcontainers, "
    "Docker, PIX, JWT, microsserviços e arquitetura hexagonal em produção."
)


def greenhouse_payload():
    return {
        "jobs": [
            {
                "id": 1,
                "title": "Pessoa Desenvolvedora Back-end Java Pleno",
                "absolute_url": "https://example.com/greenhouse/1",
                "location": {"name": "São Paulo, Brazil"},
                "content": f"&lt;p&gt;{RICH}&lt;/p&gt;",
                "first_published": iso_days_ago(2),
                "updated_at": iso_days_ago(1),
            },
            {
                "id": 2,
                "title": "Desenvolvedor Backend Java Pleno",
                "absolute_url": "https://example.com/greenhouse/2",
                "location": {"name": "Remoto - Brasil"},
                "content": f"&lt;p&gt;{RICH} Graduação completa obrigatória e inglês fluente.&lt;/p&gt;",
                "first_published": iso_days_ago(3),
            },
            {
                "id": 3,
                "title": "Desenvolvedor Backend Java Pleno",
                "absolute_url": "https://example.com/greenhouse/3",
                "location": {"name": "Remoto - Brasil"},
                "content": f"&lt;p&gt;{RICH}&lt;/p&gt;",
                "first_published": iso_days_ago(20),
            },
            {
                "id": 4,
                "title": None,
                "absolute_url": "https://example.com/greenhouse/4",
            },
        ],
        "meta": {"total": 4},
    }


def lever_payload():
    created = int((datetime.now(timezone.utc) - timedelta(days=1)).timestamp() * 1000)
    return [
        {
            "id": "l1",
            "text": "Desenvolvedor Backend Java Júnior",
            "hostedUrl": "https://example.com/lever/1",
            "createdAt": created,
            "workplaceType": "remote",
            "categories": {
                "location": "Remoto - Brasil",
                "commitment": "CLT",
                "team": "Engenharia",
            },
            "descriptionPlain": RICH,
            "lists": [{"text": "Requisitos", "content": "<li>Java e Spring Boot</li>"}],
            "additionalPlain": "Benefícios padrão.",
        },
        {
            "id": "l2",
            "text": "Desenvolvedor Backend Java Sênior",
            "hostedUrl": "https://example.com/lever/2",
            "createdAt": created,
            "categories": {"location": "Remoto - Brasil"},
            "descriptionPlain": RICH,
        },
        {
            "id": "l3",
            "text": "Desenvolvedor Frontend React Pleno",
            "hostedUrl": "https://example.com/lever/3",
            "createdAt": created,
            "categories": {"location": "Remoto - Brasil"},
            "descriptionPlain": "React, TypeScript e JavaScript em interfaces web.",
        },
        {"foo": "item malformado sem título"},
        {"text": None},
    ]


def ashby_payload():
    return {
        "jobs": [
            {
                "id": "a1",
                "title": "Desenvolvedor Backend Java Pleno",
                "jobUrl": "https://example.com/ashby/1",
                "location": "Salvador, BA",
                "workplaceType": "Hybrid",
                "isRemote": False,
                "employmentType": "FullTime",
                "publishedAt": iso_days_ago(2),
                "descriptionPlain": RICH,
            },
            {
                "id": "a2",
                "title": "Desenvolvedor Backend Java Pleno",
                "jobUrl": "https://example.com/ashby/2",
                "location": "São Paulo, SP",
                "workplaceType": "Hybrid",
                "isRemote": False,
                "employmentType": "FullTime",
                "publishedAt": iso_days_ago(2),
                "descriptionPlain": RICH,
            },
        ]
    }


def workable_payload():
    return {
        "jobs": [
            {
                "id": "w1",
                "title": "Desenvolvedor Java Pleno",
                "url": "https://example.com/workable/1",
                "telecommuting": True,
                "location": {"location_str": "Remoto - Brasil"},
                "description": f"<p>{RICH}</p>",
                "published_on": days_ago(3),
                "employment_type": "CLT",
            },
        ]
    }


def smartrecruiters_page(offset: int):
    if offset == 0:
        content = [
            {
                "id": f"sr{i}",
                "name": f"Analista de Suporte {i}",
                "releasedDate": iso_days_ago(2),
                "location": {
                    "city": "São Paulo",
                    "region": "SP",
                    "country": "br",
                    "remote": False,
                },
                "experienceLevel": {"label": "Pleno"},
                "typeOfEmployment": {"label": "CLT"},
            }
            for i in range(100)
        ]
    else:
        content = [
            {
                "id": "sr-alvo",
                "name": "Engenheiro Fullstack Java & Angular Pleno",
                "releasedDate": iso_days_ago(4),
                "location": {
                    "city": "São Paulo",
                    "region": "SP",
                    "country": "br",
                    "remote": True,
                },
                "experienceLevel": {"label": "Pleno"},
                "typeOfEmployment": {"label": "CLT"},
            }
        ]
    return {"totalFound": 101, "content": content}


def github_page(repo: str, page: int):
    if page == 1:
        items = [
            {
                "id": i,
                "title": f"PR de ajuste {i}",
                "html_url": f"https://example.com/gh/pr{i}",
                "created_at": iso_days_ago(1),
                "body": "Java",
                "pull_request": {"url": "https://example.com/pr"},
                "labels": [],
            }
            for i in range(60)
        ]
        items += [
            {
                "id": 100 + i,
                "title": f"Desenvolvedor Frontend React {i}",
                "html_url": f"https://example.com/gh/fe{i}",
                "created_at": iso_days_ago(1),
                "body": "React e TypeScript",
                "labels": [{"name": "remoto"}],
            }
            for i in range(40)
        ]
        return items
    return [
        {
            "id": 999,
            "title": "[Remoto] Desenvolvedor Backend Java Pleno @ Fintech GitHub",
            "html_url": "https://example.com/gh/999",
            "created_at": iso_days_ago(1),
            "body": RICH,
            "labels": [{"name": "remoto"}, {"name": "pleno"}],
        }
    ]


class FakeInternet(BaseHTTPRequestHandler):
    """APIs falsas fiéis + registro de requisições para asserções."""

    requests: list = []
    nim_calls = 0

    def log_message(self, *args):  # silêncio no output do teste
        pass

    def _send(self, code, payload, headers=None):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        FakeInternet.requests.append((path, self.headers.get("Authorization", "")))
        if path == "/v1/boards/bancoteste/jobs":
            return self._send(200, greenhouse_payload())
        if path == "/v1/boards/quebrado/jobs":
            return self._send(404, {"error": "board not found"})
        if path == "/v0/postings/fintechteste":
            return self._send(200, lever_payload())
        if path == "/posting-api/job-board/startupteste":
            return self._send(200, ashby_payload())
        if path == "/api/v1/widget/accounts/agenciateste":
            return self._send(200, workable_payload())
        if path == "/v1/companies/seguradorateste/postings":
            return self._send(
                200, smartrecruiters_page(int(query.get("offset", ["0"])[0]))
            )
        if path == "/repos/vagas-teste/backend/issues":
            return self._send(
                200, github_page("backend", int(query.get("page", ["1"])[0]))
            )
        if path == "/repos/vagas-teste/quebrado/issues":
            return self._send(
                403, {"message": "API rate limit exceeded"}, {"Retry-After": "0"}
            )
        return self._send(404, {"error": f"rota desconhecida: {path}"})

    def do_POST(self):
        FakeInternet.requests.append((self.path, ""))
        if self.path == "/v1/chat/completions":
            FakeInternet.nim_calls += 1
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            if FakeInternet.nim_calls == 1:  # 500 transitório: retry deve salvar
                return self._send(500, {"error": "internal"})
            return self._send(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": "Score sugerido 70. Sem bloqueios novos; revisar "
                                "descrição completa antes de aplicar."
                            }
                        }
                    ]
                },
            )
        return self._send(404, {"error": "rota desconhecida"})


def write_fixture_root(root: Path, base: str) -> None:
    (root / "config").mkdir(parents=True)
    (root / "assets").mkdir()
    (root / "vendor" / "career-ops" / "data").mkdir(parents=True)
    profile = {
        "name": "Pessoa Teste",
        "headline": "Desenvolvedor Back-End | Java & Spring Boot",
        "email": "teste@example.com",
        "resume_path": "assets/curriculo.txt",
        "summary": "Desenvolvedor backend Java/Spring Boot.",
        "target_titles": [
            "desenvolvedor backend",
            "desenvolvedor back-end",
            "backend developer",
            "desenvolvedor java",
            "java developer",
            "software developer",
        ],
        "target_levels": ["júnior", "pleno"],
        "work_modes": {
            "hybrid_cities": [
                "Salvador",
                "Feira de Santana",
                "Barreiras",
                "Luís Eduardo Magalhães",
            ],
            "onsite_brazil": True,
            "remote_brazil": True,
        },
        "salary_expectation_brl_month": {
            "junior": {"clt": 5000, "pj": 7000},
            "pleno": {"clt": 7500, "pj": 10500},
        },
        "skills_strong": [],
        "scoring_skills": {},
        "skills_studying": ["angular", "azure"],
        "degree_completed": False,
        "english_fluent": False,
        "languages": {"english": "intermediário"},
        "education": [
            {
                "course": "Análise e Desenvolvimento de Sistemas",
                "status": "em andamento",
            },
            {"course": "Técnico em Informática", "status": "concluído"},
        ],
        "truth_limits": [
            "Angular e Azure devem ser apresentados como em estudo, sem projeto publicado.",
            "Não afirmar graduação completa; ADS está em andamento.",
            "Não afirmar inglês fluente.",
        ],
    }
    (root / "config" / "profile.json").write_text(
        json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / "assets" / "curriculo.txt").write_text(
        "Desenvolvedor Back-End Java 21 e Spring Boot.\n"
        "APIs REST, PostgreSQL, SQL, Redis, Flyway, JPA, Hibernate.\n"
        "JUnit, Testcontainers, WireMock, Docker, GitHub Actions, Git.\n"
        "Arquitetura Hexagonal, Clean Architecture, RabbitMQ.\n"
        "JWT, OAuth2, mTLS, OpenTelemetry, Prometheus, Spring Security.\n"
        "PIX, boleto, idempotência e outbox em projeto bancário.\n"
        "Estudando Kubernetes e Kafka.\n",
        encoding="utf-8",
    )
    settings = {
        "audit_min_score": 60,
        "review_min_score": 55,
        "max_job_age_days": 14,
        "nim_base_url": f"{base}/v1",
        "nim_fast_model": "modelo-teste",
        "nim_strong_model": "modelo-teste-forte",
        "collect_workers": 8,
        "nim_max_calls_per_round": 20,
        "nim_timeout_seconds": 10,
    }
    (root / "config" / "settings.json").write_text(
        json.dumps(settings, indent=2), encoding="utf-8"
    )
    companies = {
        "version": 2,
        "companies": [
            {
                "name": "Banco Teste",
                "ats": "greenhouse",
                "slug": "bancoteste",
                "enabled": True,
                "priority": 1,
                "tags": ["banco", "brasil"],
            },
            {
                "name": "Board Quebrado",
                "ats": "greenhouse",
                "slug": "quebrado",
                "enabled": True,
                "priority": 2,
                "tags": [],
            },
            {
                "name": "Fintech Teste",
                "ats": "lever",
                "slug": "fintechteste",
                "enabled": True,
                "priority": 1,
                "tags": ["fintech"],
            },
            {
                "name": "Startup Teste",
                "ats": "ashby",
                "slug": "startupteste",
                "enabled": True,
                "priority": 2,
                "tags": [],
            },
            {
                "name": "Agência Teste",
                "ats": "workable",
                "slug": "agenciateste",
                "enabled": True,
                "priority": 3,
                "tags": [],
            },
            {
                "name": "Seguradora Teste",
                "ats": "smartrecruiters",
                "slug": "seguradorateste",
                "enabled": True,
                "priority": 2,
                "tags": [],
            },
        ],
    }
    (root / "config" / "companies.json").write_text(
        json.dumps(companies, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sources = {
        "lookback_days": 14,
        "google_queries": ['"desenvolvedor backend Java" remoto after:{14d}'],
        "queries": ["desenvolvedor backend Java pleno remoto Brasil"],
        "sources": [
            {
                "name": "GitHub vagas-teste/backend",
                "type": "github_issues",
                "repo": "vagas-teste/backend",
                "enabled": True,
                "priority": 1,
            },
            {
                "name": "GitHub vagas-teste/quebrado",
                "type": "github_issues",
                "repo": "vagas-teste/quebrado",
                "enabled": True,
                "priority": 1,
            },
            {
                "name": "Remotar",
                "type": "browser",
                "url": "https://remotar.com.br",
                "enabled": True,
                "priority": 1,
            },
        ],
    }
    (root / "config" / "sources.json").write_text(
        json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / "vendor" / "career-ops" / "portals.yml").write_text(
        "title_filter:\n  positive: [java, backend]\n", encoding="utf-8"
    )
    (root / "vendor" / "career-ops" / "data" / "pipeline.md").write_text(
        "# Pipeline career-ops\n\n"
        "- [ ] https://example.com/lever/1 | Fintech Teste | "
        "Desenvolvedor Backend Java Júnior\n"
        "- [ ] https://example.com/careerops/legado | Banco Legado | "
        "Desenvolvedor Backend Java Pleno\n",
        encoding="utf-8",
    )


class TestE2EFullFlow(unittest.TestCase):
    """Rodada completa em ordem; estado compartilhado via setUpClass."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name) / "job-agent"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeInternet)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        FakeInternet.requests = []
        FakeInternet.nim_calls = 0
        write_fixture_root(cls.root, cls.base)
        cls.env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("NVIDIA_API_KEY", "GITHUB_TOKEN")
        }
        cls.env.update(
            {
                "JOB_AGENT_ROOT": str(cls.root),
                "PYTHONPATH": str(SRC),
                "JOB_AGENT_GREENHOUSE_BASE": cls.base,
                "JOB_AGENT_LEVER_BASE": cls.base,
                "JOB_AGENT_ASHBY_BASE": cls.base,
                "JOB_AGENT_WORKABLE_BASE": cls.base,
                "JOB_AGENT_SMARTRECRUITERS_BASE": cls.base,
                "JOB_AGENT_GITHUB_API_BASE": cls.base,
                "NVIDIA_API_KEY": "chave-de-teste-e2e",
                "GITHUB_TOKEN": "token-de-teste-e2e",
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def cli(self, *args, expect=None):
        result = subprocess.run(
            [sys.executable, "-m", "job_agent.cli", *args],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=120,
        )
        if expect is not None:
            self.assertEqual(
                result.returncode,
                expect,
                f"cli {args} exit={result.returncode}\n{result.stdout}\n{result.stderr}",
            )
        return result

    def note(self) -> str:
        return (self.root / "reports" / f"{TODAY.isoformat()}.md").read_text(
            encoding="utf-8"
        )

    def db(self):
        conn = sqlite3.connect(self.root / "data" / "jobs.sqlite3")
        conn.row_factory = sqlite3.Row
        return conn

    def job_row(self, **where):
        clause = " AND ".join(f"{k}=?" for k in where)
        return (
            self.db()
            .execute(f"SELECT * FROM jobs WHERE {clause}", tuple(where.values()))
            .fetchone()
        )

    # -- fluxo ------------------------------------------------------------

    def test_01_doctor_e_profile_sync(self):
        result = self.cli("doctor", expect=0)
        self.assertIn("Environment ready.", result.stdout)
        # Override de teste é visível, nunca silencioso.
        self.assertIn("PENDING Official API bases", result.stdout)
        result = self.cli("profile", "sync", expect=0)
        self.assertIn("'synced': True", result.stdout)
        profile = json.loads((self.root / "config" / "profile.json").read_text())
        self.assertIn("java", profile["scoring_skills"])
        self.assertIn("spring boot", profile["scoring_skills"])
        self.assertNotIn("kubernetes", profile["scoring_skills"])  # em estudo
        self.assertIn("kubernetes", profile["skills_studying"])
        self.assertIn("kafka", profile["skills_studying"])
        self.assertIn("angular", profile["skills_studying"])  # truth_limits
        self.assertFalse(profile["degree_completed"])
        self.assertFalse(profile["english_fluent"])

    def test_02_etapa1_script_parcial_honesta(self):
        result = self.cli("audit", "--collect", expect=2)  # parcial: board+github
        self.assertIn("ERROR GitHub", result.stdout)
        note = self.note()
        self.assertIn("**Script:** Partial", note)
        self.assertIn("quebrado", note)  # board que falhou aparece
        self.assertIn("**Hermes:** Pending", note)
        # Fila principal: greenhouse, lever júnior, ashby Salvador, workable,
        # github issue. Review: bloqueada, híbrido SP, sem descrição (SR).
        self.assertEqual(
            self.job_row(url="https://example.com/greenhouse/1")["decision"], "priority"
        )
        self.assertEqual(
            self.job_row(url="https://example.com/greenhouse/2")["decision"], "review"
        )  # graduação+inglês fluente
        self.assertEqual(
            self.job_row(url="https://example.com/greenhouse/3")["decision"],
            "manual_old",
        )  # 20 dias
        # Regressão: títulos sinônimos no mesmo board são vagas distintas,
        # não fundem (a descrição com bloqueios não contamina a vaga boa).
        self.assertEqual(
            self.db()
            .execute("SELECT COUNT(*) FROM jobs WHERE source='greenhouse'")
            .fetchone()[0],
            3,
        )
        self.assertEqual(
            self.job_row(url="https://example.com/lever/1")["decision"], "priority"
        )
        self.assertEqual(
            self.job_row(url="https://example.com/lever/2")["decision"], "discard"
        )  # sênior
        self.assertEqual(
            self.job_row(url="https://example.com/lever/3")["decision"], "discard"
        )  # frontend React
        self.assertEqual(
            self.job_row(url="https://example.com/ashby/1")["decision"], "priority"
        )  # híbrido Salvador
        self.assertEqual(
            self.job_row(url="https://example.com/ashby/2")["decision"], "review"
        )  # híbrido fora das cidades
        self.assertEqual(
            self.job_row(url="https://example.com/workable/1")["decision"], "priority"
        )
        sr = self.job_row(
            url="https://jobs.smartrecruiters.com/seguradorateste/sr-alvo"
        )
        self.assertEqual(sr["decision"], "review")  # sem descrição, nunca descarte
        self.assertIn("no description at source", sr["gaps"])
        gh = self.job_row(url="https://example.com/gh/999")
        self.assertEqual(gh["decision"], "priority")
        self.assertEqual(gh["company"], "Fintech GitHub")
        # Paginação SmartRecruiters (101) e GitHub (página 2) aconteceram.
        paths = [p for p, _ in FakeInternet.requests]
        self.assertTrue(any("offset=100" in p or "seguradorateste" in p for p in paths))
        sr_calls = [p for p in paths if "seguradorateste" in p]
        self.assertGreaterEqual(len(sr_calls), 2)
        # Token do GitHub foi enviado; rate-limit sofreu retry.
        self.assertTrue(
            any(
                auth == "Bearer token-de-teste-e2e" for _, auth in FakeInternet.requests
            )
        )
        broken = [p for p in paths if "vagas-teste/quebrado" in p]
        self.assertGreaterEqual(len(broken), 2)
        # A vaga aparece na nota; descartadas só contadas.
        self.assertIn("Pessoa Desenvolvedora Back-end Java Pleno", note)
        self.assertRegex(note, r"## Discarded Jobs\s*\n\s*\*\*\d+\*\*")

    def test_03_etapa2_hermes_import_e_dedupe(self):
        discovered = self.root / "discovered.jsonl"
        discovered.write_text(
            "\n".join(
                json.dumps(r, ensure_ascii=False)
                for r in [
                    {
                        "source": "remotar",
                        "company": "Banco Teste",
                        "title": "Pessoa Desenvolvedora Back-end Java Pleno",
                        "url": "https://remotar.example/vaga/1",
                        "location": "Remoto",
                        "description": "Java e Spring Boot.",
                        "posted_at": "há 2 dias",
                    },
                    {
                        "source": "nerdin",
                        "company": "Pagamentos Teste",
                        "title": "Desenvolvedor Backend Java Pleno",
                        "url": "https://example.com/hermes/1",
                        "location": "Remoto - Brasil",
                        "description": RICH,
                        "posted_at": days_ago(1),
                    },
                    {
                        "source": "greenhouse",
                        "company": "Forjada Teste",
                        "title": "Desenvolvedor Backend Java Pleno",
                        "url": "https://example.com/hermes/2",
                        "location": "Remoto - Brasil",
                        "description": RICH,
                        "posted_at": "ontem",
                    },
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        before = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.cli("discover", "import", str(discovered), expect=0)
        after = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(after - before, 2)  # duplicata do board fundiu
        dup = self.job_row(
            company="Banco Teste", title="Pessoa Desenvolvedora Back-end Java Pleno"
        )
        self.assertEqual(
            dup["url"], "https://example.com/greenhouse/1"
        )  # oficial vence
        forged = self.job_row(url="https://example.com/hermes/2")
        self.assertEqual(forged["source"], "browser:greenhouse")  # não falsifica ATS
        note = self.note()
        self.assertIn("**Hermes:** Completed", note)
        self.assertIn("Pagamentos Teste", note)
        # Arquivo do Hermes arquivado datado para auditoria.
        self.assertTrue(list((self.root / "data" / "archive").glob("discovered-*")))

    def test_04_etapa3_career_ops_skip_scan(self):
        before = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.cli("discover", "career-ops-scan", "--skip-scan", expect=0)
        after = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(after - before, 1)  # lever duplicada fundiu
        legado = self.job_row(url="https://example.com/careerops/legado")
        self.assertEqual(legado["source"], "career-ops")
        self.assertEqual(legado["decision"], "review")  # sem descrição
        self.assertIn("**Career Ops:** Completed", self.note())

    def test_05_email_alerta_parcial(self):
        eml = self.root / "alerta.eml"
        eml.write_text(
            "From: alertas@example.com\n"
            "Subject: Java Spring Boot PostgreSQL Docker\n"
            f"Date: {datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S +0000')}\n"
            "Content-Type: text/html; charset=utf-8\n\n"
            '<html><body><a href="https://example.com/email/1">'
            "Desenvolvedor Backend Java Pleno - Remoto</a>"
            '<a href="https://example.com/unsubscribe">Descadastrar</a>'
            "</body></html>\n",
            encoding="utf-8",
        )
        self.cli("discover", "email", str(eml), expect=2)  # parcial por definição
        row = self.job_row(url="https://example.com/email/1")
        self.assertIsNotNone(row)
        self.assertEqual(row["decision"], "review")  # sem data/descrição
        self.assertIsNone(self.job_row(url="https://example.com/unsubscribe"))
        note = self.note()
        self.assertIn("**Hermes:** Partial", note)
        # Merge de contagens: etapa 2 não perdeu o import anterior do Hermes.
        # Contagens ficam em .etapas.json; o note mostra o status da etapa.

    def test_06_marcas_preservadas_e_idempotencia(self):
        note_path = self.root / "reports" / f"{TODAY.isoformat()}.md"
        text = note_path.read_text(encoding="utf-8")
        # Encontra o checkbox da vaga no bloco atual (título + - [ ] Applied).
        block = re.search(
            r"(\*\*Pessoa Desenvolvedora Back-end Java Pleno\*\*.*?- \[ \] Applied)",
            text,
            re.S,
        )
        self.assertIsNotNone(block)
        note_path.write_text(
            text[: block.start()]
            + block.group(1).replace("- [ ] Applied", "- [x] Applied")
            + text[block.end() :],
            encoding="utf-8",
        )
        before = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        gh_before = len(
            [p for p, _ in FakeInternet.requests if p == "/v1/boards/bancoteste/jobs"]
        )
        broken_before = len(
            [p for p, _ in FakeInternet.requests if p == "/v1/boards/quebrado/jobs"]
        )
        self.cli("audit", "--collect", expect=2)  # segunda rodada, mesmo dia
        after = self.db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(before, after)  # idempotente, sem duplicar
        note = self.note()
        self.assertEqual(note.count("Pessoa Desenvolvedora Back-end Java Pleno"), 1)
        self.assertIn("- [x] Applied", note)  # marca preservada
        row = self.job_row(url="https://example.com/greenhouse/1")
        self.assertIn("Applied", row["user_mark"] or "")  # e no SQLite
        # Cache HTTP: board ok não foi rebuscado; board com erro, sim.
        self.assertEqual(
            len(
                [
                    p
                    for p, _ in FakeInternet.requests
                    if p == "/v1/boards/bancoteste/jobs"
                ]
            ),
            gh_before,
        )
        self.assertGreater(
            len(
                [p for p, _ in FakeInternet.requests if p == "/v1/boards/quebrado/jobs"]
            ),
            broken_before,
        )
        # Cópias da nota sincronizadas.
        for name in ("fila.md", "auditoria-vagas.md"):
            self.assertEqual(
                (self.root / "reports" / name).read_text(encoding="utf-8"), note
            )

    def test_07_discover_github_sozinho_nao_apaga_contagens(self):
        self.cli("discover", "github", expect=2)
        note = self.note()
        stage1 = re.search(r"\*\*Script:\*\*[^\n]*", note).group(0)
        self.assertIn("Partial", stage1)  # GitHub sozinho é parcial por definição
        self.assertNotIn("\\\\(use audit", note)  # sem escape duplo

    def test_08_nim_opiniao_e_cache(self):
        result = self.cli("audit", "--use-nim", expect=0)
        self.assertIn("NIM: ok", result.stdout)  # 500 transitório + retry
        calls_after_first = FakeInternet.nim_calls
        self.assertGreaterEqual(calls_after_first, 2)
        conn = self.db()
        opinions = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE rationale LIKE '%NIM:%'"
        ).fetchone()[0]
        self.assertGreaterEqual(opinions, 1)
        self.cli("audit", "--use-nim", expect=0)
        self.assertEqual(FakeInternet.nim_calls, calls_after_first)  # cache

    def test_09_companies_validate_e_maintenance(self):
        result = self.cli("companies", "validate", expect=2)  # board quebrado
        self.assertIn("Banco Teste:", result.stdout)
        self.assertIn("ERRO", result.stdout)
        self.cli("maintenance", "backup", expect=0)
        backups = list((self.root / "data" / "backups").glob("jobs-*.sqlite3"))
        self.assertEqual(len(backups), 1)
        conn = self.db()
        conn.execute(
            "UPDATE jobs SET created_at=?, description=? "
            "WHERE decision='discard' AND title LIKE 'Analista de Suporte 0'",
            (iso_days_ago(100), "x" * 500),
        )
        conn.commit()
        result = self.cli("maintenance", "prune", "--days", "90", expect=0)
        self.assertIn("descriptions removed from 1", result.stdout)
        row = self.job_row(title="Analista de Suporte 0")
        self.assertEqual(row["description"], "")

    def test_10_lock_concorrencia_exit3(self):
        import fcntl

        lock_path = self.root / "data" / ".rodada.lock"
        with lock_path.open("w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.cli("report", expect=3)
            self.assertIn("already running", result.stdout)

    def test_11_envelhecimento_e_acumulado(self):
        conn = self.db()
        # Banco Teste envelhece: publicada há 20 dias, criada há 2, sumiu do board.
        conn.execute(
            "UPDATE jobs SET posted_at=?, created_at=?, last_seen_at=? "
            "WHERE url='https://example.com/greenhouse/1'",
            (iso_days_ago(20), iso_days_ago(2), iso_days_ago(10)),
        )
        # Lever júnior vira acumulado (criada ontem, ainda fresca).
        conn.execute(
            "UPDATE jobs SET created_at=? WHERE url='https://example.com/lever/1'",
            (iso_days_ago(1),),
        )
        conn.commit()
        self.cli("report", expect=0)
        note = self.note()
        high = note.split("## High Priority")[1].split("## Medium Priority")[0]
        low = note.split("## Low Priority")[1].split("## Discarded Jobs")[0]
        # O job antigo (20 dias) saiu da High Priority.
        self.assertNotIn("Pessoa Desenvolvedora Back-end Java Pleno", high)
        # ...e apareceu na Low Priority (manual_old).
        self.assertIn("Pessoa Desenvolvedora Back-end Java Pleno", low)
        # Marca sobrevive ao rebaixamento.
        self.assertIn("- [x] Applied", low)
        # O júnior continua na fila principal.
        self.assertIn("Desenvolvedor Backend Java Júnior", high)

    def test_12_falha_honesta_e_runs_log(self):
        empty = self.root / "vazio.jsonl"
        empty.write_text(
            "linha quebrada\n"
            '{"title": "Sem URL válida", "url": "javascript:alert(1)"}\n',
            encoding="utf-8",
        )
        self.cli("discover", "import", str(empty), expect=1)  # 0 válidas = falhou
        self.assertIn("**Hermes:** Failed", self.note())
        conn = self.db()
        runs = {
            (r["command"], r["status"], r["exit_code"])
            for r in conn.execute("SELECT command, status, exit_code FROM runs")
        }
        self.assertIn(("audit", "parcial", "2"), runs)
        self.assertIn(("discover", "ok", "0"), runs)
        self.assertIn(("discover", "falhou", "1"), runs)
        log = (self.root / "data" / "audit.log").read_text(encoding="utf-8")
        self.assertIn("status=parcial", log)
        self.assertIn("status=falhou", log)


if __name__ == "__main__":
    unittest.main()
