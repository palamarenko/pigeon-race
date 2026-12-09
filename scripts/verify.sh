#!/usr/bin/env bash
# End-to-end check from a clean clone, the way a reviewer would run it:
#   1. clone the repo into an empty temp folder
#   2. docker compose up (app + Postgres + simulator), wait until healthy
#   3. unit + scenario tests inside the app container
#   4. play races over HTTP and compare with the simulator's truth
#   5. docker compose down + up, check the stored results survived
# Usage: ./scripts/verify.sh [repo-path-or-url]   (default: this repo)
set -euo pipefail

SRC="${1:-$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel)}"
WORK="$(mktemp -d)"
PROJECT="pigeon-verify-$$"
export COMPOSE_PROJECT_NAME="$PROJECT"

cleanup() {
  (cd "$WORK/repo" 2>/dev/null && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
  rm -rf "$WORK"
}
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }

step "clone $SRC"
git clone --quiet "$SRC" "$WORK/repo"
cd "$WORK/repo"

step "docker compose up"
# The app's host port may be busy on the reviewer's machine: publish it on a random one.
cat > compose.verify.yml <<'EOF'
services:
  app:
    ports: !override
      - "0:8000"
EOF
COMPOSE="docker compose -f docker-compose.yml -f compose.verify.yml"
$COMPOSE up -d --build --wait

step "tests inside the container"
$COMPOSE exec -T app python -m pytest -q

step "simulated races over HTTP (truth vs app)"
RACES=()
for seed in 1 2 3; do
  line="$($COMPOSE exec -T -e APP_URL=http://localhost:8000 app python -m simulator.run --once --seed "$seed" | head -n 1)"
  echo "$line"
  echo "$line" | grep -q '"match": true'
  RACES+=("$(echo "$line" | sed -E 's/.*"race_id": "([^"]+)".*/\1/')")
done

results() { $COMPOSE exec -T app python -c "import urllib.request,sys; print(urllib.request.urlopen('http://localhost:8000/races/'+sys.argv[1]+'/results').read().decode())" "$1"; }
BEFORE="$(for r in "${RACES[@]}"; do results "$r"; done)"

step "docker compose down + up: data must survive"
$COMPOSE down
$COMPOSE up -d --wait
AFTER="$(for r in "${RACES[@]}"; do results "$r"; done)"
[ "$BEFORE" = "$AFTER" ] || { echo "results changed after restart"; exit 1; }
echo "results identical after restart"

step "simulator service is sending events"
$COMPOSE logs simulator | tail -n 3

printf '\nALL CHECKS PASSED\n'
