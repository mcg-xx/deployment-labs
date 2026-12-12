#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
unset WORKDIR
workdir_test_home="$TMP/home"
export WORKDIR_TEST_LOG="$TMP/docker.log"
mkdir -p "$workdir_test_home" "$TMP/bin"
export PATH="$TMP/bin:$PATH"

fail() { echo "FAIL: $*" >&2; exit 1; }
run_script() { env HOME="$workdir_test_home" bash "$ROOT/script.sh" "$@"; }

cat > "$TMP/bin/docker" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$WORKDIR_TEST_LOG"
[[ "${DOCKER_MODE:-}" != unsafe ]] || exit 97
case "$*" in
  'info'|'compose version') ;;
  'ps -a --format {{.ID}}') if [[ "${DOCKER_MODE:-}" == forwarded ]]; then printf 'forwarded-container\n'; fi ;;
  'inspect --format '*' forwarded-container') printf '{"9200/tcp":[{"HostIp":"0.0.0.0","HostPort":"9200"}]}\tnull\t{}\n' ;;
  'container ls -a -q --filter label=com.docker.compose.project=es_'*|'network ls -q --filter label=com.docker.compose.project=es_'*|'volume ls -q --filter label=com.docker.compose.project=es_'*) ;;
  'ps -aq --filter label=com.docker.compose.project=es'*) printf 'aaaaaaaaaaaa\n' ;;
  'network ls -q --filter label=com.docker.compose.project=es') printf 'owned-network\n' ;;
  'volume ls -q --filter label=com.docker.compose.project=es') printf 'owned-volume\n' ;;
  'stop --time 30 aaaaaaaaaaaa'|'rm aaaaaaaaaaaa'|'network rm owned-network'|'volume rm owned-volume') ;;
  'inspect --format {{.Image}} aaaaaaaaaaaa'|'image ls -a -q --no-trunc') printf 'sha256:%064d\n' 1 ;;
  'inspect --format {{index .Config.Labels "com.docker.compose.project.working_dir"}} aaaaaaaaaaaa') printf '%s\n' "${WORKDIR:-$TEST_OWNER}" ;;
  'ps -aq --filter ancestor=sha256:'*|'image rm sha256:'*) ;;
  'image inspect '*|'pull '*) exit 17 ;;
  *) echo "Unexpected Docker call: $*" >&2; exit 98 ;;
esac
EOF
cat > "$TMP/bin/sysctl" <<'EOF'
#!/usr/bin/env bash
[[ "$*" == '-n vm.max_map_count' ]] || exit 98
printf '1048576\n'
EOF
printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/bin/tput"
cp "$TMP/bin/tput" "$TMP/bin/jq"
chmod +x "$TMP/bin/"*

test_deploy() {
  local expected=$1 status=0
  shift
  run_script "$@" > "$TMP/deploy.output" 2>&1 || status=$?
  [[ "$status" != 0 && -f "$expected/VERSION" ]] || fail "deployment did not use $expected: $(cat "$TMP/deploy.output")"
  [[ $(cat "$expected/VERSION") == 9.1.2 ]] || fail 'deployment wrote the wrong version'
  [[ -s "$expected/.dashboard-incomplete" ]] || fail 'CLI pull failure did not leave a marker'
  grep -Fq 'Unable to pull' "$TMP/deploy.output" || fail 'deployment failed before reaching the mocked image pull'
}

DOCKER_MODE=forwarded test_deploy "$workdir_test_home/elasticstack_912" stack 9.1.2
[[ ! -e "$workdir_test_home/elasticstack" ]] || fail 'new deployment used the legacy directory'
[[ $(sed -n 's/^PORT_OFFSET=//p' "$workdir_test_home/elasticstack_912/.env") != 0 ]] || fail 'deployment reused a stopped container host port'

