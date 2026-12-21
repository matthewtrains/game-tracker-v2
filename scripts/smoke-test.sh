#!/usr/bin/env bash
# Starts the built image the way a user would and checks the things that only
# show up in a real container: gunicorn boot, the /data volume, upgrades,
# demo-mode isolation, the baked-in version and the health check.
set -euo pipefail
IMAGE="${1:-game-tracker:ci}"
DATA="$(mktemp -d)"
PORT=8089
B="http://127.0.0.1:${PORT}"

cleanup() { docker rm -f gt-smoke >/dev/null 2>&1 || true; }
trap cleanup EXIT

start() {  # start <extra docker args...>
  cleanup
  docker run -d --name gt-smoke -p "${PORT}:8080" -v "${DATA}:/data" -e TZ=America/New_York "$@" "$IMAGE" >/dev/null
  for _ in $(seq 1 40); do
    if curl -fsS "$B/api/health" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo "container did not become healthy"; docker logs gt-smoke; exit 1
}
json() { python3 -c "import sys,json; d=json.load(sys.stdin); print($1)"; }

echo "== 1. fresh start, no RAWG key"
start
curl -fsS "$B/" | grep -q "Game Tracker"
curl -fsS "$B/static/app.js" >/dev/null
test "$(curl -fsS "$B/api/config" | json "d['rawg_enabled'], d['demo_mode']")" = "False False"
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/search?q=zelda")" = "503"
test "$(docker exec gt-smoke date +%Z)" != "UTC"          # TZ is honoured
curl -fsS -X POST "$B/api/games" -H 'Content-Type: application/json' \
  -d '{"title":"Smoke Test Game","list":"playing","price_paid":10}' >/dev/null
curl -fsS -X POST "$B/api/games/1/sessions" -H 'Content-Type: application/json' -d '{"hours":2}' >/dev/null
test -f "${DATA}/gametracker.db"
test -d "${DATA}/covers"
curl -fsS "$B/api/version" | json "d['commit'], d['build_date']"
test "$(curl -fsS "$B/api/version" | json "d['commit'] != 'dev'")" = "True"

echo "== 2. restart: data survives"
start
test "$(curl -fsS "$B/api/games" | json "[(g['title'], g['played_minutes']) for g in d['games']]")" = "[('Smoke Test Game', 120)]"

echo "== 3. upgrade: a database missing newer columns is migrated in place"
cleanup
docker run --rm -v "${DATA}:/data" "$IMAGE" python -c "
import sqlite3
c = sqlite3.connect('/data/gametracker.db')
c.execute('ALTER TABLE games DROP COLUMN base_price')
c.execute('ALTER TABLE games DROP COLUMN edition')
c.execute('ALTER TABLE games DROP COLUMN store')
c.execute('DROP TABLE IF EXISTS trash')
c.commit()"
start
test "$(curl -fsS "$B/api/games" | json "[(g['title'], g['price_paid'], g['base_price'], g['edition'], g['store']) for g in d['games']]")" = "[('Smoke Test Game', 10.0, None, None, None)]"
test "$(curl -fsS "$B/api/trash" | json "d['items']")" = "[]"
docker logs gt-smoke 2>&1 | grep -q "Database upgraded"

echo "== 4. demo mode: fictional data only, real volume untouched"
cleanup
before="$(cd "$DATA" && sudo find . -type f -exec sha256sum {} + | sort)"
start -e DEMO_MODE=true
test "$(curl -fsS "$B/api/games" | json "len(d['games']), any(g['title'] == 'Smoke Test Game' for g in d['games'])")" = "5 False"
curl -fsS "$B/covers/demo-emberfall.svg" | grep -q "<svg"
curl -fsS -X POST "$B/api/games" -H 'Content-Type: application/json' -d '{"title":"Demo scratch"}' >/dev/null
curl -fsS -X DELETE "$B/api/games/1" >/dev/null
# exactly one seeding even with several workers (--preload)
test "$(curl -fsS "$B/api/events" | json "len(d['events'])")" = "1"
after="$(cd "$DATA" && sudo find . -type f -exec sha256sum {} + | sort)"
test "$before" = "$after"

