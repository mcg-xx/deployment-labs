#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT

fail() { echo "FAIL: $*" >&2; exit 1; }
assert_absent() { if grep -Fq -- "$2" "$1"; then fail "$1 unexpectedly contains $2"; fi; }

test_legacy_stack() (
  VERSION=$1
  local mode=$2 status=0
  WORKDIR="$TMP/legacy $VERSION $mode"
  local calls="$TMP/legacy-$VERSION-$mode.calls" output="$TMP/legacy-$VERSION-$mode.output"
  : > "$calls"
  checkmaxmapcount() { :; }
  checkdocker() { :; }
  checkcontainer() { :; }
  prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=0; }
  mark_initialized() { :; }
  pullimage() { :; }
  checkhealth() { echo health >> "$calls"; }
  openssl() { printf 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz\n'; }
  compose() {
    echo "compose $*" >> "$calls"
    if [[ "$2" == create-certs.yml ]]; then
      printf '%s\n' "$createcerts71" > "$WORKDIR/create-certs71.yml"
      [[ "$mode" != certificate-startup ]] || return 17
      mkdir -p "$WORKDIR/certs/ca"
      printf 'test public CA\n' > "$WORKDIR/certs/ca/ca.crt"
    fi
    [[ "$mode:$*" != 'stack-startup:-f stack-compose.yml up -d' ]] || return 17
    if [[ "$*" == *'cp /usr/share/elasticsearch/config/certificates/ca/ca.crt'* ]]; then
      [[ "$mode" != certificate-copy ]] || return 17
      printf 'test public CA\n' > "$WORKDIR/temp/ca.crt"
    elif [[ "$*" == *elasticsearch-setup-passwords* ]]; then
      [[ "$mode" != passwords ]] || return 17
      printf 'Changed password for user kibana\nPASSWORD kibana = kibana-password\nPASSWORD remote_monitoring_user = monitoring-password\n'
      if [[ "$mode" == interrupted-passwords ]]; then
        local attempt
        for attempt in {1..100}; do
          if grep -Fxq 'KIBANA_PASSWORD=kibana-password' "$WORKDIR/.env"; then
            touch "$WORKDIR/password-saved-before-exit"
            break
          fi
          sleep 0.01
        done
        kill -TERM "$BASHPID"
      fi
      [[ "$mode" != partial-passwords ]] || return 17
      [[ "$mode" != missing-password ]] || return 0
      printf 'PASSWORD elastic = test-password\n'
    elif [[ "$3" == restart && "$mode" == restart ]]; then
      return 17
    fi
  }
  docker() { fail "unexpected Docker command: $*"; }
  curl() {
    echo "curl $*" >> "$calls"
    [[ " $* " == *' -f '* ]] || fail 'repository API did not reject HTTP errors'
    [[ "$mode" != repository ]] || return 22
  }
  (stack "$VERSION") > "$output" 2>&1 || status=$?
  for secret in test-password kibana-password monitoring-password; do assert_absent "$output" "$secret"; done
  if [[ "$mode" == success ]]; then
    [[ "$status" == 0 ]] || fail "legacy stack $VERSION failed: $(cat "$output")"
    [[ -f "$WORKDIR/ca.crt" && ! -e "$WORKDIR/ca.key" ]] || fail 'legacy stack exported a private key'
    [[ ! -e "$WORKDIR/notes" ]] || fail 'legacy stack created a duplicate credentials file'
    grep -Fxq 'ELASTIC_PASSWORD=test-password' "$WORKDIR/.env" || fail 'legacy elastic password missing from .env'
    grep -Fxq 'KIBANA_PASSWORD=kibana-password' "$WORKDIR/.env" || fail 'legacy Kibana password missing from .env'
    grep -Fxq 'REMOTE_MONITORING_USER_PASSWORD=monitoring-password' "$WORKDIR/.env" || fail 'legacy monitoring password missing from .env'
    [[ $(grep -c '^ELASTIC_PASSWORD=' "$WORKDIR/.env") == 1 ]] || fail 'legacy .env retained the bootstrap password'
    grep -Fxq 'elasticsearch.password: "test-password"' "$WORKDIR/kibana.yml" || fail 'legacy Kibana did not use the generated password'
    grep -Fq 'Complete! - stack deployed.' "$output" || fail 'legacy stack did not complete'
    grep -Fxq 'Changed password for user kibana' "$output" || fail 'password setup diagnostics were hidden'
    local name
    for name in es01 es02 es03 kibana wait_until_ready; do
      grep -Fxq "  ${name}:" "$WORKDIR/stack-compose.yml" || fail "missing legacy $name service"
    done
    assert_absent "$WORKDIR/create-certs.yml" "container_name:"
    grep -Fq -- "run --rm create_certs" "$calls" || fail 'certificate helper must use its Compose project'
  else
    [[ "$status" != 0 ]] || fail "legacy stack hid $mode failure on $VERSION"
    assert_absent "$output" 'Complete! - stack deployed.'
    case "$mode" in
      certificate-startup) assert_absent "$calls" 'compose -f stack-compose.yml' ;;
      stack-startup|certificate-copy) assert_absent "$calls" 'health' ;;
      passwords|missing-password|partial-passwords|interrupted-passwords) assert_absent "$calls" 'compose -f stack-compose.yml restart kibana' ;;
      restart) assert_absent "$calls" 'curl' ;;
    esac
    if [[ "$mode" == partial-passwords || "$mode" == interrupted-passwords ]]; then
      grep -Fxq 'KIBANA_PASSWORD=kibana-password' "$WORKDIR/.env" || fail 'partial password setup lost generated credentials'
    fi
    if [[ "$mode" == interrupted-passwords ]]; then
      [[ -f "$WORKDIR/password-saved-before-exit" ]] || fail 'password setup buffered credentials until exit'
    fi
  fi
)

