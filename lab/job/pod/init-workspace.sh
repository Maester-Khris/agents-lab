#!/bin/sh
# Runs before every launch: the repo always starts at the base commit, cloned from the bundle staged from the task pack.
# The repo travels as a git bundle and its origin remote is removed immediately so the pod cannot push anywhere.
# When RUN_ID is set and differs from $WORK/.run-id (or no marker exists), $WORK is wiped first so a new run inherits nothing.
# When RUN_ID matches or is unset, commits and edits left in the repo are saved to the results folder before resetting.
set -eu
work="${WORK:-/work}" ref="${REF:-/ref}" results="${RESULTS:-/job}"
base="${BASE:-}"
if [ -z "$base" ] && [ -f "$ref/pack/BASE" ]; then
  IFS= read -r base < "$ref/pack/BASE" || true
  base="$(printf '%s' "$base" | tr -d '\r' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
fi
if [ -z "$base" ]; then
  echo "init-workspace: base commit not set (set BASE or provide $ref/pack/BASE)" >&2
  exit 1
fi
run_id="${RUN_ID:-}"
if [ -n "$run_id" ]; then
  marker="$work/.run-id"
  current_id=""
  if [ -f "$marker" ] && [ ! -L "$marker" ]; then
    IFS= read -r current_id < "$marker" || true
  fi
  if [ "$current_id" != "$run_id" ]; then
    if [ -d "$work" ]; then
      find -P "$work" -mindepth 1 -type d -exec chmod u+rwx -- {} \;
      find -P "$work" -mindepth 1 -delete
    fi
    mkdir -p "$work"
    printf '%s\n' "$run_id" > "$marker"
  fi
fi
mkdir -p "$work/home"
if [ ! -d "$work/repo/.git" ]; then
  git clone --quiet "$ref/repo.bundle" "$work/repo"
  git -C "$work/repo" remote remove origin
fi
cd "$work/repo"
git config user.name "Mr. Khris-agents"
git config user.email "99334316+Maester-Khris@users.noreply.github.com"
# A fresh clone of the bundle may have no HEAD yet: nothing to save.
if [ -d "$results" ] && git rev-parse --quiet --verify HEAD >/dev/null; then
  if [ -n "$(git rev-list "$base..HEAD")" ]; then
    git format-patch --stdout "$base..HEAD" > "$results/earlier-commits.patch"
  fi
  if ! git diff --quiet HEAD; then
    git diff --binary HEAD > "$results/earlier-uncommitted.patch"
  fi
fi
git checkout --quiet -f -B tmp/agent-work "$base"
git clean --quiet -fd
echo "workspace ready at $(git rev-parse --short HEAD) on $(git rev-parse --abbrev-ref HEAD)"
