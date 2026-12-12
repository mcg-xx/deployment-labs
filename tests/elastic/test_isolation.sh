#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT
mkdir "$TMP/home"
python3() { env HOME="$TMP/home" "$(type -P python3)" "$@"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

WORKDIR="$TMP/selected lab"
mkdir "$WORKDIR"
printf 'COMPOSE_PROJECT_NAME=es_912_selected\nPORT_OFFSET=10000\nUNUSED=$(touch %s)\n' "$TMP/executed" > "$WORKDIR/.env"
load_deployment
[[ "$DEPLOYMENT_PROJECT:$ES_PORT:$KIBANA_PORT:$FLEET_PORT:$APM_PORT:$MINIO_PORT:$ENTSEARCH_PORT:$LDAP_PORT:$SECONDARY_ES_PORT:$SECONDARY_TRANSPORT_PORT" == es_912_selected:19200:15601:18220:18200:19000:13002:10389:19201:19301 ]] || fail 'saved deployment identity or port mapping was not restored'
[[ ! -e "$TMP/executed" ]] || fail '.env contents executed as code'

COMPOSE=(docker compose)
COMPOSE_PROJECT_NAME=unrelated
export COMPOSE_PROJECT_NAME
docker() { [[ "$COMPOSE_PROJECT_NAME:$*" == 'es_912_selected:compose -f stack-compose.yml ps' ]] || fail 'Compose inherited an unrelated project'; }
compose -f stack-compose.yml ps
unset COMPOSE_PROJECT_NAME

PASSWD=test-password
spinner() { wait "$1"; }
curl() {
  case "$*" in
    *https://localhost:19200/_cluster/health) printf '{"status":"green"}' ;;
    *https://localhost:19201/_cluster/health) printf '{"status":"green"}' ;;
    *https://localhost:18220/api/status) printf '{"status":"HEALTHY"}' ;;
    *) fail "health check used another deployment's endpoint: $*" ;;
  esac
}
checkhealth >/dev/null
checkhealth 19201 >/dev/null
checkfleet >/dev/null

cp "$WORKDIR/.env" "$TMP/valid.env"
for invalid in 'PORT_OFFSET=56001' 'PORT_OFFSET=-100' 'PORT_OFFSET=1' 'COMPOSE_PROJECT_NAME=bad;command' 'COMPOSE_PROJECT_NAME=another'; do
  cp "$TMP/valid.env" "$WORKDIR/.env"
  printf '%s\n' "$invalid" >> "$WORKDIR/.env"
  if load_deployment 2>/dev/null; then fail "invalid or duplicate identity accepted: $invalid"; fi
done
for invalid in '56001' '-100' '1' 'bad'; do
  printf 'COMPOSE_PROJECT_NAME=es_selected\nPORT_OFFSET=%s\n' "$invalid" > "$WORKDIR/.env"
  if load_deployment 2>/dev/null; then fail "invalid offset accepted: $invalid"; fi
done
cp "$TMP/valid.env" "$WORKDIR/.env"

test_cleanup_scope() (
  local mode=$1 status=0
  WORKDIR="$TMP/cleanup-$mode"
  mkdir "$WORKDIR"
  printf 'elastic\n' > "$WORKDIR/PRODUCT"
  printf 'COMPOSE_PROJECT_NAME=es_912_selected\nPORT_OFFSET=10000\n' > "$WORKDIR/.env"
  if [[ "$mode" == missing-reserved ]]; then
    python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
Catalog().select(sys.argv[2], sys.argv[2])
PYTHON
    command rm -rf -- "$WORKDIR"
  fi
  docker() {
    case "$*" in
      'ps -aq --filter label=com.docker.compose.project=es_912_selected') printf 'aaaaaaaaaaaa\n' ;;
      'inspect --format {{index .Config.Labels "com.docker.compose.project.working_dir"}} aaaaaaaaaaaa')
        [[ "$mode" != inspect-failure ]] || return 17
        if [[ "$mode" == missing-owner ]]; then return 0; fi
        if [[ "$mode" == foreign-owner ]]; then printf '%s\n' "$TMP/another lab"; else printf '%s\n' "$WORKDIR"; fi ;;
      'network ls -q --filter label=com.docker.compose.project=es_912_selected') printf 'selected-network\n' ;;
      'volume ls -q --filter label=com.docker.compose.project=es_912_selected') printf 'selected-volume\n' ;;
      'stop --time 30 aaaaaaaaaaaa'|'rm aaaaaaaaaaaa'|'network rm selected-network'|'volume rm selected-volume')
        [[ "$mode" == success || "$mode" == missing-reserved ]] || fail 'cleanup changed resources after failed ownership check' ;;
      *) fail "cleanup crossed deployment boundary: $*" ;;
    esac
  }
  cleanup > "$TMP/cleanup-$mode.output" 2>&1 || status=$?
  if [[ "$mode" == success || "$mode" == missing-reserved ]]; then
    [[ "$status" == 0 && ! -e "$WORKDIR" ]] || fail 'selected cleanup failed'
    python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
assert Catalog().get(sys.argv[2]) is None, "cleanup retained its reserved catalog record"
PYTHON
  else
    [[ "$status" != 0 && -f "$WORKDIR/.env" ]] || fail 'cleanup ignored ownership validation'
  fi
)
for mode in success missing-owner foreign-owner inspect-failure missing-reserved; do test_cleanup_scope "$mode"; done

