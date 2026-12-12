#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT
mkdir "$TMP/home"
python3() { env HOME="$TMP/home" "$(type -P python3)" "$@"; }

fail() { echo "FAIL: $*" >&2; exit 1; }
assert_mode() {
  [[ $(LC_ALL=C ls -ld "$1" | cut -c1-10) == "$2" ]] || fail "unsafe permissions on $1"
}

test_cleanup() (
  local mode=$1 status=0
  WORKDIR="$TMP/cleanup $mode/elasticstack"
  mkdir -p "$WORKDIR"
  printf 'elastic\n' > "$WORKDIR/PRODUCT"
  printf 'keep credentials\n' > "$WORKDIR/notes"
  printf 'COMPOSE_PROJECT_NAME=es\n' > "$WORKDIR/.env"
  local log="$TMP/cleanup-$mode.log"
  : > "$log"
  docker() {
    printf '%s\n' "$*" >> "$log"
    case "$*" in
      'ps -aq --filter label=com.docker.compose.project=es')
        [[ "$mode" != container-list-failure ]] || return 23
        [[ "$mode" == empty ]] || printf 'aaaaaaaaaaaa\n' ;;
      'network ls -q --filter label=com.docker.compose.project=es')
        [[ "$mode" != network-list-failure ]] || return 23
        [[ "$mode" == empty ]] || printf 'owned-network\n' ;;
      'volume ls -q --filter label=com.docker.compose.project=es')
        [[ "$mode" != volume-list-failure ]] || return 23
        [[ "$mode" == empty ]] || printf 'owned-volume\n' ;;
      'inspect --format {{index .Config.Labels "com.docker.compose.project.working_dir"}} aaaaaaaaaaaa') printf '%s\n' "$WORKDIR" ;;
      'stop --time 30 aaaaaaaaaaaa') [[ "$mode" != container-stop-failure ]] || return 23 ;;
      'rm aaaaaaaaaaaa') [[ "$mode" != container-remove-failure ]] || return 23 ;;
      'network rm owned-network') [[ "$mode" != network-remove-failure ]] || return 23 ;;
      'volume rm owned-volume') [[ "$mode" != volume-remove-failure ]] || return 23 ;;
      *) fail "cleanup targeted unexpected resources: $*" ;;
    esac
    return 0
  }
  rm() {
    [[ "$#" == 3 && "$1" == -rf && "$2" == -- && "$3" == "$WORKDIR" ]] || fail "unsafe deletion arguments: $*"
    [[ "$mode" != directory-remove-failure ]] || return 23
    command rm "$@"
  }
  (cleanup) > "$TMP/cleanup-$mode.output" 2>&1 || status=$?
  case "$mode" in
    success|empty)
      [[ "$status" == 0 && ! -e "$WORKDIR" ]] || fail "cleanup $mode failed" ;;
    *)
      [[ "$status" != 0 && -f "$WORKDIR/notes" ]] || fail "cleanup $mode lost credentials or reported success"
      if grep -Fq 'All cleanedup' "$TMP/cleanup-$mode.output"; then fail 'false cleanup success'; fi ;;
  esac
)

