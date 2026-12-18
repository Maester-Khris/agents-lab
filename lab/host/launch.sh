#!/usr/bin/env bash
# Launch both researchers (rating, questions):  host/launch.sh MINUTES [MAX_REQUESTS_PER_RESEARCHER]
# Needs the cluster set up and job/ mounted (README). DRY=1 only prints the jobs it would apply.
set -eu

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/host/run_config.py" render
python3 "$ROOT/host/run_config.py" check
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
  echo "usage: $0 MINUTES(30-360) [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
fi

minutes="$1"
requests="${2-300}"
if ! [[ "$minutes" =~ ^[0-9]+$ && "$requests" =~ ^[0-9]+$ ]] || [ "$minutes" -lt 30 ] || [ "$minutes" -gt 360 ]; then
  echo "usage: $0 MINUTES(30-360) [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
fi

agent_model="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["agent_model"])' "$ROOT/job/run.json")"
agent_model_questions="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["agent_model_questions"])' "$ROOT/job/run.json")"
segment_min="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["segment_min"])' "$ROOT/job/run.json")"
max_calls="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["max_calls"])' "$ROOT/job/run.json")"

max_rows="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["max_rows_per_hour"])' "$ROOT/job/run.json")"

render_lane() {
  local lane="$1" db="$2" model="$3"
  sed -e "s|__LANE__|$lane|g" \
      -e "s|__REDIS_DB__|$db|g" \
      -e "s|__MINUTES__|$minutes|g" \
      -e "s|__HOURS__|$(awk "BEGIN{printf \"%.2f\", $minutes/60}")|g" \
      -e "s|__DEADLINE__|$((minutes * 60 + 1200))|g" \
      -e "s|__AGENT_MODEL__|$model|g" \
      -e "s|__SEGMENT_MIN__|$segment_min|g" \
      -e "s|__MAX_CALLS__|$max_calls|g" \
      -e "s|__MAX_ROWS__|$max_rows|g" "$ROOT/job/k8s/60-job.yaml"
}

render() {
  render_lane rating 0 "$agent_model"
  printf '\n---\n'
  render_lane questions 1 "$agent_model_questions"
  printf '\n'
}

if [ -n "${DRY:-}" ]; then
  render
  exit 0
fi

# A paid researcher model uses none of the free daily requests.
if [[ "$agent_model" == *:free || "$agent_model_questions" == *:free ]]; then
  python3 "$ROOT/host/quota.py" --need "$((2 * requests))"
fi

for lane in rating questions; do
  active="$(kubectl -n triage get job "research-$lane" -o 'jsonpath={.status.active}' 2>/dev/null || true)"
  if [ -n "$active" ] && [ "$active" != "0" ]; then
    echo "refusing: research-$lane is still active" >&2
    exit 1
  fi
done

run_stamp="$(date +%Y-%m-%d-%H%M%S)"
for lane in rating questions; do
  results="$ROOT/job/results-$lane"
  if [ -e "$results/ledger.jsonl" ] || [ -e "$results/REPORT.md" ] || [ -e "$results/results.jsonl" ]; then
    mkdir -p "$ROOT/host/runs/$run_stamp"
    mv "$results" "$ROOT/host/runs/$run_stamp/results-$lane"
  fi
  mkdir -p "$results/inbox"
  [ -e "$results/progress.md" ] || echo "STATUS: NOT_STARTED" > "$results/progress.md"
done

kubectl -n triage delete job research-rating research-questions --ignore-not-found
export RUN_MINUTES="$minutes" MAX_RUNNER_REQUESTS="$requests"
"$ROOT/host/director.py" start
render | kubectl apply -f -
"$ROOT/host/director.py" watch
"$ROOT/host/director.py" finish