test_legacy_healthcheck() (
  local version=$1 mode=$2 command status=0
  command=$(sed -n 's/^      test: //p' "$TMP/legacy $version success/stack-compose.yml")
  [[ -n "$command" ]] || fail "missing healthcheck for $version"
  export HEALTH_MODE="$mode" CERTS_DIR=/usr/share/elasticsearch/config/certificates
  curl() {
    [[ " $* " == *' --connect-timeout 5 '* && " $* " == *' --max-time 9 '* ]] || return 99
    [[ " $* " == *" --cacert $CERTS_DIR/ca/ca.crt "* ]] || return 99
    case "$HEALTH_MODE" in
      healthy-token) printf 'missing authentication token for REST request [/]\n' ;;
      healthy-credentials) printf 'missing authentication credentials for REST request [/]\n' ;;
      connection) return 7 ;;
      unready) printf 'Elasticsearch is starting\n' ;;
      partial) printf 'missing authentication credentials for REST request [/]\n'; return 18 ;;
    esac
  }
  export -f curl
  bash -c "$command" || status=$?
  case "$mode" in
    healthy-*) [[ "$status" == 0 ]] || fail "$version healthcheck rejected $mode response" ;;
    *) [[ "$status" != 0 ]] || fail "$version healthcheck accepted $mode failure" ;;
  esac
)

test_certificate_command() (
  local template=$1 mode=$2 status=0
  local sandbox="$TMP/cert-command-$template-$mode" generated command
  case "$template" in
    current) generated="$TMP/legacy 7.17.0 success/create-certs.yml" ;;
    legacy71) generated="$TMP/legacy 7.17.0 success/create-certs71.yml" ;;
    legacy6) generated="$TMP/legacy 6.8.0 success/create-certs.yml" ;;
  esac
  command=$(awk '/^    command: >/ {body=1; next} body && /^    user:/ {exit} body {print}' "$generated")
  [[ -n "$command" ]] || fail "missing $template certificate command"
  # Redirect container-only paths into the test sandbox before executing its generated command.
  command=${command//\/local\/certs/$sandbox/local-certs}
  command=${command// \/certs/ $sandbox/volume-certs}
  mkdir -p "$sandbox/bin" "$sandbox/config/certificates"
  export CERT_MODE="$mode" CERT_LOG="$sandbox/calls"
  : > "$CERT_LOG"
  cat > "$sandbox/bin/elasticsearch-certutil" <<'EOF'
#!/usr/bin/env bash
echo certificate >> "$CERT_LOG"
[[ "$CERT_MODE" != generation ]] || exit 17
EOF
  cp "$sandbox/bin/elasticsearch-certutil" "$sandbox/bin/elasticsearch-certgen"
  chmod +x "$sandbox/bin/elasticsearch-certutil" "$sandbox/bin/elasticsearch-certgen"
  unzip() { echo unzip >> "$CERT_LOG"; [[ "$CERT_MODE" != unzip ]] || return 18; }
  chown() { echo ownership >> "$CERT_LOG"; }
  chgrp() { echo ownership >> "$CERT_LOG"; }
  yum() { echo yum >> "$CERT_LOG"; return 19; }
  export -f unzip chown chgrp yum
  (cd "$sandbox" && bash -c "$command") > "$sandbox/output" 2>&1 || status=$?
  case "$mode" in
    success)
      [[ "$status" == 0 ]] || fail "$template certificate success failed"
      [[ $(cat "$CERT_LOG") == $'certificate\nunzip\nownership' ]] || fail "$template skipped certificate setup"
      ;;
    generation|unzip)
      [[ "$status" != 0 ]] || fail "$template hid $mode failure"
      assert_absent "$CERT_LOG" ownership
      if [[ "$mode" == generation ]]; then assert_absent "$CERT_LOG" unzip; fi
      ;;
  esac
  assert_absent "$CERT_LOG" yum
)

