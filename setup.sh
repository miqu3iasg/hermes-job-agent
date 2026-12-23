#!/usr/bin/env bash
# Setup local for the job audit:
#   1. venv of the job-agent (standard library only, no Playwright/Chromium)
#   2. career-ops (MIT) cloned in vendor/career-ops at a PINNED commit
#      + dependencies with --ignore-scripts (requires Node 22.13+; without
#      Node, stage 3 stays pending and the rest still runs)
#   3. portals.yml of career-ops from config/career-ops-portals.yml
#      (drift is reported, never silently overwritten)
#   4. doctor (real exit code: mandatory failure fails the setup)
set -euo pipefail
cd "$(dirname "$0")"

# Audited commit of career-ops. To update = review the upstream diff,
# change the pin here, and re-run ./setup.sh.
CAREER_OPS_PIN="494a5b645a7c1d624fd80f003126aeab1f3c573b"

python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit(f"ERROR: Python 3.11+ is required (found {sys.version.split()[0]})")
PY
command -v git >/dev/null 2>&1 || {
  echo "ERROR: git not found (needed to clone career-ops)"
  exit 1
}
command -v pdftotext >/dev/null 2>&1 ||
  echo "WARNING: pdftotext not found (poppler-utils); resume sync stays pending."

python3 -m venv .venv

# profile.json contains personal data: outside git/zip (M7). On first
# installation, it is born from the example for you to fill in; never overwritten.
if [ ! -f config/profile.json ]; then
  cp config/profile.example.json config/profile.json
  echo "WARNING: config/profile.json created from example — fill in your data,"
  echo "place the resume PDF in assets/ and adjust resume_path before the round."
fi

if [ ! -d vendor/career-ops/.git ]; then
  echo "Cloning career-ops (career-ops-hq/career-ops, MIT) into vendor/career-ops..."
  rm -rf vendor/career-ops
  git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
fi
echo "Pinning career-ops to the audited commit $CAREER_OPS_PIN..."
git -C vendor/career-ops fetch --quiet origin "$CAREER_OPS_PIN" || true
git -C vendor/career-ops checkout --quiet "$CAREER_OPS_PIN"

if command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
  NODE_MINOR="$(node -p 'process.versions.node.split(".")[1]')"
  if [ "$NODE_MAJOR" -lt 22 ] || { [ "$NODE_MAJOR" -eq 22 ] && [ "$NODE_MINOR" -lt 13 ]; }; then
    echo "WARNING: Node $(node --version) is old; career-ops requires 22.13+."
    echo "Stage 3 may fail until you update Node. Script and Hermes work."
  fi
  echo "Installing career-ops dependencies (no lifecycle scripts, no credentials)..."
  if [ -f vendor/career-ops/package-lock.json ]; then
    (cd vendor/career-ops && env -u NVIDIA_API_KEY -u GITHUB_TOKEN npm ci --ignore-scripts)
  else
    # Upstream does not publish a lockfile: --ignore-scripts is the minimum barrier.
    (cd vendor/career-ops && env -u NVIDIA_API_KEY -u GITHUB_TOKEN npm install --ignore-scripts)
  fi
else
  echo "WARNING: Node.js not found. The career-ops stage requires Node 22.13+;"
  echo "install Node and re-run ./setup.sh. Script and Hermes work without it."
fi

if [ ! -f vendor/career-ops/portals.yml ]; then
  cp config/career-ops-portals.yml vendor/career-ops/portals.yml
  echo "career-ops portals.yml created from config/career-ops-portals.yml"
elif ! cmp -s config/career-ops-portals.yml vendor/career-ops/portals.yml; then
  cp config/career-ops-portals.yml vendor/career-ops/portals.yml.new
  echo "WARNING: vendor/career-ops/portals.yml differs from the project template."
  echo "New template saved in vendor/career-ops/portals.yml.new for you to review/merge;"
  echo "the current portals.yml was NOT overwritten."
fi

echo
echo "Checking environment:"
PYTHONPATH=src .venv/bin/python -m job_agent.cli doctor
echo
echo "Daily round at 17:00 America/Bahia ON THIS MACHINE (source of truth:"
echo "Hermes local; the three stages update the same dated note):"
echo "1. PYTHONPATH=src .venv/bin/python -m job_agent.cli audit --collect"
echo "2. Hermes searches in the browser and imports (see hermes/SKILL.md)"
echo "3. PYTHONPATH=src .venv/bin/python -m job_agent.cli discover career-ops-scan"
echo "Daily note: reports/$(date +%F).md — open and apply manually, one job at a time."
echo "Exit codes: 0 ok, 1 failure, 2 partial, 3 another round already running."