custom="$TMP/custom deployment_912"
WORKDIR="$custom" test_deploy "$custom" stack 9.1.2
[[ ! -e "${custom}_912" ]] || fail 'explicit WORKDIR received a second suffix'
WORKDIR="$TMP/exact path" test_deploy "$TMP/exact path" stack 9.1.2
first_project=$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' "$workdir_test_home/elasticstack_912/.env")
custom_project=$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' "$custom/.env")
[[ "$first_project" != es && "$first_project" != "$custom_project" ]] || fail 'same-version custom deployments share a Compose project'
[[ $(sed -n 's/^PORT_OFFSET=//p' "$custom/.env") != $(sed -n 's/^PORT_OFFSET=//p' "$workdir_test_home/elasticstack_912/.env") ]] || fail 'same-version deployments share ports'
touch "$custom/monitor-compose.yml"
WORKDIR="$custom" run_script monitor 9.1.2 > "$TMP/addon.output" 2>&1 && fail 'existing custom add-on should stop the command'
grep -Fq 'monitor-compose.yml already exists' "$TMP/addon.output" || fail 'add-on did not use the explicit WORKDIR'

mkdir "$workdir_test_home/elasticstack_913" "$workdir_test_home/elasticstack"
printf 'keep sibling\n' > "$workdir_test_home/elasticstack_913/notes"
printf 'keep legacy\n' > "$workdir_test_home/elasticstack/notes"
printf 'COMPOSE_PROJECT_NAME=es\n' > "$workdir_test_home/elasticstack/.env"
: > "$WORKDIR_TEST_LOG"
export TEST_OWNER="$workdir_test_home/elasticstack_912"
WORKDIR="$custom" run_script cleanup 9.1.3 > "$TMP/mismatch.output" 2>&1 && fail 'cleanup accepted an incorrect explicit version'
[[ ! -s "$WORKDIR_TEST_LOG" && -f "$custom/.env" ]] || fail 'version mismatch reached Docker or changed files'
run_script cleanup 9.1.2 --images > "$TMP/cleanup.output" 2>&1 || fail "versioned cleanup failed: $(cat "$TMP/cleanup.output")"
grep -Fq "label=com.docker.compose.project=$first_project" "$WORKDIR_TEST_LOG" || fail 'cleanup did not use the selected project'
if grep -Fxq 'ps -aq --filter label=com.docker.compose.project=es' "$WORKDIR_TEST_LOG"; then fail 'cleanup targeted the legacy project'; fi
[[ ! -e "$workdir_test_home/elasticstack_912" && -f "$workdir_test_home/elasticstack_913/notes" && -f "$workdir_test_home/elasticstack/notes" ]] || fail 'versioned cleanup removed a sibling or retained its target'
WORKDIR="$custom" run_script cleanup 9.1.2 --images > "$TMP/cleanup.output" 2>&1 || fail 'custom cleanup failed'
[[ ! -e "$custom" && -f "$TMP/exact path/VERSION" ]] || fail 'custom cleanup removed a sibling or retained its target'
WORKDIR="$TMP/exact path" run_script cleanup > "$TMP/cleanup.output" 2>&1 || fail 'exact unsuffixed cleanup failed'
[[ ! -e "$TMP/exact path" ]] || fail 'custom cleanup changed the exact unsuffixed directory'

printf '9.1.2\n' > "$workdir_test_home/elasticstack/VERSION"
touch "$workdir_test_home/elasticstack/monitor-compose.yml"
status=0
run_script monitor 9.1.2 > "$TMP/addon.output" 2>&1 || status=$?
[[ "$status" != 0 && ! -e "$workdir_test_home/elasticstack_912" ]] || fail 'legacy add-on created another deployment'
grep -Fq 'monitor-compose.yml already exists' "$TMP/addon.output" || fail 'legacy add-on did not find the matching deployment'
printf '9.1.1\n' > "$workdir_test_home/elasticstack/VERSION"
test_deploy "$workdir_test_home/elasticstack_912" stack 9.1.2
printf '9.1.2\n' > "$workdir_test_home/elasticstack/VERSION"
rm "$workdir_test_home/elasticstack/monitor-compose.yml"
touch "$workdir_test_home/elasticstack_912/monitor-compose.yml"
run_script monitor 9.1.2 > "$TMP/addon.output" 2>&1 && fail 'existing add-on should stop the command'
grep -Fq 'monitor-compose.yml already exists' "$TMP/addon.output" || fail 'add-on preferred legacy files over the versioned deployment'
export TEST_OWNER="$workdir_test_home/elasticstack"
run_script cleanup --images > "$TMP/cleanup.output" 2>&1 || fail 'legacy cleanup failed'
[[ ! -e "$workdir_test_home/elasticstack" && -f "$workdir_test_home/elasticstack_912/VERSION" && -f "$workdir_test_home/elasticstack_913/notes" ]] || fail 'legacy cleanup removed a versioned sibling or retained its target'

