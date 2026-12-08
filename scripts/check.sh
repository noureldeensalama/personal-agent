#!/usr/bin/env bash
# Run every check the CI runs, locally, one at a time and at low priority.
#
#   scripts/check.sh            Python tests, evals, shell syntax, desktop tests
#   scripts/check.sh --full     also cargo check/clippy and the desktop build (slow)
#
# Uses PYTHON (default: python3) with pytest, websockets, pyyaml, httpx, pyjwt and psutil installed.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
RUN="nice -n 10"
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

step "core tests";   (cd "$ROOT" && $RUN "$PY" -B -m pytest -p no:cacheprovider -q core/tests)
step "plugin tests"; (cd "$ROOT" && $RUN "$PY" -B -m pytest -p no:cacheprovider -q plugin/tests)
step "evals";        (cd "$ROOT" && $RUN "$PY" -B evals/run_evals.py)
step "shell syntax"; bash -n "$ROOT/install.sh" "$ROOT/scripts/pa" "$ROOT/scripts/check.sh"
if [ -d "$ROOT/apps/desktop/node_modules" ]; then
  step "desktop tests"; (cd "$ROOT/apps/desktop" && $RUN npm test --silent)
else
  echo "desktop tests skipped: run npm install in apps/desktop first"
fi
if [ "${1:-}" = "--full" ]; then
  step "desktop build"; (cd "$ROOT/apps/desktop" && $RUN npm run build)
  step "rust";          (cd "$ROOT/apps/desktop/src-tauri" && $RUN cargo fmt -- --check && $RUN cargo clippy --all-targets -- -D warnings)
fi
step "whitespace";   (cd "$ROOT" && git diff --check)
echo; echo "all checks passed"
