#!/usr/bin/env bash
# Run each existing suite from its own directory so its test modules resolve locally.
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
test_home=$(mktemp -d)
trap 'rm -rf -- "$test_home"' EXIT
export HOME=$test_home
unset WORKDIR CRIBL_WORKDIR ELASTIC_WORKDIR

echo 'Running shared server and port reservation tests'
python3 -m unittest discover -s tests
for lab in cribl-lab elastic-lab; do
  (
    cd "$lab"
    echo "Running $lab tests"
    python3 -m unittest discover -s tests
    node --test tests/test_*.js
    for script in tests/test_*.sh; do
      bash "$script"
    done
  )
done
