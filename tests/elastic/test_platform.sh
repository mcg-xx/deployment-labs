#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT
fail() { echo "FAIL: $*" >&2; exit 1; }

test_limit() (
  local system=$1 kernel=$2 value=$3 expected=$4 read_status=${5:-0} status=0
  uname() {
    case "$1" in -s) echo "$system" ;; -r) echo "$kernel" ;; *) return 99 ;; esac
  }
  sysctl() {
    [[ "$system" != Darwin ]] || fail 'macOS unexpectedly queried a local Linux limit'
    [[ "$*" == '-n vm.max_map_count' ]] || fail 'kernel check must only read the limit'
    printf '%s\n' "$value"
    return "$read_status"
  }
  checkmaxmapcount > "$TMP/output" 2>&1 || status=$?
  [[ "$status" == "$expected" ]] || fail "$system/$kernel limit '$value' returned $status: $(cat "$TMP/output")"
  if [[ "$status" != 0 ]]; then
    grep -Fq 'vm.max_map_count >= 1048576' "$TMP/output" || fail 'missing minimum diagnostic'
    if is_wsl; then
      grep -Fq 'wsl -d docker-desktop -u root -- sysctl -w vm.max_map_count=1048576' "$TMP/output" || fail 'missing Docker Desktop instructions'
    elif grep -Fq docker-desktop "$TMP/output"; then
      fail 'native Linux received WSL instructions'
    fi
  fi
)

for kernel in 6.8.0-generic 6.6.87.2-microsoft-standard-WSL2 5.15.90.1-microsoft-standard; do
  test_limit Linux "$kernel" 1048576 0
  test_limit Linux "$kernel" 2097152 0
  test_limit Linux "$kernel" 1048575 1
  test_limit Linux "$kernel" 262144 1
  test_limit Linux "$kernel" '' 1
  test_limit Linux "$kernel" invalid 1
  test_limit Linux "$kernel" 1048576 1 1
done
test_limit Linux 4.4.0-Microsoft '' 1 1
test_limit Darwin 24.0.0 '' 0

(
  uname() { printf '6.6.87.2-microsoft-standard-WSL2\n'; }
  docker() { return 1; }
  if (checkdocker) > "$TMP/docker-output" 2>&1; then fail 'unavailable Docker passed'; fi
  grep -Fq 'WSL Integration' "$TMP/docker-output" || fail 'missing WSL integration guidance'
)

(
  VERSION=9.1.2
  WORKDIR="$TMP/must-not-exist"
  checkdocker() { return 1; }
  checkmaxmapcount() { touch "$TMP/kernel-checked"; }
  if (stack "$VERSION") > "$TMP/stack-output" 2>&1; then fail 'stack ignored Docker failure'; fi
  [[ ! -e "$TMP/kernel-checked" && ! -e "$WORKDIR" ]] || fail 'stack did work before checking Docker'
)

echo 'All platform prerequisite tests passed.'