test_cleanup_images() (
  local mode=$1 status=0
  local image_a="sha256:$(printf '%064d' 1)" image_b="sha256:$(printf '%064d' 2)" image_c="sha256:$(printf '%064d' 3)"
  WORKDIR="$TMP/cleanup images $mode/elasticstack"
  mkdir -p "$WORKDIR"
  printf 'elastic\n' > "$WORKDIR/PRODUCT"
  printf 'keep credentials\n' > "$WORKDIR/notes"
  printf 'COMPOSE_PROJECT_NAME=es\n' > "$WORKDIR/.env"
  case "$mode" in
    invalid-reference) printf '%s\n' '--all' > "$WORKDIR/.deployment-images" ;;
    linked-receipt) ln -s "$WORKDIR/notes" "$WORKDIR/.deployment-images" ;;
    tags-only) printf 'manifest:9.0.0\n' > "$WORKDIR/.deployment-images" ;;
    *) printf 'manifest:9.0.0\n%s\n%s\n' "$image_a" "$image_b" > "$WORKDIR/.deployment-images" ;;
  esac
  printf 'services:\n  addon:\n    image: registry.example:5000/compose\n' > "$WORKDIR/addon-compose.yml"
  local log="$TMP/cleanup-images-$mode.log"
  : > "$log"
  docker() {
    printf '%s\n' "$*" >> "$log"
    case "$*" in
      'ps -aq --filter label=com.docker.compose.project=es') if [[ "$mode" != tags-only ]]; then printf 'aaaaaaaaaaaa\n'; fi ;;
      'network ls -q --filter label=com.docker.compose.project=es') printf 'owned-network\n' ;;
      'volume ls -q --filter label=com.docker.compose.project=es') printf 'owned-volume\n' ;;
      'inspect --format {{index .Config.Labels "com.docker.compose.project.working_dir"}} aaaaaaaaaaaa') printf '%s\n' "$WORKDIR" ;;
      'inspect --format {{.Image}} aaaaaaaaaaaa')
        [[ "$mode" != inspect-failure ]] || return 23
        if [[ "$mode" == invalid-image-id ]]; then printf '%s\n' 'invalid'; else printf '%s\n' "$image_a"; fi ;;
      'image ls -a -q --no-trunc')
        [[ "$mode" != image-list-failure ]] || return 23
        printf '%s\n' "$image_a" "$image_c"
        if [[ "$mode" != already-removed ]]; then printf '%s\n' "$image_b"; fi ;;
      "ps -aq --filter ancestor=$image_a"|"ps -aq --filter ancestor=$image_b"|"ps -aq --filter ancestor=$image_c")
        [[ -f "$WORKDIR/.deployment-images" ]] || fail 'lost image receipt before cleanup completed'
        [[ "$mode" != image-users-failure ]] || return 23
        if [[ "$mode" == shared && "$*" == "ps -aq --filter ancestor=$image_b" ]]; then printf 'other-project-container\n'; fi ;;
      "image rm $image_a"|"image rm $image_b"|"image rm $image_c")
        [[ "$mode" != image-remove-failure ]] || return 23
        [[ "$mode:$*" != "shared:image rm $image_b" ]] || fail 'deleted image used by another project' ;;
      'stop --time 30 aaaaaaaaaaaa'|'rm aaaaaaaaaaaa'|'network rm owned-network'|'volume rm owned-volume') : ;;
      *) fail "image cleanup targeted unexpected resources: $*" ;;
    esac
    return 0
  }
  rm() {
    [[ "$#" == 3 && "$1" == -rf && "$2" == -- && "$3" == "$WORKDIR" ]] || fail "unsafe deletion arguments: $*"
    [[ "$mode" != directory-remove-failure ]] || return 23
    command rm "$@"
  }
  (cleanup --images) > "$TMP/cleanup-images-$mode.output" 2>&1 || status=$?
  case "$mode" in
    tags-only)
      [[ "$status" == 0 && ! -e "$WORKDIR" ]] || fail 'cleanup failed with legacy tags'
      if grep -Fq 'image ' "$log"; then fail 'legacy tags were resolved or removed'; fi ;;
    success|shared|already-removed)
      [[ "$status" == 0 && ! -e "$WORKDIR" ]] || fail "image cleanup $mode failed"
      [[ $(grep -Fc "image rm $image_a" "$log") == 1 ]] || fail 'image cleanup did not deduplicate container images'
      if grep -Fxq "image rm $image_c" "$log"; then fail 'unrelated replacement image was removed'; fi
      if [[ "$mode" == already-removed ]]; then
        if grep -Fq "$image_b" "$log"; then fail 'cleanup retried an image that no longer exists'; fi
      elif [[ "$mode" == shared ]]; then
        if grep -Fxq "image rm $image_b" "$log"; then fail 'shared image was removed'; fi
        grep -Eqi 'shared|other container|in use' "$TMP/cleanup-images-$mode.output" || fail 'shared image retention was not reported'
      else
        grep -Fxq "image rm $image_b" "$log" || fail 'manifest image was not removed'
      fi ;;
    image-users-failure|image-remove-failure)
      [[ "$status" != 0 && -f "$WORKDIR/.deployment-images" ]] || fail "image cleanup $mode lost the receipt or reported success"
      grep -Fxq "$image_a" "$WORKDIR/.deployment-images" || fail 'lost live image ID on failure'
      grep -Fq "$image_a" "$TMP/cleanup-images-$mode.output" || fail 'failed image identifier was not reported'
      if grep -Fq 'All cleanedup' "$TMP/cleanup-images-$mode.output"; then fail 'false image cleanup success'; fi ;;
    directory-remove-failure)
      [[ "$status" != 0 && -f "$WORKDIR/notes" ]] || fail 'directory removal failure was not reported'
      grep -Fq 'ancestor=' "$log" || fail 'directory removal preceded image cleanup' ;;
    *)
      [[ "$status" != 0 && -f "$WORKDIR/notes" ]] || fail "image cleanup $mode lost credentials or reported success"
      if [[ "$mode" == inspect-failure || "$mode" == image-list-failure || "$mode" == invalid-reference || "$mode" == invalid-image-id ]]; then
        if grep -Eq '^(stop|rm) ' "$log"; then fail 'resources removed after incomplete image discovery'; fi
      fi ;;
  esac
)

