#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
rm -rf repo
cp -R source repo
git -C repo init -q -b main
git -C repo add .
git -C repo -c user.name=example -c user.email=example@example.invalid commit -qm base
