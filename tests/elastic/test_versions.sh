#!/usr/bin/env bash
set -e

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../deployment_labs/elastic" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$ROOT/script.sh")
SCRIPT_ROOT=$ROOT

fail() { echo "FAIL: $*" >&2; exit 1; }

test_addon_version() (
  local addon=$1 requested=$2 installed=$3 expected=$4 status=0 before=''
  VERSION=$requested
  WORKDIR="$TMP/$addon-$requested-$installed"
  local calls="$WORKDIR.calls" output="$WORKDIR.output"
  : > "$calls"
  if [[ "$installed" != new ]]; then
    mkdir "$WORKDIR"
    printf '%s\n' "$installed" > "$WORKDIR/VERSION"
    printf 'preserve config\n' > "$WORKDIR/elasticsearch.yml"
    printf 'preserve environment\n' > "$WORKDIR/.env"
    printf 'preserve credentials\n' > "$WORKDIR/notes"
    before=$(cksum "$WORKDIR"/{VERSION,elasticsearch.yml,.env,notes})
  fi
  stack() { echo stack >> "$calls"; return 17; }
  grabpasswd() { echo credentials >> "$calls"; return 17; }
  pullimage() { echo image >> "$calls"; return 17; }
  docker() { echo docker >> "$calls"; return 17; }
  compose() { echo compose >> "$calls"; return 17; }
  curl() { echo curl >> "$calls"; return 17; }

  ("$addon" "$requested") > "$output" 2>&1 || status=$?
  [[ "$status" != 0 ]] || fail "$addon $requested on $installed unexpectedly completed"
  if [[ "$expected" == accepted ]]; then
    [[ $(cat "$calls") == credentials ]] || fail "$addon rejected supported $requested on $installed: $(cat "$output")"
  else
    [[ ! -s "$calls" ]] || fail "$addon $requested on $installed performed work before rejecting the version"
  fi
  if [[ "$installed" == new ]]; then
    [[ ! -e "$WORKDIR" ]] || fail "$addon $requested created a deployment before rejecting the version"
  else
    [[ $(cksum "$WORKDIR"/{VERSION,elasticsearch.yml,.env,notes}) == "$before" ]] || fail "$addon changed an existing deployment during version validation"
    [[ $(ls -A "$WORKDIR" | wc -l) == 4 ]] || fail "$addon created files during version validation"
  fi
)

test_api_key_config() (
  VERSION=$1
  local expected=$2 status=0
  WORKDIR="$TMP/stack-$VERSION"
  checkmaxmapcount() { :; }
  checkdocker() { :; }
  checkcontainer() { :; }
  prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=0; }
  mark_initialized() { :; }
  pullimage() { :; }
  chown() { :; }
  openssl() { printf 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz\n'; }
  # Stop at certificate generation; only the generated configuration is under test.
  compose() { return 17; }
  (stack) > "$TMP/stack-$VERSION.output" 2>&1 || status=$?
  [[ "$status" != 0 && -f "$WORKDIR/elasticsearch.yml" ]] || fail "missing Elasticsearch $VERSION configuration"
  if [[ "$expected" == enabled ]]; then
    grep -Fxq 'xpack.security.authc.api_key.enabled: true' "$WORKDIR/elasticsearch.yml" || fail "$VERSION omitted supported API keys"
  elif grep -Fq 'xpack.security.authc.api_key.enabled' "$WORKDIR/elasticsearch.yml"; then
    fail "$VERSION enables unsupported API keys"
  fi
)

for version_number in 6.0.0 6.6.99; do test_api_key_config "$version_number" absent; done
for version_number in 6.7.0 7.17.0; do test_api_key_config "$version_number" enabled; done

for installed in new 7.12.99 9.0.0; do test_addon_version fleet 7.12.99 "$installed" rejected; done
test_addon_version fleet 7.13.0 7.12.99 rejected
for version_number in 7.13.0 8.19.0 9.0.0; do test_addon_version fleet "$version_number" "$version_number" accepted; done

for version_number in 7.6.99 9.0.0; do
  test_addon_version entsearch "$version_number" new rejected
  test_addon_version entsearch "$version_number" 9.0.0 rejected
done
test_addon_version entsearch 8.19.0 9.0.0 rejected
test_addon_version entsearch 7.7.0 7.6.99 rejected
for version_number in 7.7.0 8.19.0; do test_addon_version entsearch "$version_number" "$version_number" accepted; done

for installed in new 6.8.0 9.0.0; do test_addon_version ldap 6.8.0 "$installed" rejected; done
test_addon_version ldap 9.0.0 6.8.0 rejected
for version_number in 7.0.0 9.0.0; do test_addon_version ldap "$version_number" "$version_number" accepted; done

for version_number in 7.16.0 8.19.0 9.0.0; do
  test_addon_version apm "$version_number" new rejected
  test_addon_version apm "$version_number" 9.0.0 rejected
done
test_addon_version apm 7.15.0 7.14.0 rejected
for version_number in 6.8.0 7.15.99; do test_addon_version apm "$version_number" "$version_number" accepted; done

# Exercise command dispatch with only rejected versions; no external checks should run.
docker() { echo docker >> "$VERSION_CALLS"; return 17; }
sysctl() { echo sysctl >> "$VERSION_CALLS"; return 17; }
export -f tput docker sysctl
export VERSION_CALLS="$TMP/dispatch-calls"
: > "$VERSION_CALLS"
for args in 'fleet 7.12.99' 'entsearch 7.6.99' 'entsearch 9.0.0' 'ldap 6.8.0' 'apm 7.16.0' 'apm 9.0.0'; do
  status=0
  bash "$ROOT/script.sh" $args > "$TMP/dispatch-output" 2>&1 || status=$?
  [[ "$status" != 0 ]] || fail "dispatch accepted $args"
done
[[ ! -s "$VERSION_CALLS" ]] || fail 'unsupported dispatch reached deployment checks'

echo 'All version compatibility regression tests passed.'
