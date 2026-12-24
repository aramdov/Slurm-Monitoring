#!/usr/bin/env bash
# Check the working tree end to end on bcm11-headnode without touching any running dashboard.
#
#   scripts/verify.sh                 tests, then a private copy of the app with screenshots
#   scripts/verify.sh --tests-only
#   scripts/verify.sh '/jobstats?job=123' ...   screenshot these paths instead of the three pages
#
# The private copy listens on a free 127.0.0.1 port, with the recorder off, no admin token and a
# snapshot of the history DB on Weka. Only the process started here is stopped. Ports 19526
# (Hrant) and 19527 (slurm-dashboard-aram) are never used. Exit code 0 means every check passed;
# the screenshots still have to be looked at.
set -uo pipefail
cd "$(dirname "$0")/.."

TOOLS=/mnt/weka/adovlatyan/tools
WEBSHOT=${WEBSHOT:-/home/adovlatyan/scripts/webshot}
MAIN=$PWD; [[ -x .venv/bin/python ]] || MAIN=/home/adovlatyan/Slurm-Monitoring   # exported copies have no venv or DB
PY=$MAIN/.venv/bin/python; export LIVE_DB=$MAIN/data/slurm_history.db
tests_only=0
[[ ${1:-} == --tests-only ]] && { tests_only=1; shift; }
pages=("$@"); ((${#pages[@]})) || pages=(/ /usage /jobstats)

run=$(mktemp -d "$TOOLS/headless-chromium/tmp/verify-$(date +%Y%m%d-%H%M%S)-XXXX")   # mode 700
mkdir "$run"/{logs,shots,tmp}
server=
cleanup() {
  [[ -n ${tests:-} ]] && wait "$tests" 2>/dev/null
  [[ -n $server ]] && kill "$server" 2>/dev/null && wait "$server" 2>/dev/null
  rm -rf "$run/tmp" "$run"/history.db*
}
trap cleanup EXIT

export TMPDIR=$run/tmp PYTHONDONTWRITEBYTECODE=1 SLURM_DASHBOARD_DISABLE_RECORDER=1
export NODE_PATH=$TOOLS/node/node_modules PY run
fail=0

# One process per file, 6 at a time. TZ=UTC: test_gpu_refresh.cjs expects UTC dates.
one() {
  local name; name=$(basename "$1"); local log=$run/logs/$name.log
  case $1 in
    *.py)      "$PY" -m unittest discover -s tests -p "$name" ;;
    static/*)  node --check "$1" ;;
    *)         TZ=UTC node "$1" ;;
  esac >"$log" 2>&1 && echo "ok   $1" || { echo "FAIL $1  ($log)"; tail -5 "$log" | sed 's/^/     /'; }
}
export -f one
run_tests() {
  printf '%s\n' tests/test_*.py tests/test_*.js tests/test_*.cjs static/*.js |
    xargs -P 6 -I{} bash -c 'one "$1"' _ {} >"$run/logs/summary.txt"
}
report_tests() {
  echo "== tests"
  grep -v '^ok ' "$run/logs/summary.txt"
  echo "$(grep -c '^ok ' "$run/logs/summary.txt") passed, $(grep -c '^FAIL' "$run/logs/summary.txt") failed"
  # Every test file must have reported; an empty summary is a failure, not a pass.
  [[ $(grep -cE '^(ok  |FAIL) ' "$run/logs/summary.txt") -eq $(ls tests/test_*.{py,js,cjs} static/*.js | wc -l) ]] || fail=1
  grep -q '^FAIL' "$run/logs/summary.txt" && fail=1
}
if ((tests_only)); then run_tests; report_tests; exit $fail; fi
run_tests &   # runs while the private copy starts
tests=$!

echo "== private copy of the app"
export SLURM_DASHBOARD_DB=$run/history.db
"$PY" - <<'PYEOF' || { echo "FAIL database snapshot or migration"; exit 1; }
import os, sqlite3
src = sqlite3.connect(f"file:{os.environ['LIVE_DB']}?mode=ro", uri=True)
dst = sqlite3.connect(os.environ["SLURM_DASHBOARD_DB"])
src.backup(dst); dst.close(); src.close()
import history
history.init_db(os.environ["SLURM_DASHBOARD_DB"])
history.migrate_db(os.environ["SLURM_DASHBOARD_DB"])
PYEOF

# Same data sources as deploy/bcm11/run.sh, minus the admin token.
unset SLURM_DASHBOARD_ADMIN_TOKEN
export SLURM_DASHBOARD_GPU_SOURCE=prometheus SLURM_DASHBOARD_PROMETHEUS_URL=http://127.0.0.1:9090
export SLURM_DASHBOARD_PROMETHEUS_SCRAPE_SEC=30 SLURM_DASHBOARD_BUILD="verify copy"
export SLURM_DASHBOARD_SLURM_BIN=/cm/local/apps/slurm/25.05/bin
export PATH=$SLURM_DASHBOARD_SLURM_BIN:$PATH SLURM_CONF=/cm/shared/apps/slurm/etc/slurm/slurm.conf
port=$("$PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
"$PY" -m gunicorn --workers 1 --threads 4 --timeout 120 --worker-tmp-dir /dev/shm \
  --bind "127.0.0.1:$port" --access-logfile "$run/logs/access.log" app:app >"$run/logs/server.log" 2>&1 &
server=$!
for _ in {1..40}; do curl -fsS "http://127.0.0.1:$port/api/build" 2>/dev/null | grep -q "verify copy" && break; sleep 0.25; done
if ! kill -0 "$server" 2>/dev/null; then echo "FAIL server did not start"; tail -15 "$run/logs/server.log"; exit 1; fi

echo "== pages"
shots=()
for i in "${!pages[@]}"; do   # one browser per page, at the same time
  ready=()   # /usage can take over 6 s to load while the tests run; never screenshot its spinner
  [[ ${pages[i]} == /usage* ]] && ready=(--wait-for 'body:has(.sidebar-table):not(:has(.loading-overlay.visible))')
  "$WEBSHOT" "http://127.0.0.1:$port${pages[i]}" --out "$run/shots" --settle 6 "${ready[@]}" \
    --size 1440x900 --size 1024x768 >"$run/logs/page$i.log" 2>&1 &
  shots+=($!)
done
for i in "${!pages[@]}"; do wait "${shots[i]}" || fail=1; cat "$run/logs/page$i.log"; done
wait "$tests"; report_tests
if grep -E 'Traceback|Error' "$run/logs/server.log"; then echo "FAIL server log has errors"; fail=1; fi

((fail)) && echo "RESULT: FAIL" || echo "RESULT: checks passed. Now look at the PNGs in $run/shots"
exit $fail
