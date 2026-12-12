#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT

fail() { echo "FAIL: $*" >&2; exit 1; }
assert_line() { grep -Fxq -- "$2" "$1" || fail "$1 missing line: $2"; }
assert_absent() { if grep -Fq -- "$2" "$1"; then fail "$1 unexpectedly contains $2"; fi; }

test_monitor() (
  VERSION=$1
  local mode=${2:-success} status=0
  WORKDIR="$TMP/monitor $VERSION $mode"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  : > "$WORKDIR/.env"
  : > "$WORKDIR/kibana.yml"
  version "$VERSION"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { [[ "$mode" != health-failure ]]; }
  pullimage() { [[ "$mode" != image-failure ]]; }
  sleep() { :; }
  cat() {
    [[ "$mode:$*" != version-read-failure:VERSION ]] || return 23
    command cat "$@"
  }
  echo() {
    if [[ "$mode" == template-write-failure && "$1" == '# common'* ]]; then return 23; fi
    builtin echo "$@"
  }
  docker() { fail "unexpected Docker command: $*"; }
  curl() {
    local arg url='' fail_http=false
    for arg in "$@"; do
      [[ "$arg" != -f ]] || fail_http=true
      case "$arg" in https://*) url=$arg ;; esac
    done
    case "$mode:$url" in
      metric-role-failure:*/role/metricbeat_monitoring|metric-user-failure:*/user/metricbeat_monitoring_user|filebeat-role-failure:*/role/filebeat_writer|filebeat-user-failure:*/user/filebeat_writer_user|settings-failure:*/_cluster/settings*)
        [[ "$fail_http" != true ]] || return 22 ;;
    esac
    printf '{}\n'
  }
  compose() {
    case "$*" in
      '-f stack-compose.yml restart kibana') [[ "$mode" != restart-failure ]] ;;
      '-f stack-compose.yml exec -T es01 bin/elasticsearch-reset-password -u remote_monitoring_user -a -s -b')
        [[ "$mode" != reset-failure ]] || return 23
        [[ "$mode" != empty-reset ]] || return 0
        printf 'monitoring-password\n' ;;
      '-f monitor-compose.yml up -d')
        printf '%s\n' "$*" > "$WORKDIR/compose-called"
        [[ "$mode" != startup-failure ]] ;;
      *) fail "unexpected Compose command: $*" ;;
    esac
  }

  (monitor) > "$WORKDIR/output" 2>&1 || status=$?
  if [[ "$mode" != success ]]; then
    [[ "$status" != 0 ]] || fail "monitor $mode returned success"
    if [[ "$mode" != startup-failure ]]; then
      [[ ! -f "$WORKDIR/compose-called" ]] || fail "monitor $mode continued to startup"
    else
      grep -Fq 'Unable to start monitoring' "$WORKDIR/output" || fail 'missing monitoring startup error'
    fi
    exit
  fi
  [[ "$status" == 0 ]] || fail "monitor $VERSION failed"
  [[ ! -e "$WORKDIR/notes" ]] || fail 'monitor created a duplicate credentials file'
  assert_line "$WORKDIR/metricbeat.yml" 'output.elasticsearch:'
  assert_line "$WORKDIR/metricbeat.yml" 'metricbeat.modules:'
  assert_line "$WORKDIR/metricbeat.yml" '- module: kibana'
  assert_line "$WORKDIR/metricbeat.yml" '- module: elasticsearch'
  assert_line "$WORKDIR/filebeat.yml" 'output.elasticsearch:'
  assert_line "$WORKDIR/compose-called" '-f monitor-compose.yml up -d'
  local logging='-e'
  if [[ $(checkversion "$VERSION") -ge $(checkversion '7.7.0') ]]; then logging='--environment container'; fi
  assert_line "$WORKDIR/monitor-compose.yml" "    command: metricbeat $logging --strict.perms=false"
  assert_line "$WORKDIR/monitor-compose.yml" "    command: filebeat $logging --strict.perms=false"
  assert_absent "$WORKDIR/monitor-compose.yml" "container_name:"
  assert_line "$WORKDIR/monitor-compose.yml" 'volumes:'
  assert_line "$WORKDIR/monitor-compose.yml" '  container_logs:'
  assert_line "$WORKDIR/monitor-compose.yml" '      device: /var/lib/docker/containers'
  assert_absent "$WORKDIR/monitor-compose.yml" "'/var/lib/docker/containers:/var/lib/docker/containers:ro'"
  local certificate_mount=certs
  if [[ $(checkversion "$VERSION") -lt $(checkversion '7.2.0') ]]; then
    certificate_mount=./certs
    assert_absent "$WORKDIR/monitor-compose.yml" '  certs:'
  else
    assert_line "$WORKDIR/monitor-compose.yml" '  certs:'
  fi
  assert_line "$WORKDIR/monitor-compose.yml" "    volumes: ['./filebeat.yml:/usr/share/filebeat/filebeat.yml', '$certificate_mount:\$FB_CERTS_DIR', './temp:/temp', 'container_logs:/var/lib/docker/containers:ro', '/var/run/docker.sock:/var/run/docker.sock:ro']"
  assert_line "$WORKDIR/filebeat.yml" '            container.labels.com_docker_compose_project: "es"'
  assert_line "$WORKDIR/filebeat.yml" '            docker.container.labels.com_docker_compose_project: "es"'
  if [[ "$VERSION" == [89].* ]]; then
    assert_line "$WORKDIR/.env" 'REMOTE_MONITORING_USER=monitoring-password'
    assert_line "$WORKDIR/.env" 'METRICBEAT_MONITORING_USER=test12345'
    assert_line "$WORKDIR/.env" 'FILEBEAT_WRITER_USER=test12345'
    assert_line "$WORKDIR/metricbeat.yml" '  username: "metricbeat_monitoring_user"'
    assert_line "$WORKDIR/metricbeat.yml" '  password: "monitoring-password"'
  else
    assert_line "$WORKDIR/metricbeat.yml" '  username: "elastic"'
  fi
)