test_pulled_images_are_recorded() (
  WORKDIR="$TMP/image manifest"
  mkdir "$WORKDIR"
  local expected_image="sha256:$(printf '%064d' 1)"
  docker() {
    [[ "$*" == 'image inspect --format {{.Id}} example:9.0.0' ]] || fail "unexpected image operation: $*"
    printf '%s\n' "$expected_image"
  }
  pullimage example:9.0.0 >/dev/null
  assert_mode "$WORKDIR/.deployment-images" -rw-------
  grep -Fxq "$expected_image" "$WORKDIR/.deployment-images" || fail 'existing deployment image not recorded for cleanup'
)

test_secret_permissions() (
  VERSION=$1
  local source=$2 status=0
  WORKDIR="$TMP/existing deployment $VERSION $source"
  mkdir "$WORKDIR"
  cd "$WORKDIR"
  : > .env
  case "$source" in
    env) printf 'ELASTIC_PASSWORD=test-password=ok\nUNUSED=$(touch executed)\n' > .env ;;
    legacy-notes)
      printf 'ELASTIC_PASSWORD=obsolete-bootstrap\n' > .env
      printf 'PASSWORD elastic = test-password=ok\n' > notes ;;
    notes-fallback) printf 'ELASTIC_PASSWORD=test-password=ok\n' > notes ;;
    env-preferred)
      printf 'ELASTIC_PASSWORD=test-password=ok\n' > .env
      printf 'ELASTIC_PASSWORD=obsolete-password\n' > notes ;;
    missing) ;;
  esac
  chmod 755 "$WORKDIR"
  chmod 644 .env
  if [[ -f notes ]]; then chmod 644 notes; fi
  if [[ "$source" == missing ]]; then
    (grabpasswd) >/dev/null || status=$?
    [[ "$status" != 0 ]] || fail 'missing password was accepted'
    exit
  fi
  grabpasswd > "$WORKDIR/password-output"
  if grep -Fq 'test-password' "$WORKDIR/password-output"; then fail 'password printed to console'; fi
  [[ "$PASSWD" == test-password=ok && ! -e executed ]] || fail 'password read failed or executed .env contents'
  assert_mode "$WORKDIR" drwx------
  assert_mode .env -rw-------
  if [[ -f notes ]]; then assert_mode notes -rw-------; fi
)

