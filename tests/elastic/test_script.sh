#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT

fail() { echo "FAIL: $*" >&2; exit 1; }
assert_contains() { grep -Fq -- "$2" "$1" || fail "$1 missing $2"; }
assert_absent() { if grep -Fq -- "$2" "$1"; then fail "$1 unexpectedly contains $2"; fi; }

test_compose() (
  local mode=$1
  local log="$TMP/compose-$mode"
  local plugin_status=0 legacy_status=0 command_status=0
  COMPOSE=()
  case "$mode" in
    fallback) plugin_status=1 ;;
    missing) plugin_status=1; legacy_status=1 ;;
    failure) command_status=23 ;;
  esac
  docker() {
    { printf 'docker'; printf ' <%s>' "$@"; printf '\n'; } >> "$log"
    if [[ "$1 $2" == 'compose version' ]]; then return "$plugin_status"; fi
    return "$command_status"
  }
  docker-compose() {
    { printf 'docker-compose'; printf ' <%s>' "$@"; printf '\n'; } >> "$log"
    if [[ "$1" == version ]]; then return "$legacy_status"; fi
    return "$command_status"
  }
  local status=0
  (compose -f 'file with spaces.yml' up -d) >"$log.output" 2>&1 || status=$?
  if [[ "$mode" == missing ]]; then
    [[ "$status" == 1 ]] || fail "missing compose returned $status"
    assert_contains "$log.output" 'docker compose'
    assert_contains "$log.output" 'docker-compose'
  elif [[ "$mode" == failure ]]; then
    [[ "$status" == 23 ]] || fail "compose lost command failure: $status"
  else
    [[ "$status" == 0 ]] || fail "compose $mode failed"
    # Run twice in one shell to verify the selected command is cached.
    : > "$log"
    compose -f 'file with spaces.yml' up -d
    compose ps
    if [[ "$mode" == fallback ]]; then
      assert_contains "$log" 'docker-compose <-f> <file with spaces.yml> <up> <-d>'
      [[ $(grep -c '^docker <compose> <version>$' "$log") == 1 ]] || fail 'plugin detection was not cached'
      [[ $(grep -c '^docker-compose <version>$' "$log") == 1 ]] || fail 'legacy detection was not cached'
    else
      assert_contains "$log" 'docker <compose> <-f> <file with spaces.yml> <up> <-d>'
      assert_absent "$log" 'docker-compose'
      [[ $(grep -c '^docker <compose> <version>$' "$log") == 1 ]] || fail 'plugin detection was not cached'
    fi
  fi
)