test_apm() (
  VERSION=$1
  local mode=${2:-success} status=0
  WORKDIR="$TMP/apm $VERSION $mode"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  : > "$WORKDIR/.env"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { [[ "$mode" != health-failure ]]; }
  pullimage() { [[ "$mode" != image-failure ]]; }
  cat() {
    [[ "$mode:$*" != version-read-failure:VERSION ]] || return 23
    [[ "$mode" != heredoc-write-failure || "$#" != 0 ]] || return 23
    command cat "$@"
  }
  compose() {
    case "$*" in
      '-f apm-compose.yml up -d')
        printf '%s\n' "$*" > "$WORKDIR/compose-called"
        [[ "$mode" != startup-failure ]] ;;
      '-f monitor-compose.yml restart metricbeat') [[ "$mode" != restart-failure ]] ;;
      *) fail "unexpected Compose command: $*" ;;
    esac
  }
  docker() { fail "unexpected Docker command: $*"; }
  if [[ "$mode" == restart-failure ]]; then
    printf 'metricbeat.modules:\n- module: beat\n  hosts: ["http://filebeat:5066"]\n' > "$WORKDIR/metricbeat.yml"
  fi

  (apm "$VERSION") > "$WORKDIR/output" 2>&1 || status=$?
  if [[ "$mode" != success ]]; then
    [[ "$status" != 0 ]] || fail "APM $mode returned success"
    assert_absent "$WORKDIR/output" 'added apm monitoring and restarted metricbeat'
    if [[ "$mode" != startup-failure && "$mode" != restart-failure ]]; then
      [[ ! -f "$WORKDIR/compose-called" ]] || fail "APM $mode continued to startup"
    elif [[ "$mode" == startup-failure ]]; then
      assert_absent "$WORKDIR/output" 'APM started'
    fi
    exit
  fi
  [[ "$status" == 0 ]] || fail "APM $VERSION failed"
  assert_line "$WORKDIR/apm-server.yml" 'apm-server:'
  assert_line "$WORKDIR/apm-server.yml" '  host: "0.0.0.0:8200"'
  assert_line "$WORKDIR/apm-server.yml" '  ssl:'
  assert_line "$WORKDIR/apm-server.yml" '    enabled: false'
  assert_line "$WORKDIR/apm-server.yml" '  kibana:'
  assert_line "$WORKDIR/apm-server.yml" '    host: "kibana:5601"'
  assert_line "$WORKDIR/apm-server.yml" 'output.elasticsearch:'
  assert_line "$WORKDIR/apm-server.yml" '  username: "elastic"'
  assert_line "$WORKDIR/compose-called" '-f apm-compose.yml up -d'
  local logging='-e'
  if [[ $(checkversion "$VERSION") -ge $(checkversion '7.7.0') ]]; then logging='--environment container'; fi
  assert_line "$WORKDIR/apm-compose.yml" "    command: apm-server $logging --strict.perms=false"
  assert_absent "$WORKDIR/apm-compose.yml" "container_name:"
)

