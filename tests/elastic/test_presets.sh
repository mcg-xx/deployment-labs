#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT
fail() { echo "FAIL: $*" >&2; exit 1; }

test_preset() (
  local setup=$1 expected=$2 status=0
  local preset
  preset=$(base_setup "$setup") || fail "unknown setup: $setup"
  VERSION=8.19.0
  WORKDIR="$TMP/$setup"
  checkmaxmapcount() { :; }
  checkdocker() { :; }
  checkcontainer() { :; }
  prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=0; }
  mark_initialized() { :; }
  pullimage() { :; }
  install_samples() {
    [[ -s "$WORKDIR/.dashboard-incomplete" ]] || fail 'marker missing during provisioning'
    printf '%s\n' "$(cat "$WORKDIR/SETUP")" >> "$WORKDIR/sample-calls"
  }
  chown() { :; }
  checkhealth() { printf '%s\n' "${1:-9200}" >> "$WORKDIR/health-ports"; }
  curl() { :; }
  openssl() { printf '%050d\n' 0; }
  compose() {
    case "$*" in
      '-f stack-compose.yml config --format json') command docker compose "$@" ;;
      '-f stack-compose.yml up -d') printf 'public CA\n' > "$WORKDIR/temp/ca.crt" ;;
      '-f stack-compose.yml ps -a -q setup') printf 'setup-container\n' ;;
      '-f stack-compose.yml restart kibana') : ;;
      *) fail "unexpected Compose command: $*" ;;
    esac
  }
  docker() {
    case "$*" in
      'compose version') command docker compose version ;;
      'wait setup-container') printf '0\n' ;;
      *) fail "unexpected Docker command: $*" ;;
    esac
  }
  (stack "$VERSION" "$setup") > "$TMP/$setup.output" 2>&1 || status=$?
  [[ "$status" == 0 ]] || fail "$setup failed: $(cat "$TMP/$setup.output")"
  [[ $(cat "$WORKDIR/SETUP") == "$setup" && $(cat "$WORKDIR/ES_NODES") == "$expected" ]] || fail "$setup markers do not describe its nodes"
  load_topology
  [[ "$ES_NODES" == "$expected" ]] || fail "$setup topology was not restored"
  if [[ "$preset" == cluster ]]; then
    [[ "$ES_HEALTH" == green && "$ES_OUTPUT_HOSTS" == *es03* ]] || fail 'cluster readiness or targets are incorrect'
  else
    [[ "$ES_HEALTH" == yellow && "$ES_OUTPUT_HOSTS" == '"https://es01:9200"' ]] || fail "$setup add-on output escaped the primary cluster"
  fi
  if [[ "$setup" != "$preset" ]]; then
    [[ "$(cat "$WORKDIR/sample-calls")" == "$setup" ]] || fail 'scenario was not installed exactly once'
  else
    [[ ! -e "$WORKDIR/sample-calls" ]] || fail 'base preset installed sample data without request'
  fi
  if [[ "$preset" == multi-cluster ]]; then
    [[ "$ES_MONITOR_HOSTS" == '"https://es01:9200"' ]] || fail 'monitoring targets the independent secondary cluster'
    [[ $(cat "$WORKDIR/health-ports") == $'9200\n9201' ]] || fail 'secondary cluster readiness was not checked'
  fi
  if [[ "$setup" == dedicated ]]; then
    [[ "$ES_MONITOR_HOSTS" == *es05* ]] || fail 'dedicated nodes are missing from monitoring'
  fi
  if [[ "$preset" != cluster ]]; then
    [[ $(LC_ALL=C ls -l "$WORKDIR/stack-compose.yml" | cut -c1-10) == -rw------- ]] || fail 'normalized configuration exposes credentials'
  fi
)

test_validation() (
  local setup=$1 version=$2 status=0
  VERSION=$version
  WORKDIR="$TMP/rejected-$setup-$version"
  checkmaxmapcount() { fail 'validation performed deployment work'; }
  (stack "$VERSION" "$setup") > "$TMP/rejected.output" 2>&1 || status=$?
  [[ "$status" != 0 && ! -e "$WORKDIR" ]] || fail 'invalid setup was not rejected before creating files'
)

