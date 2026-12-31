#!/usr/bin/env bash
# Prepare the 30-trial live benchmark without calling a model.
#
#   bash prepare.sh COMMIT
#
# Clones ResultFence at COMMIT into checkout/, creates venv/ with the MCP SDK, runs the offline
# benchmark into offline/ and writes the live plan into live/. Nothing here needs an API key or
# spends money. Re-running refuses to overwrite an earlier preparation.
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
COMMIT="${1:?usage: bash prepare.sh COMMIT}"
REPO=https://github.com/patibandlavenkatamanideep/ResultFence.git
PY="${PYTHON:-python3}"

for d in checkout venv offline live; do
  [ ! -e "$KIT/$d" ] || { echo "$KIT/$d exists: this kit is already prepared" >&2; exit 1; }
done

git clone -q "$REPO" "$KIT/checkout"
git -C "$KIT/checkout" checkout -q --detach "$COMMIT"
head="$(git -C "$KIT/checkout" rev-parse HEAD)"
git -C "$KIT/checkout" merge-base --is-ancestor "$head" origin/main || { echo "$head is not on origin/main" >&2; exit 1; }
[ -z "$(git -C "$KIT/checkout" status --porcelain)" ] || { echo "checkout is not clean" >&2; exit 1; }

"$PY" -m venv "$KIT/venv"
"$KIT/venv/bin/python" -m pip install -q --disable-pip-version-check -e "$KIT/checkout[mcp]"

cd "$KIT/checkout"
"$KIT/venv/bin/python" scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out "$KIT/offline" --no-timings
"$KIT/venv/bin/python" scripts/run_benchmark.py live-plan --plan benchmarks/pagination-v1/plan.json --out "$KIT/live"

"$KIT/venv/bin/python" -I - "$KIT" "$head" <<'EOF'
import hashlib, importlib.metadata as m, json, platform, shutil, subprocess, sys
kit, head = sys.argv[1], sys.argv[2]
plan = open(f"{kit}/checkout/benchmarks/pagination-v1/plan.json", "rb").read()
claude = shutil.which("claude")
version = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout.split()[0] if claude else None
record = {
    "commit": head,
    "plan_sha256": hashlib.sha256(plan).hexdigest(),
    "python": platform.python_version(),
    "mcp": m.version("mcp"),
    "claude_code_found": version,
    "claude_code_pinned": "2.1.322",
}
json.dump(record, open(f"{kit}/kit.json", "w"), indent=1)
print(json.dumps(record))
EOF
echo "prepared: $KIT (no model was called)"