test_addon() (
  local command=$1 mode=$2 status=0
  VERSION=7.17.0
  WORKDIR="$TMP/$command $mode"
  mkdir "$WORKDIR"
  printf '%s\n' "$VERSION" > "$WORKDIR/VERSION"
  printf 'xpack.security.authc.api_key.enabled: true\n' > "$WORKDIR/elasticsearch.yml"
  : > "$WORKDIR/kibana.yml"
  : > "$WORKDIR/.env"
  local calls="$WORKDIR/calls" output="$WORKDIR/output"
  : > "$calls"
  grabpasswd() { PASSWD=test-password; }
  checkhealth() { :; }
  pullimage() {
    echo "pullimage $*" >> "$calls"
    [[ "$mode" != image ]] || return 17
  }
  sleep() { :; }
  openssl() { printf 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz\n'; }
  compose() {
    echo "compose $*" >> "$calls"
    [[ "$mode" != startup || "$3" != up ]] || return 17
    [[ "$mode:$*" != 'helper:-f snapshot-compose.yml run --rm mc' ]] || return 17
    if [[ "$*" == '-f snapshot-compose.yml ps -q minio01' ]]; then
      [[ "$mode" != container-lookup ]] || return 17
      [[ "$mode" != missing-container ]] || return 0
      printf 'minio-container-id\n'
    fi
    if [[ "$mode" == plugin && "$*" == *elasticsearch-plugin* ]]; then return 17; fi
    if [[ "$mode" == keystore && "$*" == *elasticsearch-keystore* ]]; then return 17; fi
    if [[ "$mode" == restart && "$3" == restart ]]; then return 17; fi
    if [[ "$mode" == import && "$*" == *ldapadd* ]]; then return 17; fi
    return 0
  }
  docker() {
    echo "docker $*" >> "$calls"
    [[ "$*" == "inspect -f {{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}} minio-container-id" ]] || fail "unexpected Docker command: $*"
    [[ "$mode" != inspect ]] || return 17
    printf '192.0.2.20\n'
  }
  curl() {
    echo "curl $*" >> "$calls"
    [[ " $* " == *' -f '* ]] || fail 'add-on API did not reject HTTP errors'
    [[ "$mode" != api ]] || return 22
  }
  ("$command") > "$output" 2>&1 || status=$?
  if [[ "$mode" == success ]]; then
    [[ "$status" == 0 ]] || fail "$command failed: $(cat "$output")"
    local name names=$command
    if [[ "$command" == snapshot ]]; then names='minio01 mc'; fi
    for name in $names; do
      grep -Fxq "  ${name}:" "$WORKDIR/$command-compose.yml" || fail "missing $name service"
    done
    if [[ "$command" == snapshot ]]; then
      local image=cgr.dev/chainguard/minio:latest
      [[ $(grep -Fxc "    image: $image" "$WORKDIR/snapshot-compose.yml") == 2 ]] || fail 'snapshot services do not use the pulled image'
      [[ $(head -n 3 "$calls") == "$(printf 'pullimage %s\ncompose -f snapshot-compose.yml up -d minio01\ncompose -f snapshot-compose.yml run --rm mc' "$image")" ]] || fail 'snapshot did not pull, start MinIO and finish bucket setup before configuring Elasticsearch'
      grep -Fq 'condition: service_healthy' "$WORKDIR/snapshot-compose.yml" || fail 'bucket setup does not wait for MinIO health'
      grep -Fq 'test: ["CMD-SHELL", "MC_HOST_local=http://minio:minio123@localhost:9000 mc --config-dir /tmp/.mc ready local"]' "$WORKDIR/snapshot-compose.yml" || fail 'MinIO healthcheck requires an authenticated alias and writable config directory'
    fi
  else
    [[ "$status" != 0 ]] || fail "$command hid $mode failure"
    case "$command" in
      snapshot) assert_absent "$output" 'Executed minio-snapshot-policy' ;;
      entsearch) assert_absent "$output" 'Started Enterprise Search' ;;
      ldap) assert_absent "$output" 'LDAP configured' ;;
    esac
    if [[ "$mode" == image ]]; then
      [[ ! -e "$WORKDIR/data" && ! -f "$WORKDIR/snapshot-compose.yml" ]] || fail 'snapshot wrote deployment files after image pull failed'
      assert_absent "$calls" 'compose '
    fi
    if [[ "$mode" == image || "$mode" == startup || "$mode" == helper ]]; then
      assert_absent "$calls" 'docker inspect'
      assert_absent "$calls" ' exec '
      assert_absent "$calls" 'curl'
    fi
    if [[ "$mode" == startup ]]; then assert_absent "$calls" ' run '; fi
    if [[ "$mode" == helper ]]; then assert_absent "$calls" ' ps '; fi
    if [[ "$mode" == container-lookup || "$mode" == missing-container ]]; then
      assert_absent "$calls" 'docker inspect'
      assert_absent "$calls" ' exec '
    fi
    if [[ "$mode" == import ]]; then assert_absent "$calls" 'curl'; fi
  fi
)

