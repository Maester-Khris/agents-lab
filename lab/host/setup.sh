#!/usr/bin/env bash
# Prepare the Minikube cluster, mount, images, manifests, and results folders for a task pack:
#   host/setup.sh PACK_DIR
# PROFILE defaults to "agent". Set DRY=1 to print each step without running any of them.
set -eu

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "$#" -ne 1 ]; then
  echo "usage: $0 PACK_DIR" >&2
  exit 2
fi

PACK_DIR="$1"
if [ ! -d "$PACK_DIR" ] || [ ! -f "$PACK_DIR/task.json" ]; then
  echo "usage: $0 PACK_DIR" >&2
  exit 2
fi

PROFILE="${PROFILE:-agent}"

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
print(" ".join(lane.name for lane in p.lanes))
' "$ROOT/job/wrapper" "$PACK_DIR")"

{
  IFS= read -r namespace
  IFS= read -r lanes_str
} <<< "$pack_info"

read -r -a lanes <<< "$lanes_str"

mount_spec="$ROOT/job:/mnt/job"
mount_log="${TMPDIR:-/tmp}/minikube-mount-$PROFILE.log"
manifests=(00-namespace 10-storage 20-redis 40-proxy 30-gate 50-networkpolicy)

if [ -n "${DRY:-}" ] && [ "${DRY:-}" != "0" ]; then
  echo "minikube start -p $PROFILE"
  echo "nohup minikube mount -p $PROFILE --uid 1000 --gid 1000 $mount_spec >$mount_log 2>&1 </dev/null &"
  echo "minikube image build -p $PROFILE -t lab-agent:local $ROOT/job/pod"
  echo "minikube image load -p $PROFILE redis:7-alpine"
  for lane in "${lanes[@]}"; do
    echo "mkdir -p $ROOT/job/results-$lane/inbox"
  done
  echo "docker network inspect $PROFILE --format '{{(index .IPAM.Config 0).Gateway}}'"
  for manifest in "${manifests[@]}"; do
    echo "sed -e s|__NAMESPACE__|$namespace|g -e s|__HOST_IP__|<HOST_IP>|g $ROOT/job/k8s/$manifest.yaml | kubectl apply -f -"
    if [ "$manifest" = "10-storage" ]; then
      for lane in "${lanes[@]}"; do
        echo "sed -e s|__NAMESPACE__|$namespace|g -e s|__LANE__|$lane|g $ROOT/job/k8s/11-lane-storage.yaml | kubectl apply -f -"
      done
    fi
  done
  echo "kubectl -n $namespace get secret omniroute-key"
  echo "$ROOT/host/launch.sh $PACK_DIR"
  exit 0
fi

minikube start -p "$PROFILE"

if ! pgrep -f "minikube mount.*$mount_spec" >/dev/null 2>&1; then
  nohup minikube mount -p "$PROFILE" --uid 1000 --gid 1000 "$mount_spec" >"$mount_log" 2>&1 </dev/null &
fi

minikube image build -p "$PROFILE" -t lab-agent:local "$ROOT/job/pod"
minikube image load -p "$PROFILE" redis:7-alpine

for lane in "${lanes[@]}"; do
  mkdir -p "$ROOT/job/results-$lane/inbox"
done

host_ip="$(docker network inspect "$PROFILE" --format '{{(index .IPAM.Config 0).Gateway}}')"
if [ -z "$host_ip" ]; then
  echo "could not determine host IP from docker network $PROFILE" >&2
  exit 1
fi

for manifest in "${manifests[@]}"; do
  sed -e "s|__NAMESPACE__|$namespace|g" \
      -e "s|__HOST_IP__|$host_ip|g" \
      "$ROOT/job/k8s/$manifest.yaml" | kubectl apply -f -
  if [ "$manifest" = "10-storage" ]; then
    for lane in "${lanes[@]}"; do
      sed -e "s|__NAMESPACE__|$namespace|g" \
          -e "s|__LANE__|$lane|g" \
          "$ROOT/job/k8s/11-lane-storage.yaml" | kubectl apply -f -
    done
  fi
done

if ! kubectl -n "$namespace" get secret omniroute-key >/dev/null 2>&1; then
  echo "Missing secret omniroute-key in namespace $namespace. Create it with:"
  echo "  kubectl -n $namespace create secret generic omniroute-key --from-file=key=<router key file>"
  exit 3
fi

echo "Setup complete. Launch with:"
echo "  $ROOT/host/launch.sh $PACK_DIR"