test_legacy_cleanup_evidence() (
  WORKDIR="$TMP/legacy-reservation"
  python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
from unittest.mock import patch
db = Catalog()
with patch("deployment_labs.catalog.docker_reservations", return_value=(set(), set())), patch("deployment_labs.catalog.ports_available", return_value=True):
    db.reserve(sys.argv[2], "9.1.2")
with db.connection() as conn:
    conn.execute("UPDATE deployments SET initialized = NULL WHERE workdir = ?", (sys.argv[2],))
PYTHON
  local mode=first
  docker() {
    case "$*" in
      'ps -aq --filter label=com.docker.compose.project=es_912_'*)
        if [[ "$mode" == second ]]; then printf 'aaaaaaaaaaaa\n'; fi ;;
      'inspect --format {{index .Config.Labels "com.docker.compose.project.working_dir"}} aaaaaaaaaaaa') printf '%s\n' "$WORKDIR" ;;
      'network ls -q --filter label=com.docker.compose.project=es_912_'*) : ;;
      'volume ls -q --filter label=com.docker.compose.project=es_912_'*) printf 'volume-from-legacy-record\n' ;;
      'stop --time 30 aaaaaaaaaaaa'|'rm aaaaaaaaaaaa') [[ "$mode" == second ]] || fail 'unexpected container operation' ;;
      'volume rm volume-from-legacy-record')
        [[ "$mode" != first ]] || fail 'unverified legacy reservation removed a volume'
        [[ "$mode" == retry ]] || return 23 ;;
      *) fail "unexpected legacy cleanup operation: $*" ;;
    esac
  }
  if cleanup > "$TMP/unverified.output" 2>&1; then fail 'legacy reservation alone authorized cleanup'; fi
  grep -Fq 'cannot establish ownership' "$TMP/unverified.output" || fail 'missing legacy evidence was not explained'
  mode=second
  if cleanup >/dev/null; then fail 'volume removal failure was not reported'; fi
  mode=retry
  cleanup >/dev/null || fail 'cleanup did not retain verified ownership for a retry'
)
test_legacy_cleanup_evidence

test_nested_cleanup() (
  WORKDIR="$TMP/nested-parent"
  local child="$WORKDIR/nested-child" status=0
  mkdir -p "$child"
  printf 'COMPOSE_PROJECT_NAME=es_parent\nPORT_OFFSET=10000\n' > "$WORKDIR/.env"
  printf 'parent data\n' > "$WORKDIR/notes"
  printf 'child data\n' > "$child/notes"
  python3 - "$ROOT" "$child" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
Catalog().remember(sys.argv[2], sys.argv[2])
PYTHON
  docker() { printf 'docker\n' >> "$TMP/nested-mutations"; fail 'nested cleanup reached Docker'; }
  rm() { printf 'rm\n' >> "$TMP/nested-mutations"; fail 'nested cleanup reached directory deletion'; }
  cleanup > "$TMP/nested.output" 2>&1 || status=$?
  [[ "$status" != 0 && ! -e "$TMP/nested-mutations" ]] || fail 'registered child did not block cleanup before mutations'
  [[ -f "$WORKDIR/notes" && -f "$child/notes" ]] || fail 'nested cleanup lost deployment data'
)
test_nested_cleanup

WORKDIR="$TMP/partial"
mkdir "$WORKDIR"
touch "$WORKDIR/.dashboard-incomplete"
python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
Catalog().select(sys.argv[2], sys.argv[2])
PYTHON
docker() { fail 'unreserved partial cleanup touched Docker'; }
cleanup >/dev/null
[[ ! -e "$WORKDIR" ]] || fail 'partial cleanup left its directory'
python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
assert Catalog().get(sys.argv[2]) is None, "partial cleanup retained its catalog record"
assert Catalog().get_selected() is None, "partial cleanup retained its selection"
PYTHON
test_missing_unreserved() (
  WORKDIR="$TMP/missing-unreserved"
  python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
Catalog().select(sys.argv[2], sys.argv[2])
PYTHON
  docker() { fail 'missing unreserved cleanup touched Docker'; }
  rm() { fail 'missing unreserved cleanup attempted directory deletion'; }
  cleanup >/dev/null
  python3 - "$ROOT" "$WORKDIR" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1] + "/ui")
from deployments import Catalog
assert Catalog().get(sys.argv[2]) is None, "missing cleanup retained its catalog record"
assert Catalog().get_selected() is None, "missing cleanup retained its selection"
PYTHON
)
test_missing_unreserved

WORKDIR="$TMP/unrelated"
mkdir "$WORKDIR"
if cleanup 2>/dev/null; then fail 'cleanup accepted an unrelated directory'; fi
[[ -d "$WORKDIR" ]] || fail 'cleanup removed an unrelated directory'
printf 'UNRELATED_VALUE=keep\n' > "$WORKDIR/.env"
if cleanup 2>/dev/null; then fail 'cleanup accepted a generic .env file'; fi
[[ -s "$WORKDIR/.env" ]] || fail 'cleanup removed an unrelated .env file'

echo 'All deployment isolation, endpoint, and cleanup ownership tests passed.'