test_snapshot_helper() (
  local mode=$1 status=0 command sandbox="$TMP/snapshot-helper-$1"
  command=$(awk '/^    entrypoint: >/ {body=1; next} body {print}' "$TMP/snapshot success/snapshot-compose.yml")
  [[ "$command" == *'/bin/sh -ec '* ]] || fail 'snapshot helper does not stop on failed commands'
  mkdir "$sandbox"
  export MINIO_TEST_MODE="$mode" MINIO_TEST_LOG="$sandbox/calls"
  cat > "$sandbox/mc" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MINIO_TEST_LOG"
case "$*" in
  'alias set s3 http://minio01:9000 minio minio123 --api s3v4') [[ "$MINIO_TEST_MODE" != alias ]] || exit 17 ;;
  'mb --ignore-existing s3/elastic') [[ "$MINIO_TEST_MODE" != bucket ]] || exit 18 ;;
  *) exit 19 ;;
esac
EOF
  chmod +x "$sandbox/mc"
  (PATH="$sandbox:$PATH" bash -c "$command") > "$sandbox/output" 2>&1 || status=$?
  if [[ "$mode" == alias ]]; then
    [[ "$status" == 17 && $(wc -l < "$MINIO_TEST_LOG") == 1 ]] || fail 'snapshot helper hid alias failure or continued to bucket creation'
  else
    [[ $(cat "$MINIO_TEST_LOG") == $'alias set s3 http://minio01:9000 minio minio123 --api s3v4\nmb --ignore-existing s3/elastic' ]] || fail 'snapshot helper did not configure the authenticated bucket'
    if [[ "$mode" == bucket ]]; then
      [[ "$status" == 18 ]] || fail 'snapshot helper hid bucket creation failure'
    else
      [[ "$status" == 0 ]] || fail 'snapshot helper failed to create the bucket'
    fi
  fi
)

test_failed_base_stack() (
  local command=$1 status=0
  VERSION=7.17.0
  WORKDIR="$TMP/$command failed base stack"
  stack() { return 17; }
  compose() { fail "$command continued after stack failed"; }
  ("$command") > "$TMP/$command-failed-base-output" 2>&1 || status=$?
  [[ "$status" != 0 ]] || fail "$command hid base stack failure"
  [[ ! -e "$WORKDIR" ]] || fail "$command wrote files after stack failed"
)

for version in 6.8.0 7.1.0 7.5.0 7.17.0; do
  test_legacy_stack "$version" success
  test_legacy_stack "$version" passwords
  for mode in healthy-token healthy-credentials connection unready partial; do
    test_legacy_healthcheck "$version" "$mode"
  done
done
for mode in certificate-startup stack-startup certificate-copy restart repository missing-password partial-passwords interrupted-passwords; do
  test_legacy_stack 7.17.0 "$mode"
done
for template in current legacy71 legacy6; do
  for mode in success generation unzip; do test_certificate_command "$template" "$mode"; done
done
for command in snapshot entsearch ldap; do
  test_failed_base_stack "$command"
  test_addon "$command" success
  test_addon "$command" startup
  test_addon "$command" restart
done
for mode in image helper container-lookup missing-container inspect plugin keystore api; do test_addon snapshot "$mode"; done
for mode in success alias bucket; do test_snapshot_helper "$mode"; done
for mode in import keystore api; do test_addon ldap "$mode"; done

# Only help and validation paths run the full script; all deployment tests stub external services.
export -f tput
for args in 'unknown 8.1.0' 'monitor 6.0.0' 'fleet 6.0.0' 'entsearch 6.0.0'; do
  status=0
  bash "$ROOT/script.sh" $args > "$TMP/dispatch-output" 2>&1 || status=$?
  [[ "$status" != 0 ]] || fail "dispatch reported success for $args"
done
echo 'All failure propagation tests passed.'
