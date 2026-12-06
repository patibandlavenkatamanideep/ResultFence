#!/usr/bin/env bash
# Build the wheel, install it into a fresh virtual environment outside the
# repository, and run the offline demo, the recorded GitHub fixtures and a
# replay from there. Nothing may resolve against ./src or reach the network.
# With RESULTFENCE_WHEEL_MCP=1 it also installs the wheel with its [mcp] extra
# (this step downloads the pinned MCP SDK) and runs the MCP demo over stdio. Usage: scripts/check_wheel.sh [python]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:-${PYTHON:-python3}}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/resultfence-wheel.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

echo "== build wheel"
if command -v uv >/dev/null 2>&1; then
  uv build --wheel --out-dir "$WORK/dist" "$ROOT" >/dev/null 2>&1
else
  "$PY" -m pip wheel --quiet --no-deps --wheel-dir "$WORK/dist" "$ROOT"
fi
WHEEL="$(ls "$WORK"/dist/resultfence-*.whl)"
echo "   $(basename "$WHEEL")"

echo "== fresh venv ($("$PY" --version)) and install"
"$PY" -m venv "$WORK/venv"
"$WORK/venv/bin/python" -m pip install --quiet --no-index "$WHEEL"

cd "$WORK"
"$WORK/venv/bin/python" - <<'EOF'
import resultfence
from resultfence.github import packaged_fixtures
assert "site-packages" in resultfence.__file__, resultfence.__file__
print(f"   imported resultfence {resultfence.__version__} from {resultfence.__file__}")
fixtures = packaged_fixtures()
assert fixtures == ["markupsafe-tags", "microsoft-search-cap", "pallets-jinja-search"], fixtures
print(f"   packaged fixtures: {', '.join(fixtures)}")
EOF

RF="$WORK/venv/bin/resultfence"
fail=0
expect() {
  local want=$1; shift
  set +e; "$@" >"$WORK/out.txt" 2>&1; local got=$?; set -e
  if [ "$got" = "$want" ]; then echo "   ok   exit $got  ${*#$WORK/venv*/bin/}"
  else echo "   FAIL exit $got (want $want)  $*"; cat "$WORK/out.txt"; fail=1; fi
}

echo "== offline demo from the installed package"
expect 0 "$RF" demo --scenario healthy
expect 3 "$RF" demo --scenario page-failure --evidence "$WORK/ev.jsonl" --bundle "$WORK/pf.json"
expect 3 "$RF" demo --scenario over-budget
expect 0 "$RF" demo --scenario empty
expect 0 "$RF" replay-decision "$WORK/pf.json"
expect 5 "$RF" replay-decision "$WORK/ev.jsonl"
expect 0 "$WORK/venv/bin/python" -m resultfence demo --scenario healthy

echo "== recorded GitHub REST fixtures, offline"
expect 0 "$RF" github --fixture markupsafe-tags
expect 0 "$RF" github --fixture pallets-jinja-search --bundle "$WORK/gh.json"
expect 3 "$RF" github --fixture microsoft-search-cap
expect 0 "$RF" replay-decision "$WORK/gh.json"
expect 2 "$RF" github --fixture markupsafe-tags --per-page 5

echo "== MCP without the optional SDK"
expect 1 "$RF" mcp demo
grep -q "pip install 'resultfence\[mcp\]'" "$WORK/out.txt" && echo "   ok   install hint shown" || { echo "   FAIL no install hint"; fail=1; }

if [ "${RESULTFENCE_WHEEL_MCP:-0}" = 1 ]; then
  echo "== MCP extra: fresh venv, install the wheel with [mcp] (downloads the pinned SDK)"
  "$PY" -m venv "$WORK/venv-mcp"
  "$WORK/venv-mcp/bin/python" -m pip install --quiet --disable-pip-version-check "${WHEEL}[mcp]"
  "$WORK/venv-mcp/bin/python" -c "import importlib.metadata as m; print('   mcp', m.version('mcp'))"
  RFM="$WORK/venv-mcp/bin/resultfence"
  expect 0 "$RFM" mcp demo --scenario healthy
  expect 3 "$RFM" mcp demo --scenario page-failure --evidence "$WORK/mcp-ev.jsonl"
  expect 3 "$RFM" mcp demo --scenario over-budget
  expect 0 "$RFM" mcp demo --scenario empty --protocol 2026-07-28
  expect 0 "$RFM" mcp demo-config
fi

[ "$fail" = 0 ] && echo "== wheel check passed" || { echo "== wheel check FAILED"; exit 1; }