test_fleet() (
  VERSION=$1
  local stack_version=$2 image=$3 mode=${4:-success}
  WORKDIR="$TMP/fleet $VERSION-$stack_version-$mode"
  mkdir "$WORKDIR"
  printf '%s\n' "$stack_version" > "$WORKDIR/VERSION"
  printf 'xpack.security.authc.api_key.enabled: true\n' > "$WORKDIR/elasticsearch.yml"
  printf 'test CA\n' > "$WORKDIR/ca.crt"
  : > "$WORKDIR/.env"
  if [[ "$mode" == offset || "$mode" == setup-retry ]]; then printf 'COMPOSE_PROJECT_NAME=es_other\nPORT_OFFSET=10000\n' > "$WORKDIR/.env"; fi
  : > "$WORKDIR/calls"
  FINGERPRINT=test-fingerprint
  OSTYPE=linux-gnu
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { [[ "$mode" != health-failure ]]; }
  sleep() { if [[ "$mode" == setup-*-failure ]]; then SECONDS=$((SECONDS + 120)); fi; }
  spinner() { wait "$1"; }
  pullimage() { [[ "$mode" != image-failure ]] || return 17; printf '%s\n' "$1" > "$WORKDIR/image"; }
  ip() { printf '8.8.8.8 via 192.0.2.1 dev eth0 src 192.0.2.10\n'; }
  openssl() { [[ "$mode" != certificate-failure ]] || return 17; printf 'sha256 Fingerprint=AA:BB:CC\n'; }
  compose() {
    printf '%s\n' "$*" > "$WORKDIR/compose"
    [[ "$mode" != startup-failure ]]
  }
  curl() {
    local arg previous='' method=GET url='' data='' endpoint='' fail_http=0
    for arg in "$@"; do
      case "$previous" in -X) method=$arg ;; -d) data=$arg ;; esac
      case "$arg" in https://*) url=$arg ;; -X*) method=${arg#-X} ;; -f|--fail) fail_http=1 ;; esac
      previous=$arg
    done
    [[ "$method" != GET || -z "$data" ]] || method=POST
    printf '%s\t%s\t%s\n' "$method" "$url" "$data" >> "$WORKDIR/calls"
    case "$url" in
      */setup) endpoint=setup ;;
      */fleet_server_hosts|*/settings) endpoint=host ;;
      */service-tokens|*/service_tokens) endpoint=token ;;
      */agent_policies*) endpoint=policy ;;
      */enrollment-api-keys) endpoint=enrollment ;;
      */outputs/*) endpoint=output ;;
    esac
    [[ "$mode" != "$endpoint-network-failure" ]] || return 7
    if [[ "$mode" == "$endpoint-http-failure" ]]; then
      # curl returns success for HTTP errors unless --fail was requested.
      (( fail_http )) && return 22
      printf '{"error":"HTTP request failed"}\n'
      return 0
    fi
    case "$url" in
      */setup)
        if [[ "$mode" == setup-retry ]]; then
          case $(grep -c '/api/fleet/setup' "$WORKDIR/calls") in
            1) return 7 ;; # Kibana is not listening yet.
            2) return 35 ;; # TLS broken pipe while Kibana restarts.
            3) return 22 ;; # Kibana is temporarily unavailable over HTTP.
            4) printf '{"isInitialized":true}\n'; return 28 ;; # A timed-out response must not count as ready.
          esac
        fi
        if [[ -f "$WORKDIR/setup-first-call" ]]; then
          printf '{"isInitialized":true}\n'
        else
          touch "$WORKDIR/setup-first-call"
          printf '{"isInitialized":false}\n'
        fi ;;
      */service-tokens|*/service_tokens)
        case "$mode" in
          invalid-token) printf '{"error":"request failed"}\n' ;;
          empty-token) printf '{"value":""}\n' ;;
          non-string-token) printf '{"value":true}\n' ;;
          *) printf '{"value":"test-service-token"}\n' ;;
        esac ;;
      */agent_policies) printf '{"items":[{"id":"policy-1","name":"Fleet Server policy"}]}\n' ;;
      */enrollment-api-keys) printf '{"list":[{"policy_id":"policy-1","api_key":"enrollment-1"}]}\n' ;;
      *) printf '{}\n' ;;
    esac
  }
  local status=0
  (set +e; fleet) > "$WORKDIR/output" 2>&1 || status=$?
  if [[ "$mode" != success && "$mode" != offset && "$mode" != setup-retry && "$mode" != startup-failure ]]; then
    [[ "$status" != 0 ]] || fail "$mode did not stop fleet"
    [[ ! -f "$WORKDIR/fleet-compose.yml" ]] || fail "$mode generated compose before required setup succeeded"
    [[ ! -f "$WORKDIR/compose" ]] || fail "$mode started fleet"
    exit
  fi
  if [[ "$mode" == startup-failure ]]; then
    [[ "$status" != 0 ]] || fail 'fleet hid compose startup failure'
    assert_absent "$WORKDIR/output" 'Started FLEET SERVER'
    exit
  fi
  [[ "$status" == 0 ]] || fail "fleet $VERSION on stack $stack_version failed"
  [[ $(cat "$WORKDIR/image") == "$image:$VERSION" ]] || fail "wrong pulled image for $VERSION"
  assert_contains "$WORKDIR/fleet-compose.yml" "image: $image:$VERSION"
  assert_absent "$WORKDIR/fleet-compose.yml" "container_name:"
  assert_contains "$WORKDIR/fleet-compose.yml" 'FLEET_SERVER_SERVICE_TOKEN=test-service-token'
  if [[ $(checkversion "$VERSION") -ge $(checkversion 8.1.0) ]]; then
    assert_contains "$WORKDIR/fleet-compose.yml" 'FLEET_SERVER_POLICY_ID=fleet-server-policy'
    assert_absent "$WORKDIR/fleet-compose.yml" 'FLEET_SERVER_POLICY='
  fi
  assert_contains "$WORKDIR/compose" '-f fleet-compose.yml up -d'
  local setup_calls=2
  if [[ "$mode" == setup-retry ]]; then setup_calls=6; fi
  [[ $(grep -c '/api/fleet/setup' "$WORKDIR/calls") == "$setup_calls" ]] || fail 'fleet did not wait for successful initialization'
  [[ $(grep -c '/api/fleet/service[_-]tokens' "$WORKDIR/calls") == 1 ]] || fail 'service token was not requested once'
  local kibana_port=5601 fleet_port=8220
  if [[ "$mode" == offset || "$mode" == setup-retry ]]; then
    kibana_port=15601 fleet_port=18220
    assert_contains "$WORKDIR/fleet-compose.yml" "      - 18220:8220"
    assert_contains "$WORKDIR/fleet-compose.yml" "      - 18200:8200"
    assert_contains "$WORKDIR/fleet-compose.yml" "FLEET_SERVER_ELASTICSEARCH_HOST=https://es01:9200"
    assert_contains "$WORKDIR/calls" "https://192.0.2.10:19200"
    assert_absent "$WORKDIR/calls" "https://localhost:5601"
  fi
  if [[ "$stack_version" == 9.* ]]; then
    assert_contains "$WORKDIR/calls" $'POST\t'"https://localhost:$kibana_port/api/fleet/service_tokens"
    assert_contains "$WORKDIR/calls" $'POST\t'"https://localhost:$kibana_port/api/fleet/fleet_server_hosts"
    assert_absent "$WORKDIR/calls" '/api/fleet/settings'
    assert_absent "$WORKDIR/calls" '/api/fleet/service-tokens'
    local host_payload
    host_payload=$(awk -F '\t' '$2 ~ /\/fleet_server_hosts$/ {print $3}' "$WORKDIR/calls")
    jq -e --arg url "https://192.0.2.10:$fleet_port" '.name == "Default" and .host_urls == [$url] and .is_default == true' <<< "$host_payload" >/dev/null || fail 'invalid modern Fleet host payload'
  else
    assert_contains "$WORKDIR/calls" $'POST\t'"https://localhost:$kibana_port/api/fleet/service-tokens"
    assert_contains "$WORKDIR/calls" $'PUT\t'"https://localhost:$kibana_port/api/fleet/settings"
    assert_absent "$WORKDIR/calls" '/api/fleet/fleet_server_hosts'
  fi
)

