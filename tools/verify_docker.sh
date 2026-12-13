#!/usr/bin/env bash
# Full verification of the running Docker Compose stack (run on the Docker host,
# from the project directory, after `docker compose up --build -d`).
#   bash tools/verify_docker.sh
# Writes every output to docs/verification_logs/docker/ and prints a summary.
# Requires python3 on the host (stdlib only) for the official scripts.
set -u
export PYTHONUNBUFFERED=1   # keep drill output and the child duplication_check output in order
cd "$(dirname "$0")/.."
OUT=docs/verification_logs/docker
mkdir -p "$OUT"
API=http://localhost:8080
WORLD=http://localhost:9210
TOKEN=${RELAY_API_TOKEN:-relay-demo-token}
SUMMARY="$OUT/00_summary.txt"
: > "$SUMMARY"
note() { echo "$*" | tee -a "$SUMMARY"; }
run() { # run <name> <command...>: tee output to $OUT/<name>.txt, record exit code
  local name=$1; shift
  echo "== $name: $*"
  ( "$@" ) 2>&1 | tee "$OUT/$name.txt"
  local rc=${PIPESTATUS[0]}
  note "$name exit=$rc"
  return 0
}

note "started $(date -Iseconds) on $(. /etc/os-release; echo "$PRETTY_NAME")"
note "$(docker version --format 'docker engine {{.Server.Version}}') / $(docker compose version --short 2>/dev/null | sed 's/^/compose /')"

run 01_compose_ps docker compose ps
run 02_ai_env_api_vs_worker sh -c '
  for s in api worker; do echo "[$s]"; docker compose exec -T $s sh -c "env | grep ^RELAY_AI_ | grep -v API_KEY | sort"; done'
run 03_ollama_models docker compose exec -T ollama ollama list
run 04_llm_probe_from_worker docker compose exec -T worker sh -c 'python tools/llm_probe.py --base-url "$RELAY_AI_BASE_URL" --model "$RELAY_AI_MODEL" --api-key "$RELAY_AI_API_KEY"'
run 05_health_and_ai_status sh -c "curl -s $API/health; echo; curl -s -H 'Authorization: Bearer $TOKEN' $API/ai/status; echo"
run 06_smoke_test python3 scripts/smoke_test.py --url $API --token "$TOKEN" --world $WORLD
run 07_scenarios env DEMO_WAIT_SECONDS=300 python3 tools/demo_scenarios.py --api $API --world $WORLD --token "$TOKEN" --only 1,2,3,4,5,7,8
run 08_drill_delay python3 tools/kill_resume_drill.py --docker --api $API --world $WORLD --token "$TOKEN" --point delay
run 09_drill_inflight python3 tools/kill_resume_drill.py --docker --api $API --world $WORLD --token "$TOKEN" --point inflight

# 10. history survives a full stack restart (down WITHOUT -v keeps the pgdata volume)
before=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/runs?limit=500" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))')
docker compose down >/dev/null 2>&1
docker compose up -d --wait >/dev/null 2>&1
after=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/runs?limit=500" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))')
echo "runs before restart: $before, after: $after" | tee "$OUT/10_restart_persistence.txt"
note "10_restart_persistence runs_before=$before runs_after=$after $([ "$before" = "$after" ] && [ "$before" -gt 0 ] && echo PASS || echo FAIL)"

run 11_pytest_in_image docker compose exec -T api python -m pytest -p no:cacheprovider -o addopts= -q
run 12_compose_ps_after docker compose ps
docker compose logs --no-color --tail=60 worker > "$OUT/13_worker_logs.txt" 2>&1
docker compose logs --no-color --tail=30 api > "$OUT/14_api_logs.txt" 2>&1
note "finished $(date -Iseconds)"
echo; echo "==== SUMMARY ($SUMMARY)"; cat "$SUMMARY"
