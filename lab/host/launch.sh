#!/usr/bin/env bash
# Launch one researcher per lane of a task pack:  host/launch.sh PACK_DIR [MINUTES] [MAX_REQUESTS_PER_RESEARCHER]
# Needs the cluster set up and job/ mounted. DRY=1 only prints the jobs it would apply.
# Ends with a verdict; exit codes: 0 a lane passed, 1 none passed, 2 a lane did no work or the check could not run.
set -eu

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Validate arguments before running config checks or touching state so bad calls fail with no side effects.
if [ "$#" -lt 1 ] || [ "$#" -gt 3 ]; then
  echo "usage: $0 PACK_DIR [MINUTES(1-360)] [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
fi

PACK_DIR="$1"
if [ ! -d "$PACK_DIR" ] || [ ! -f "$PACK_DIR/task.json" ]; then
  echo "usage: $0 PACK_DIR [MINUTES(1-360)] [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
fi

pack_info="$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import taskpack
try:
    p = taskpack.load(sys.argv[2])
except Exception as exc:
    print(exc, file=sys.stderr)
    sys.exit(2)
print(p.namespace)
print(p.caps.minutes)
print(p.caps.runner_requests)
print(" ".join(l.name for l in p.lanes))
' "$ROOT/job/wrapper" "$PACK_DIR")" || {
  echo "usage: $0 PACK_DIR [MINUTES(1-360)] [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
}

{
  IFS= read -r namespace
  IFS= read -r default_minutes
  IFS= read -r default_requests
  IFS= read -r lanes_str
} <<< "$pack_info"

read -r -a lanes <<< "$lanes_str"

minutes="${2:-$default_minutes}"
requests="${3:-$default_requests}"
if ! [[ "$minutes" =~ ^[0-9]+$ && "$requests" =~ ^[0-9]+$ ]] || [ "$minutes" -lt 1 ] || [ "$minutes" -gt 360 ] || [ "$requests" -lt 1 ]; then
  echo "usage: $0 PACK_DIR [MINUTES(1-360)] [MAX_REQUESTS_PER_RESEARCHER]" >&2
  exit 2
fi

python3 "$ROOT/host/run_config.py" render
python3 "$ROOT/host/run_config.py" check --pack "$PACK_DIR"

read -r segment_min max_calls max_rows < <(python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
print(d["segment_min"], d["max_calls"], d["max_rows_per_hour"])
' "$ROOT/job/run.json")

lane_models=()
for lane in "${lanes[@]}"; do
  model="$(python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get("agent_models", {}).get(sys.argv[2]) or d["agent_model"])
' "$ROOT/job/run.json" "$lane")"
  lane_models+=("$model")
done

hours="$(awk "BEGIN{printf \"%.2f\", $minutes/60}")"
deadline="$((minutes * 60 + 1200))"
run_stamp="$(date +%Y-%m-%d-%H%M%S)"
run_id="${run_stamp}-$(python3 -c 'import secrets; print(f"{secrets.randbelow(10**12):012d}")')"

render_lane() {
  local lane="$1" db="$2" model="$3"
  sed -e "s|__LANE__|$lane|g" \
      -e "s|__REDIS_DB__|$db|g" \
      -e "s|__MINUTES__|$minutes|g" \
      -e "s|__HOURS__|$hours|g" \
      -e "s|__DEADLINE__|$deadline|g" \
      -e "s|__AGENT_MODEL__|$model|g" \
      -e "s|__SEGMENT_MIN__|$segment_min|g" \
      -e "s|__MAX_CALLS__|$max_calls|g" \
      -e "s|__MAX_ROWS__|$max_rows|g" \
      -e "s|__RUN_ID__|$run_id|g" \
      -e "s|__NAMESPACE__|$namespace|g" "$ROOT/job/k8s/60-job.yaml"
}

render() {
  local i
  for i in "${!lanes[@]}"; do
    if [ "$i" -gt 0 ]; then
      printf '\n---\n'
    fi
    # Each lane uses its 0-based index as its Redis database so lanes stay isolated.
    render_lane "${lanes[$i]}" "$i" "${lane_models[$i]}"
  done
  printf '\n'
}

if [ -n "${DRY:-}" ]; then
  render
  exit 0
fi

# A paid researcher model uses none of the free daily requests.
needs_quota=0
for model in "${lane_models[@]}"; do
  if [[ "$model" == *:free ]]; then
    needs_quota=1
    break
  fi
done
if [ "$needs_quota" -eq 1 ]; then
  python3 "$ROOT/host/quota.py" --need "$((${#lanes[@]} * requests))"
fi

for lane in "${lanes[@]}"; do
  active="$(kubectl -n "$namespace" get job "research-$lane" -o 'jsonpath={.status.active}' 2>/dev/null || true)"
  if [ -n "$active" ] && [ "$active" != "0" ]; then
    echo "refusing: research-$lane is still active" >&2
    exit 1
  fi
done

for lane in "${lanes[@]}"; do
  results="$ROOT/job/results-$lane"
  # Move any prior run artifacts (a stale patch could be graded as the new run's work, and a stale run.json holds an expired deadline).
  move_run=0
  for marker in ledger.jsonl REPORT.md results.jsonl final.patch verdict.json .agent-state; do
    if [ -e "$results/$marker" ] || [ -L "$results/$marker" ]; then
      move_run=1
      break
    fi
  done
  if [ "$move_run" -eq 1 ]; then
    mkdir -p "$ROOT/host/runs/$run_stamp"
    mv "$results" "$ROOT/host/runs/$run_stamp/results-$lane"
  fi
  mkdir -p "$results/inbox"
  [ -e "$results/progress.md" ] || echo "STATUS: NOT_STARTED" > "$results/progress.md"
done

python3 "$ROOT/host/run_config.py" stage "$PACK_DIR"

job_names=()
for lane in "${lanes[@]}"; do
  job_names+=("research-$lane")
done
kubectl -n "$namespace" delete job "${job_names[@]}" --ignore-not-found

export RUN_MINUTES="$minutes" MAX_RUNNER_REQUESTS="$requests"
"$ROOT/host/director.py" --pack "$PACK_DIR" start
render | kubectl -n "$namespace" apply -f -
"$ROOT/host/director.py" --pack "$PACK_DIR" watch
"$ROOT/host/director.py" --pack "$PACK_DIR" finish
python3 "$ROOT/host/verdict.py" "$PACK_DIR"