test_stack() (
  VERSION=$1
  local mode=${2:-success} status=0
  WORKDIR="$TMP/stack $VERSION $mode"
  checkmaxmapcount() { :; }
  checkdocker() { :; }
  checkcontainer() { :; }
  prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=0; }
  mark_initialized() { :; }
  pullimage() { :; }
  chown() { :; }
  checkhealth() { :; }
  curl() { :; }
  openssl() {
    [[ "$mode" != random-failure ]] || return 23
    [[ "$mode:$*" != encryption-failure:'rand -base64 40' ]] || return 23
    printf '%050d\n' 0
  }
  compose() {
    if [[ "$*" == '-f stack-compose.yml restart kibana' ]]; then
      touch "$WORKDIR/restart-called"
      [[ "$mode" != restart-failure ]]
      return $?
    fi
    if [[ "$*" == '-f stack-compose.yml ps -a -q setup' ]]; then
      [[ "$mode" != setup-lookup-failure ]] || return 23
      [[ "$mode" != missing-setup ]] || return 0
      printf 'setup-container\n'
      return 0
    fi
    touch "$WORKDIR/compose-called"
    [[ "$mode" != compose-failure ]] || return 23
    [[ "$mode" != missing-ca ]] || return 0
    printf 'public CA\n' > "$WORKDIR/temp/ca.crt"
  }
  docker() {
    if [[ "$*" == 'wait setup-container' ]]; then
      touch "$WORKDIR/setup-waited"
      [[ "$mode" != setup-wait-failure ]] || return 23
      if [[ "$mode" == setup-failure ]]; then printf '1\n'; else printf '0\n'; fi
      return 0
    fi
    fail "unexpected Docker command: $*"
  }
  (stack) > "$TMP/stack-$VERSION-$mode.output" 2>&1 || status=$?
  if [[ "$mode" != success ]]; then
    [[ "$status" != 0 ]] || fail "stack $mode returned success"
    [[ -s "$WORKDIR/.dashboard-incomplete" ]] || fail 'failed stack was not marked incomplete'
    if grep -Fq 'Complete! - stack deployed' "$TMP/stack-$VERSION-$mode.output"; then fail 'false stack success'; fi
    if [[ "$mode" != restart-failure ]]; then
      [[ ! -e "$WORKDIR/restart-called" ]] || fail "stack continued after $mode"
    fi
    exit
  fi
  [[ "$status" == 0 ]] || fail "stack $VERSION failed"
  [[ -f "$WORKDIR/setup-waited" ]] || fail 'stack did not wait for setup completion'
  assert_mode "$WORKDIR" drwx------
  assert_mode "$WORKDIR/.env" -rw-------
  [[ ! -e "$WORKDIR/notes" ]] || fail 'stack created a duplicate credentials file'
  [[ -s "$WORKDIR/ca.crt" ]] || fail 'missing deployment CA'
  grep -Eq '^ELASTIC_PASSWORD=.+$' "$WORKDIR/.env" || fail 'missing deployment credentials'
  if grep -Fq "$(sed -n 's/^ELASTIC_PASSWORD=//p' "$WORKDIR/.env")" "$TMP/stack-$VERSION-$mode.output"; then fail 'generated password leaked'; fi
  local name
  for name in setup es01 es02 es03 kibana; do
    grep -Fxq "  ${name}:" "$WORKDIR/stack-compose.yml" || fail "missing $name service"
  done
  # Only the public CA is exported; private keys stay in the certificate volume.
  if grep -Eq 'unzip .* /temp|chmod .*777' "$WORKDIR/stack-compose.yml"; then fail 'private keys exported or made public'; fi
)

test_core_errors() (
  local function_name=$1 status=0
  docker() { return 23; }
  ("$function_name" invalid) > "$TMP/$function_name.output" 2>&1 || status=$?
  [[ "$status" != 0 ]] || fail "$function_name swallowed failure"
)

test_container_conflict() (
  local resource=$1 resource_id=$2 expected=$3 status=0
  VERSION=9.1.2
  DEPLOYMENT_PROJECT=es_test
  docker() {
    case "$resource:$*" in
      "$resource:$resource ls -q --filter label=com.docker.compose.project=es_test"|"container:container ls -a -q --filter label=com.docker.compose.project=es_test") [[ "$resource_id" != unrelated ]] || return 0; printf '%s\n' "$resource_id" ;;
    esac
  }
  (checkcontainer) > "$TMP/conflict.output" 2>&1 || status=$?
  if [[ "$expected" == rejected ]]; then
    [[ "$status" != 0 ]] || fail "checkcontainer missed $resource $resource_id"
    grep -Fq "deployment es_test" "$TMP/conflict.output" || fail 'collision did not identify the deployment'
  else
    [[ "$status" == 0 ]] || fail "checkcontainer rejected unrelated $resource $resource_id"
  fi
)

for mode in success empty container-list-failure network-list-failure volume-list-failure container-stop-failure container-remove-failure network-remove-failure volume-remove-failure directory-remove-failure; do
  test_cleanup "$mode"
done
for mode in success shared tags-only already-removed linked-receipt inspect-failure image-list-failure image-users-failure image-remove-failure directory-remove-failure invalid-reference invalid-image-id; do
  test_cleanup_images "$mode"
done
test_pulled_images_are_recorded
for version_number in 7.17.0 9.1.0; do test_secret_permissions "$version_number" env; done
test_secret_permissions 7.17.0 legacy-notes
for source in notes-fallback env-preferred missing; do test_secret_permissions 9.1.0 "$source"; done
for version_number in 8.19.0 9.1.0; do test_stack "$version_number"; done
for mode in compose-failure missing-ca random-failure encryption-failure restart-failure setup-lookup-failure missing-setup setup-wait-failure setup-failure; do test_stack 9.1.0 "$mode"; done
for function_name in version pullimage checkcontainer; do test_core_errors "$function_name"; done
for kind in container network volume; do
  test_container_conflict "$kind" owned-resource rejected
  test_container_conflict "$kind" unrelated allowed
done
echo 'All cleanup, permissions, and core failure regression tests passed.'