echo "== 5. back to normal mode: real data still there; Docker health check passes"
start
test "$(curl -fsS "$B/api/games" | json "[g['title'] for g in d['games']]")" = "['Smoke Test Game']"
for _ in $(seq 1 30); do
  status="$(docker inspect -f '{{.State.Health.Status}}' gt-smoke)"
  [ "$status" = "healthy" ] && break
  sleep 2
done
test "$status" = "healthy"
curl -fsS "$B/api/backup" -o "$DATA/../gt-backup.zip" && python3 -c "import zipfile,sys; assert 'gametracker.db' in zipfile.ZipFile(sys.argv[1]).namelist()" "$DATA/../gt-backup.zip"
curl -fsS "$B/calendar.ics" | grep -q "BEGIN:VCALENDAR"
curl -fsS "$B/api/changelog" | json "d['version']" | grep -q '^[0-9]'

echo "== 5b. 1.6.0: trash round trip, backups folder, purchase, PWA files"
curl -fsS -X PATCH "$B/api/games/1/purchase" -H 'Content-Type: application/json' \
  -d '{"purchase_date":"2026-11-01","store":"Target","format":"physical"}' >/dev/null
curl -fsS -X DELETE "$B/api/games/1" >/dev/null
test "$(curl -fsS "$B/api/games" | json "len(d['games'])")" = "0"
TID="$(curl -fsS "$B/api/trash" | json "d['items'][0]['id']")"
curl -fsS -X POST "$B/api/trash/${TID}/restore" >/dev/null
test "$(curl -fsS "$B/api/games" | json "[(g['title'], g['played_minutes'], g['store'], g['format']) for g in d['games']]")" = "[('Smoke Test Game', 120, 'Target', 'physical')]"
NAME="$(curl -fsS -X POST "$B/api/backups/run" | json "d['name']")"
docker exec gt-smoke test -f "/data/backups/${NAME}"
test "$(curl -fsS "$B/api/backups" | json "d['enabled'] and bool(d['last_ok']) and any(b['name'] == '${NAME}' for b in d['backups'])")" = "True"
curl -fsS "$B/api/backups/${NAME}" -o "$DATA/../gt-auto.zip" && python3 -c "import zipfile,sys; assert 'gametracker.db' in zipfile.ZipFile(sys.argv[1]).namelist()" "$DATA/../gt-auto.zip"
test "$(curl -fsS -X POST "$B/api/games/1/move" -H 'Content-Type: application/json' -d '{"list":"completed"}' | json "d['game']['list'], bool(d['game']['completed_at'])")" = "completed True"
curl -fsS "$B/static/style.css" | grep -q 'progress.complete'
curl -fsS -X POST "$B/api/games/1/move" -H 'Content-Type: application/json' -d '{"list":"playing"}' >/dev/null
curl -fsS "$B/api/stats/spending" | json "d['by_format']" >/dev/null
curl -fsS "$B/api/health/sources" | json "len(d['sources'])" | grep -qx 6
curl -fsSI "$B/sw.js" | grep -qi '^service-worker-allowed: /'
curl -fsS "$B/static/manifest.webmanifest" | json "d['start_url']" | grep -qx /
curl -fsS -o /dev/null "$B/static/icons/icon-512.png"

echo "== 6. password on: locked without sign-in, health check still open, sign-in works"
start -e APP_PASSWORD=smoke-secret
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/games")" = "401"
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/calendar.ics")" = "401"
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/trash")" = "401"
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/sw.js")" = "200"                       # the app shell can install before sign-in
test "$(curl -s -o /dev/null -w '%{http_code}' "$B/static/manifest.webmanifest")" = "200"
test "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/api/login" -H 'Content-Type: application/json' -d '{"password":"nope"}')" = "401"
JAR="$(mktemp)"
curl -fsS -c "$JAR" -X POST "$B/api/login" -H 'Content-Type: application/json' -d '{"password":"smoke-secret"}' >/dev/null
test "$(curl -fsS -b "$JAR" "$B/api/games" | json "[g['title'] for g in d['games']]")" = "['Smoke Test Game']"
echo "Smoke test passed."
