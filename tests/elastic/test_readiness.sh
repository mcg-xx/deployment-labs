#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT
fail() { echo "FAIL: $*" >&2; exit 1; }

test_spinner() (
  local pid
  (exit 0) &
  pid=$!
  wait "$pid"
  # A process listing may contain the completed PID in unrelated arguments.
  ps() { printf 'unrelated command %s\nanother command %s\n' "$pid" "$pid"; }
  sleep() { fail 'spinner waited for a completed worker'; }
  spinner "$pid" 'completed worker' >/dev/null
)

test_health() (
  local function_name=$1 mode=$2 status=0 healthy=green
  [[ "$function_name" != checkfleet ]] || healthy=HEALTHY
  WORKDIR="$TMP/$function_name-$mode"
  mkdir "$WORKDIR"
  PASSWD=test-password
  # Advance the worker clock without slowing down the regression suite.
  sleep() { SECONDS=$((SECONDS + 120)); }
  spinner() { wait "$1" || :; }
  curl() {
    [[ " $* " == *' --connect-timeout 5 '* && " $* " == *' --max-time 10 '* ]] || fail 'missing request timeout'
    printf 'request\n' >> "$WORKDIR/calls"
    case "$mode" in
      healthy) printf '{"status":"%s"}\n' "$healthy" ;;
      unready) printf '{"status":"red","name":"%s"}\n' "$healthy" ;;
      malformed) printf 'not JSON\n' ;;
      network) return 7 ;;
      partial) printf '{"status":"%s"}\n' "$healthy"; return 28 ;;
    esac
  }
  ("$function_name") > "$WORKDIR/output" 2>&1 || status=$?
  [[ $(wc -l < "$WORKDIR/calls") == 1 ]] || fail "$function_name $mode did not stop at its deadline"
  if [[ "$mode" == healthy ]]; then
    [[ "$status" == 0 ]] || fail "$function_name rejected healthy response"
  else
    [[ "$status" != 0 ]] || fail "$function_name hid $mode failure"
    grep -Fq 'Timed out' "$WORKDIR/output" || fail "$function_name omitted timeout diagnostic"
  fi
)

test_fleet_setup_timeout() (
  local mode=$1 status=0
  VERSION=9.1.0
  WORKDIR="$TMP/fleet-$mode"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  printf 'xpack.security.authc.api_key.enabled: true\n' > "$WORKDIR/elasticsearch.yml"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { :; }
  pullimage() { :; }
  ip() { printf '8.8.8.8 via 192.0.2.1 dev eth0 src 192.0.2.10\n'; }
  OSTYPE=linux-gnu
  sleep() { SECONDS=$((SECONDS + 120)); }
  spinner() { wait "$1" || :; }
  compose() { touch "$WORKDIR/started"; }
  curl() {
    [[ " $* " == *' --connect-timeout 5 '* && " $* " == *' --max-time 10 '* ]] || fail 'Fleet setup lacks request timeout'
    printf 'request\n' >> "$WORKDIR/calls"
    case "$mode" in
      unready) printf '{"isInitialized":false}\n' ;;
      malformed) printf 'not JSON\n' ;;
      network) return 7 ;;
      tls) return 35 ;;
      http) return 22 ;;
      partial) printf '{"isInitialized":true}\n'; return 28 ;;
    esac
  }
  (fleet) > "$WORKDIR/output" 2>&1 || status=$?
  [[ "$status" != 0 && ! -f "$WORKDIR/started" && ! -f "$WORKDIR/fleet.yml" ]] || fail "Fleet continued after $mode setup timeout"
  [[ $(wc -l < "$WORKDIR/calls") == 1 ]] || fail 'Fleet setup did not stop at its deadline'
  grep -Fq 'Timed out waiting for Fleet setup' "$WORKDIR/output" || fail 'Fleet omitted timeout diagnostic'
)

test_container_setup() (
  local mode=$1 status=0 command
  # Execute the generated readiness fragment, without certificates, containers or network calls.
  VERSION=9.1.0
  WORKDIR="$TMP/setup-$mode"
  checkmaxmapcount() { :; }
  checkdocker() { :; }
  checkcontainer() { :; }
  prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=0; }
  mark_initialized() { :; }
  pullimage() { :; }
  chown() { :; }
  openssl() { printf 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz\n'; }
  compose() { return 17; }
  (stack) > "$TMP/setup-$mode.output" 2>&1 || status=$?
  [[ "$status" != 0 && -f "$WORKDIR/stack-compose.yml" ]] || fail 'missing generated setup command'
  grep -Fq "bash -e -o pipefail -c '" "$WORKDIR/stack-compose.yml" || fail 'setup does not propagate pipeline failures'
  command=$(sed -n '/echo "Waiting for Elasticsearch availability"/,/echo "All done!"/p' "$WORKDIR/stack-compose.yml")
  [[ -n "$command" ]] || fail 'missing container readiness fragment'
  sleep() { SECONDS=$((SECONDS + 120)); }
  curl() {
    [[ " $* " == *' --connect-timeout 5 '* && " $* " == *' --max-time 10 '* ]] || fail 'container setup lacks request timeout'
    printf '%s\n' "$*" >> "$WORKDIR/calls"
    if [[ " $* " == *' -X POST '* ]]; then
      [[ "$mode" != password-failure ]] || return 22
      printf '{}\n'
    else
      [[ "$mode" != unavailable ]] || return 7
      printf 'missing authentication credentials\n'
      [[ "$mode" != partial ]] || return 28
    fi
  }
  status=0
  (set -e -o pipefail; eval "$command") > "$WORKDIR/output" 2>&1 || status=$?
  if [[ "$mode" == healthy ]]; then
    [[ "$status" == 0 ]] || fail 'container setup rejected readiness'
    grep -Fq 'All done!' "$WORKDIR/output" || fail 'container setup did not complete'
  else
    [[ "$status" != 0 ]] || fail "container setup hid $mode failure"
    grep -Fq 'Timed out' "$WORKDIR/output" || fail 'container setup omitted timeout diagnostic'
    if grep -Fq 'All done!' "$WORKDIR/output"; then fail 'container setup reported false success'; fi
  fi
)

test_spinner
for function_name in checkhealth checkfleet; do
  for mode in healthy unready malformed network partial; do test_health "$function_name" "$mode"; done
done
for mode in unready malformed network tls http partial; do test_fleet_setup_timeout "$mode"; done
for mode in healthy unavailable password-failure partial; do test_container_setup "$mode"; done
echo 'All readiness and timeout regression tests passed.'