test_health() (
  local setup=$1 healthy_status=$2 accepted=$3 status=0
  WORKDIR="$TMP/health-$setup-$healthy_status"
  mkdir "$WORKDIR"
  printf '%s\n' "$setup" > "$WORKDIR/SETUP"
  PASSWD=test-password
  sleep() { SECONDS=$((SECONDS + 120)); }
  spinner() { wait "$1" || :; }
  curl() { printf '{"status":"%s"}\n' "$healthy_status"; }
  (checkhealth) > "$WORKDIR/output" 2>&1 || status=$?
  if [[ "$accepted" == yes ]]; then [[ "$status" == 0 ]] || fail "$setup rejected $healthy_status health";
  else [[ "$status" != 0 ]] || fail "$setup accepted $healthy_status health"; fi
)

test_addon_targets() (
  local setup=$1 nodes=$2 target
  VERSION=8.19.0
  WORKDIR="$TMP/addons-$setup"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  printf '%s\n' "$setup" > "$WORKDIR/SETUP"
  printf '%s\n' "$nodes" > "$WORKDIR/ES_NODES"
  touch "$WORKDIR/.env" "$WORKDIR/elasticsearch.yml" "$WORKDIR/kibana.yml"
  version "$VERSION"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { :; }
  pullimage() { :; }
  sleep() { :; }
  openssl() { printf '%050d\n' 0; }
  curl() { printf '{}\n'; }
  compose() {
    local node=''
    if [[ "$3" == restart ]]; then node=$4;
    elif [[ "$3" == exec && "$4" == -T ]]; then node=$5; fi
    if [[ "$node" == es* && " $nodes " != *" $node "* ]]; then fail "add-on targeted absent $node in $setup"; fi
    printf '%s\n' "$*" >> "$WORKDIR/compose-calls"
    if [[ "$*" == '-f snapshot-compose.yml ps -q minio01' ]]; then printf 'minio-container-id\n';
    elif [[ "$*" == *elasticsearch-reset-password* ]]; then printf 'monitoring-password\n'; fi
  }
  docker() {
    [[ "$*" == 'inspect -f {{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}} minio-container-id' ]] || fail "unexpected Docker command: $*"
    printf '192.0.2.20\n'
  }
  for target in monitor snapshot entsearch ldap; do
    ("$target") > "$WORKDIR/$target.output" 2>&1 || fail "$target failed for $setup: $(cat "$WORKDIR/$target.output")"
  done
  COMPOSE_PROJECT_NAME=es_test command docker compose -f "$WORKDIR/monitor-compose.yml" config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
mount = next(mount for mount in config["services"]["filebeat"]["volumes"] if mount["target"] == "/var/lib/docker/containers")
assert mount["type"] == "volume" and mount["source"] == "container_logs" and mount["read_only"]
volume = config["volumes"]["container_logs"]
assert volume["name"] == "es_test_container_logs"
assert volume["driver"] == "local" and volume["driver_opts"] == {"type": "none", "o": "bind", "device": "/var/lib/docker/containers"}
'
  grep -Fxq '  hosts: ["https://es01:9200"]' "$WORKDIR/filebeat.yml" || fail "$setup log output targets the wrong cluster"
  for target in $nodes; do
    grep -Fxq -- "-f stack-compose.yml restart $target" "$WORKDIR/compose-calls" || fail "add-ons skipped $target in $setup"
  done
)

for setup in minimal ingestion lifecycle multi-cluster dedicated; do
  case "$setup" in
    minimal|ingestion) nodes=es01 ;;
    lifecycle|multi-cluster) nodes='es01 es02' ;;
    dedicated) nodes='es01 es02 es03 es04 es05' ;;
  esac
  test_preset "$setup" "$nodes"
done
for setup in log-search service-latency ingest-enrichment sensitive-data filtered-alias; do
  test_preset "$setup" es01
done
test_preset lifecycle-policy 'es01 es02'
test_preset cluster-comparison 'es01 es02'
test_preset replica-recovery 'es01 es02 es03'
test_validation unknown 8.19.0
test_validation --help 8.19.0
test_validation minimal 7.17.0
test_validation replica-recovery 7.17.0
test_health minimal yellow yes
test_health dedicated red no
test_health cluster yellow no
test_addon_targets minimal es01
test_addon_targets dedicated 'es01 es02 es03 es04 es05'

WORKDIR="$TMP/legacy-markers"
mkdir "$WORKDIR"
load_topology
[[ "$ES_NODES" == 'es01 es02 es03' && "$ES_HEALTH" == green ]] || fail 'legacy topology fallback changed'
printf 'minimal\n' > "$WORKDIR/SETUP"
printf 'es01 es03\n' > "$WORKDIR/ES_NODES"
if load_topology 2>/dev/null; then fail 'inconsistent node marker was accepted'; fi
echo 'All preset generation, targeting, validation, and readiness tests passed.'