test_monitor_entsearch() (
  VERSION=$1
  shift
  WORKDIR="$TMP/monitor entsearch $VERSION $*"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  touch "$WORKDIR/.env" "$WORKDIR/kibana.yml" "$WORKDIR/elasticsearch.yml"
  version "$VERSION"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { :; }
  pullimage() { :; }
  sleep() { :; }
  openssl() { printf 'test-encryption-key\n'; }
  curl() { printf '{}\n'; }
  compose() {
    case "$*" in
      '-f stack-compose.yml restart es01'|'-f stack-compose.yml restart es02'|'-f stack-compose.yml restart es03'|'-f stack-compose.yml restart kibana'|'-f monitor-compose.yml restart metricbeat'|'-f monitor-compose.yml up -d'|'-f entsearch-compose.yml up -d') ;;
      '-f stack-compose.yml exec -T es01 bin/elasticsearch-reset-password -u remote_monitoring_user -a -s -b') printf 'monitoring-password\n' ;;
      *) fail "unexpected Compose command: $*" ;;
    esac
  }
  docker() { fail "unexpected Docker command: $*"; }

  local addon module
  for addon in "$@"; do
    "$addon" > "$WORKDIR/$addon-output" 2>&1 || fail "$addon failed for $VERSION, order: $*"
  done
  [[ $(grep -c '^metricbeat.modules:' "$WORKDIR/metricbeat.yml") == 1 ]] || fail "duplicate modules header for $VERSION, order: $*"
  for module in kibana beat elasticsearch enterprisesearch; do
    assert_line "$WORKDIR/metricbeat.yml" "- module: $module"
  done
)

for version_number in 6.5.0 6.8.0 7.6.0 7.7.0 7.17.0 8.19.0 9.0.0 9.5.5; do test_monitor "$version_number"; done
for mode in health-failure image-failure version-read-failure template-write-failure restart-failure reset-failure empty-reset metric-role-failure metric-user-failure filebeat-role-failure filebeat-user-failure settings-failure startup-failure; do
  test_monitor 9.0.0 "$mode"
done
for version_number in 6.8.0 7.15.0; do test_apm "$version_number"; done
for mode in health-failure image-failure version-read-failure heredoc-write-failure startup-failure restart-failure; do test_apm 7.15.0 "$mode"; done
for version_number in 7.17.0 8.19.0; do
  test_monitor_entsearch "$version_number" monitor entsearch
  test_monitor_entsearch "$version_number" entsearch monitor
done
echo 'All monitoring, APM, and Enterprise Search regression tests passed.'