test_fleet 8.10.2 8.10.2 docker.elastic.co/beats/elastic-agent-complete setup-retry
test_fleet 9.1.0 9.1.0 docker.elastic.co/elastic-agent/elastic-agent-complete offset

for mode in plugin fallback missing failure; do test_compose "$mode"; done
test_fleet 7.17.0 7.17.0 docker.elastic.co/beats/elastic-agent
test_fleet 8.0.0 8.0.0 docker.elastic.co/beats/elastic-agent
test_fleet 8.1.0 8.1.0 docker.elastic.co/beats/elastic-agent-complete
test_fleet 8.19.0 8.19.0 docker.elastic.co/beats/elastic-agent-complete
test_fleet 9.0.0 9.0.0 docker.elastic.co/elastic-agent/elastic-agent-complete
test_fleet 9.1.0 9.1.0 docker.elastic.co/elastic-agent/elastic-agent-complete
test_fleet 8.19.0 9.1.0 docker.elastic.co/beats/elastic-agent-complete
for mode in invalid-token empty-token non-string-token health-failure image-failure certificate-failure startup-failure; do
  test_fleet 9.1.0 9.1.0 docker.elastic.co/elastic-agent/elastic-agent-complete "$mode"
done
for version in 7.17.0 8.0.0 8.1.0 9.1.0; do
  for endpoint in setup host token policy output; do
    for failure in http network; do
      test_fleet "$version" "$version" unused "$endpoint-$failure-failure"
    done
  done
  if [[ "$version" == 7.* || "$version" == 8.0.* ]]; then
    for failure in http network; do
      test_fleet "$version" "$version" unused "enrollment-$failure-failure"
    done
  fi
done
echo 'All script regression tests passed.'
