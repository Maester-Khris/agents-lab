#!/bin/sh
# Runs before every launch: the repo always starts at the base commit, cloned from the bundle the owner prepared
# (no remote, so no push is possible). Commits and edits left by an earlier run are saved to the results folder first.
set -eu
work="${WORK:-/work}" ref="${REF:-/ref}" results="${RESULTS:-/job}" base=9a45eb9
mkdir -p "$work/home"
if [ ! -d "$work/repo/.git" ]; then
  git clone --quiet "$ref/repo.bundle" "$work/repo"
  git -C "$work/repo" remote remove origin
fi
cd "$work/repo"
git config user.name "autonomous-agent"
git config user.email "agent@localhost"
# A fresh clone of the bundle has no HEAD yet: nothing to save.
if [ -d "$results" ] && git rev-parse --quiet --verify HEAD >/dev/null; then
  if [ -n "$(git rev-list "$base..HEAD")" ]; then
    git format-patch --stdout "$base..HEAD" > "$results/earlier-commits.patch"
  fi
  if ! git diff --quiet HEAD; then
    git diff --binary HEAD > "$results/earlier-uncommitted.patch"
  fi
fi
git checkout --quiet -f -B tmp/under-triage-loop "$base"
git clean --quiet -fd
echo "workspace ready at $(git rev-parse --short HEAD) on $(git rev-parse --abbrev-ref HEAD)"
