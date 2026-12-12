#!/usr/bin/env bash
# All suites run from the repository root with isolated catalogs and no live labs.
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
test_home=$(mktemp -d)
trap 'rm -rf -- "$test_home"' EXIT
export HOME=$test_home
unset WORKDIR CRIBL_WORKDIR ELASTIC_WORKDIR

echo 'Running Python tests'
python3 -m unittest discover -s tests -t .

echo 'Running dashboard tests'
shopt -s nullglob
node --test tests/test_*.js tests/*/test_*.js

echo 'Running CLI checks'
for script in deployment_labs/*/script.sh; do
  bash -n "$script"
done
for suite in tests/*/test_*.sh; do
  bash "$suite"
done
