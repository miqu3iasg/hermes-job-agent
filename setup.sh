#!/usr/bin/env bash
# Setup local do audit de vagas:
#   1. venv do job-agent (só biblioteca padrão, sem Playwright/Chromium)
#   2. career-ops (MIT) clonado em vendor/career-ops num commit PINADO
#      + dependências com --ignore-scripts (requer Node 22.13+; sem Node,
#      a etapa 3 fica pendente e o resto roda)
#   3. portals.yml do career-ops a partir de config/career-ops-portals.yml
#      (drift é avisado, nunca sobrescrito em silêncio)
#   4. doctor (exit code real: falha obrigatória reprova o setup)
set -euo pipefail
cd "$(dirname "$0")"

# Commit auditado do career-ops. Atualizar = revisar o diff upstream,
# trocar o pin aqui e rodar ./setup.sh de novo.
CAREER_OPS_PIN="494a5b645a7c1d624fd80f003126aeab1f3c573b"

python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit(f"ERRO: Python 3.11+ é obrigatório (encontrado {sys.version.split()[0]})")
PY
command -v git >/dev/null 2>&1 || {
  echo "ERRO: git não encontrado (necessário para clonar o career-ops)"
  exit 1
}
command -v pdftotext >/dev/null 2>&1 ||
  echo "AVISO: pdftotext não encontrado (poppler-utils); sync do currículo fica pendente."

python3 -m venv .venv

# profile.json tem dados pessoais: fora do git/zip (M7). Na primeira
# instalação, nasce do example para você preencher; nunca sobrescreve.
if [ ! -f config/profile.json ]; then
  cp config/profile.example.json config/profile.json
  echo "AVISO: config/profile.json criado do example — preencha seus dados,"
  echo "coloque o PDF do currículo em assets/ e ajuste resume_path antes da rodada."
fi

if [ ! -d vendor/career-ops/.git ]; then
  echo "Clonando career-ops (career-ops-hq/career-ops, MIT) em vendor/career-ops..."
  rm -rf vendor/career-ops
  git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
fi
echo "Fixando career-ops no commit auditado $CAREER_OPS_PIN..."
git -C vendor/career-ops fetch --quiet origin "$CAREER_OPS_PIN" || true
git -C vendor/career-ops checkout --quiet "$CAREER_OPS_PIN"

if command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
  NODE_MINOR="$(node -p 'process.versions.node.split(".")[1]')"
  if [ "$NODE_MAJOR" -lt 22 ] || { [ "$NODE_MAJOR" -eq 22 ] && [ "$NODE_MINOR" -lt 13 ]; }; then
    echo "AVISO: Node $(node --version) é antigo; o career-ops pede 22.13+."
    echo "A etapa 3 pode falhar até atualizar o Node. Script e Hermes funcionam."
  fi
  echo "Instalando dependências do career-ops (sem lifecycle scripts, sem suas credenciais)..."
  if [ -f vendor/career-ops/package-lock.json ]; then
    (cd vendor/career-ops && env -u NVIDIA_API_KEY -u GITHUB_TOKEN npm ci --ignore-scripts)
  else
    # Upstream não publica lockfile: --ignore-scripts é a barreira mínima.
    (cd vendor/career-ops && env -u NVIDIA_API_KEY -u GITHUB_TOKEN npm install --ignore-scripts)
  fi
else
  echo "AVISO: Node.js não encontrado. A etapa career-ops pede Node 22.13+;"
  echo "instale o Node e rode ./setup.sh de novo. Script e Hermes funcionam sem ele."
fi

if [ ! -f vendor/career-ops/portals.yml ]; then
  cp config/career-ops-portals.yml vendor/career-ops/portals.yml
  echo "portals.yml do career-ops criado a partir de config/career-ops-portals.yml"
elif ! cmp -s config/career-ops-portals.yml vendor/career-ops/portals.yml; then
  cp config/career-ops-portals.yml vendor/career-ops/portals.yml.new
  echo "AVISO: vendor/career-ops/portals.yml difere do template do projeto."
  echo "Template novo salvo em vendor/career-ops/portals.yml.new para você revisar/mesclar;"
  echo "o portals.yml atual NÃO foi sobrescrito."
fi

echo
echo "Conferindo ambiente:"
PYTHONPATH=src .venv/bin/python -m job_agent.cli doctor
echo
echo "Rodada diária às 17:00 America/Bahia NESTA máquina (fonte de verdade:"
echo "Hermes local; as três etapas atualizam a mesma nota datada):"
echo "1. PYTHONPATH=src .venv/bin/python -m job_agent.cli audit --collect"
echo "2. Hermes busca no browser e importa (ver hermes/SKILL.md)"
echo "3. PYTHONPATH=src .venv/bin/python -m job_agent.cli discover career-ops-scan"
echo "Nota do dia: reports/\$(date +%F).md — abra e aplique manualmente."
echo "Exit codes: 0 ok, 1 falha, 2 parcial, 3 outra rodada em execução."