ln -s "$workdir_test_home" "$TMP/home-alias"
ln -s / "$TMP/root-alias"
for unsafe in '' / // "$workdir_test_home" "$workdir_test_home/" "$TMP" . .. relative "$workdir_test_home/." "$workdir_test_home/../home" "$TMP/home-alias" "$TMP/home-alias/" "$TMP/root-alias/${workdir_test_home#/}"; do
  : > "$WORKDIR_TEST_LOG"
  if WORKDIR="$unsafe" DOCKER_MODE=unsafe run_script cleanup > "$TMP/unsafe.output" 2>&1; then
    fail "cleanup accepted unsafe directory: $unsafe"
  fi
  [[ ! -s "$WORKDIR_TEST_LOG" ]] || fail "cleanup touched Docker before rejecting unsafe directory: $unsafe"
done
[[ -f "$workdir_test_home/elasticstack_912/VERSION" && -f "$workdir_test_home/elasticstack_913/notes" ]] || fail 'invalid cleanup changed deployment files'

test_sample_command() (
  local mode=$1
  export WORKDIR="$TMP/samples $mode" SAMPLE_MODE="$mode"
  mkdir "$WORKDIR"
  printf 'elastic\n' > "$WORKDIR/PRODUCT"
  printf '9.1.2\n' > "$WORKDIR/VERSION"
  printf 'minimal\n' > "$WORKDIR/SETUP"
  printf 'COMPOSE_PROJECT_NAME=es_sample_%s\nPORT_OFFSET=%s\nELASTIC_PASSWORD=private-test-value\n' "$mode" "$2" > "$WORKDIR/.env"
  touch "$WORKDIR/stack-compose.yml"
  if [[ "$mode" == existing ]]; then printf 'previous failed component\n' > "$WORKDIR/.dashboard-incomplete"; fi
  local status=0
  run_script datagen 9.1.2 > "$TMP/sample-$mode.output" 2>&1 || status=$?
  if grep -Fq 'private-test-value' "$TMP/sample-$mode.output"; then fail 'sample command printed credentials'; fi
  if [[ "$mode" == failed ]]; then
    [[ "$status" != 0 && -s "$WORKDIR/.dashboard-incomplete" && ! -e "$WORKDIR/datagen-compose.yml" ]] || fail 'failed sample setup did not retain a marker'
  else
    [[ "$status" == 0 && -f "$WORKDIR/datagen-compose.yml" ]] || fail "sample command failed in $mode"
    if [[ "$mode" == existing ]]; then
      grep -Fxq 'previous failed component' "$WORKDIR/.dashboard-incomplete" || fail 'sample command masked an earlier failure'
    else
      [[ ! -e "$WORKDIR/.dashboard-incomplete" ]] || fail 'sample command left an incorrect failure marker'
    fi
  fi
)
export REAL_PYTHON
REAL_PYTHON=$(type -P python3)
cat > "$TMP/bin/python3" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == */ui/scenarios.py && "$2" == install ]]; then
  [[ "$#" == 4 && "$3" == "$WORKDIR" && "$4" == 9.1.2 ]] || exit 91
  [[ -s "$WORKDIR/.dashboard-incomplete" ]] || exit 92
  read -r password
  [[ "$password" == private-test-value ]] || exit 93
  [[ "$SAMPLE_MODE" != failed ]] || exit 94
  touch "$WORKDIR/datagen-compose.yml"
else
  exec "$REAL_PYTHON" "$@"
fi
EOF
printf '#!/usr/bin/env bash\necho "{}"\n' > "$TMP/bin/curl"
chmod +x "$TMP/bin/python3" "$TMP/bin/curl"
test_sample_command success 30000
test_sample_command failed 40000
test_sample_command existing 50000

echo 'All deployment directory and cleanup regression tests passed.'
