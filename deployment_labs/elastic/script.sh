#!/usr/bin/env bash

# justin lim <justin@isthecoolest.ninja>
# version 9.0 - added ldap & frozen tier
# version 8.0 - added fleet settings
# version 7.0 - added ES 8 only
# version 6.2 - changed the way fleet is bootstrapped
# version 6.1 - added additional functions and cleaned up
# version 5.0 - added fleet
# version 4.0 - added apm-server & enterprise search(still needs some work on es but its functional)
# version 3.0 - added minio & snapshots
# version 2.0 - added monitoring option
# version 1.0 - 3 node deployment with kibana

# $ curl -fsSL https://raw.githubusercontent.com/jlim0930/scripts/master/deploy-elastic.sh -o deploy-elastic.sh

# es01 is exposed on 9200 with SSL
# es02 is exposed on 9201 without SSL ( only for < 8.0.0 )
# kibana is exposed on 5601 with SSL
# enterprise-search is exposed on 3002 without SSL
# fleet is exposed on 8220

###############################################################################################################

# configurable vars
HEAP="512m"

###############################################################################################################

# set WORKDIR
created_marker=''
cleanup_version=''
WORKDIR_SET=${WORKDIR+x}
WORKDIR=${WORKDIR-${HOME}/elasticstack}
SCRIPT_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

###############################################################################################################

# colors
red=`tput setaf 1`
green=`tput setaf 2`
blue=`tput setaf 14`
reset=`tput sgr0`

###############################################################################################################

# help function
help()
{
  echo "${green}This script targets Elasticsearch 6.x-9.x; Fleet supports 7.13.0+${reset}"
  echo "Docker Compose can be installed as docker compose or docker-compose."
  echo "Fleet 9.x uses the elastic-agent image namespace and current Kibana Fleet APIs."
  echo ""
  echo "${green}Usage:${reset} ./`basename $0` command version [setup]"
  echo ""
  echo "${blue}COMMANDS:${reset}"
  echo "     ${green}stack|build|start${reset} - will stand up a basic elasticsearch 3 node cluster and 1 kibana"
  echo "       setups: cluster (default), minimal, lifecycle, ingestion, multi-cluster, dedicated"
  echo "       Other setups require Elasticsearch 8+, Python 3 and docker compose with JSON config support."
  echo "       The dashboard adds Fleet to ingestion; from the CLI run fleet VERSION after stack VERSION ingestion."
  echo "       Guided scenarios require Elastic 8 or later and include sample data."
  python3 "$SCRIPT_ROOT/ui/scenarios.py" list
  echo "     ${green}datagen${reset} - add 24 synthetic web requests to lab-events on an existing stack"
  echo "     ${green}monitor${reset} - will stand up a stack with metricbeats monitoring"
  echo "     ${green}snapshot${reset} - will stand up a stack with minio (http) as snapshot repository"
  echo "     ${green}fleet${reset} - will stand up a stack wtih a fleet server"
  echo "     ${green}ldap${reset} - will stand up a stack wtih an LDAP server and configures realm"
  echo "     ${green}entsearch${reset} - will stand up a stack with enterprise search"
  echo "     ${green}apm${reset} - will stand up a stack with apmserver"
  echo ""
  echo "     ${green}cleanup${reset} - cleanup the deployment and delete it and all of its resources minus images"
  echo "     ${green}cleanup --images${reset} - also delete deployment images unused by other containers"
  echo "     ${green}cleanup VERSION [--images]${reset} - cleanup the selected version's deployment"
  echo "Default directory: ~/elasticstack_VERSION (9.1.2 becomes elasticstack_912)."
  echo "Set WORKDIR to use an exact deployment directory for every command, including cleanup."
  echo ""
  echo "Each ${blue}command${reset} is additive, if you stood up a basic stack and want to add on monitoring just run the ${blue}command${reset} again with COMMAND as monitor and it will add it to the same stack"
  echo ""
  echo "${blue}MATRIX${reset}"
  fmt="%20s %10s %10s %10s %10s\n"
  printf "$fmt" "" "6.x" "7.x" "8.x" "9.x"
  printf "$fmt" "elasticstack" "*" "*" "*" "*"
  printf "$fmt" "monitoring" "6.5.0+" "*" "*" "*"
  printf "$fmt" "snapshot" "*" "*" "*" "*"
  printf "$fmt" "fleet" "x" "7.13.0+" "*" "*"
  printf "$fmt" "ldap" "x" "*" "*" "*"
  printf "$fmt" "enterprise search" "x" "7.7.0+" "*" "x"
  printf "$fmt" "apm server" "*" "-7.16.0" "x" "x"
  echo ""
  echo "apm server was moved to fleet integrations starting 7.16.0 - Please use fleet"
  echo ""
  echo "After deployment, credentials are stored in the deployment directory's .env file."
  echo "Each deployment has its own project and published ports; see .env and the startup output."
  echo ""
} # end of help function

###############################################################################################################

# functions

# spinner
spinner() {
  local PROC="${1}"
  local CL SPINNER i

  tput civis

  # Clear Line
  CL="\e[2K"
  # Spinner Character
  SPINNER="⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

  while kill -0 "$PROC" 2>/dev/null; do
    for (( i=0; i<${#SPINNER}; i++ )); do
      sleep 0.05
      printf "${CL}${SPINNER:$i:1} ${2}\r"
    done
  done

  tput cnorm
} # end spinner

# check for version and make sure its [6..9].x.x and assign MAJOR MINOR BUGFIX number
version() {
  if [ -z "${1}" ]; then
    help
    exit 1
  else
    re="^[6-9]{1}[.][0-9]{1,2}[.][0-9]{1,2}$"
    if [[ ${1} =~ ${re} ]]; then
      MAJOR="$(echo ${1} | awk -F. '{ print $1 }')"
      MINOR="$(echo ${1} | awk -F. '{ print $2 }')"
      BUGFIX="$(echo ${1} | awk -F. '{ print $3 }')"
    else
      help
      exit 1
    fi
  fi
} # end of version function

# function used for version checking and comparing
checkversion() {
  echo "$@" | awk -F. '{ printf("%d%03d%03d%03d\n", $1,$2,$3,$4); }'
} # end of checkversion function

select_workdir() {
  [ "$WORKDIR_SET" != x ] || return 0
  WORKDIR="${HOME}/elasticstack_${VERSION//./}"
  if [ ! -e "$WORKDIR" ] && [ -f "${HOME}/elasticstack/VERSION" ] && [ "$(cat "${HOME}/elasticstack/VERSION")" = "$VERSION" ]; then
    WORKDIR="${HOME}/elasticstack"
  fi
}

validate_workdir() {
  local resolved="$WORKDIR" suffix= home_dir
  case "$WORKDIR" in
    /*) ;;
    *) echo 'Refusing an invalid deployment directory: use an absolute path.' >&2; return 1 ;;
  esac
  case "$WORKDIR/" in
    */./*|*/../*) echo 'Refusing a deployment directory containing . or .. components.' >&2; return 1 ;;
  esac
  if [[ -L "$WORKDIR" ]]; then
    echo 'Choose a deployment directory, not a symbolic link.' >&2
    return 1
  fi
  while [ ! -e "$resolved" ] && [ ! -L "$resolved" ]; do
    suffix="/${resolved##*/}$suffix"
    resolved=${resolved%/*}
    resolved=${resolved:-/}
  done
  resolved="$(cd -- "$resolved" && pwd -P)$suffix" || return 1
  home_dir=$(cd -- "$HOME" && pwd -P) || return 1
  while [[ "$resolved" = //* ]]; do resolved=${resolved#/}; done
  while [[ "$home_dir" = //* ]]; do home_dir=${home_dir#/}; done
  if [[ "$resolved" = / || "$home_dir" = "$resolved" || "$home_dir" = "$resolved/"* ]]; then
    echo 'Refusing to use root, the home directory, or its ancestors as a deployment directory.' >&2
    return 1
  fi
  WORKDIR=$resolved
}

# Read only deployment settings; .env also contains secrets and must never be sourced.
load_deployment() {
  local key value project_seen= offset_seen=
  if [ -L "$WORKDIR/PRODUCT" ] || [ -L "$WORKDIR/.env" ] || { [ -e "$WORKDIR/PRODUCT" ] && [ "$(cat "$WORKDIR/PRODUCT")" != elastic ]; }; then
    echo 'Refusing to use this directory. Choose a separate Elastic lab directory.' >&2
    return 1
  fi
  DEPLOYMENT_PROJECT=es
  PORT_OFFSET=0
  if [ -f "$WORKDIR/.env" ]; then
    while IFS='=' read -r key value || [ -n "$key" ]; do
      case "$key" in
        COMPOSE_PROJECT_NAME)
          if [ -n "$project_seen" ]; then echo 'Duplicate deployment project in .env.' >&2; return 1; fi
          DEPLOYMENT_PROJECT=$value; project_seen=yes ;;
        PORT_OFFSET)
          if [ -n "$offset_seen" ]; then echo 'Duplicate deployment port offset in .env.' >&2; return 1; fi
          PORT_OFFSET=$value; offset_seen=yes ;;
      esac
    done < "$WORKDIR/.env"
  fi
  if [[ ! "$DEPLOYMENT_PROJECT" =~ ^[a-z0-9][a-z0-9_-]{0,62}$ || ! "$PORT_OFFSET" =~ ^[0-9]{1,5}$ ]] || (( 10#$PORT_OFFSET > 56000 || 10#$PORT_OFFSET % 100 != 0 )); then
    echo 'The deployment project or port offset in .env is invalid.' >&2
    return 1
  fi
  ES_PORT=$((9200 + 10#$PORT_OFFSET))
  KIBANA_PORT=$((5601 + 10#$PORT_OFFSET))
  FLEET_PORT=$((8220 + 10#$PORT_OFFSET))
  APM_PORT=$((8200 + 10#$PORT_OFFSET))
  MINIO_PORT=$((9000 + 10#$PORT_OFFSET))
  ENTSEARCH_PORT=$((3002 + 10#$PORT_OFFSET))
  LDAP_PORT=$((389 + 10#$PORT_OFFSET))
  SECONDARY_ES_PORT=$((9201 + 10#$PORT_OFFSET))
  SECONDARY_TRANSPORT_PORT=$((9301 + 10#$PORT_OFFSET))
}

prepare_deployment() {
  local settings
  settings=$(python3 "$SCRIPT_ROOT/ui/deployments.py" create-config "$WORKDIR" "$VERSION") || return 1
  read -r DEPLOYMENT_PROJECT PORT_OFFSET <<< "$settings"
  if [[ ! "$DEPLOYMENT_PROJECT" =~ ^[a-z0-9][a-z0-9_-]{0,62}$ || ! "$PORT_OFFSET" =~ ^[0-9]{1,5}$ ]] || (( 10#$PORT_OFFSET > 56000 || 10#$PORT_OFFSET % 100 != 0 )); then
    echo 'Unable to allocate a valid deployment project and ports.' >&2
    return 1
  fi
}

# WSL distributions and Docker Desktop's WSL 2 backend share the Linux kernel.
is_wsl() {
  case "$(uname -r)" in
    *[Mm]icrosoft*|*[Ww][Ss][Ll]*) return 0 ;;
    *) return 1 ;;
  esac
}

# Check the minimum, without lowering a host's existing kernel limit.
checkmaxmapcount() {
  [ "$(uname -s)" != Darwin ] || return 0
  local count
  if count=$(sysctl -n vm.max_map_count 2>/dev/null) && [[ "$count" =~ ^[0-9]+$ ]] && [ "$count" -ge 1048576 ]; then
    echo "${green}[DEBUG]${reset} vm.max_map_count is ${count} (minimum 1048576)... proceeding"
    return 0
  fi
  echo "${red}[DEBUG]${reset} Cannot verify vm.max_map_count >= 1048576. Run sudo sysctl -w vm.max_map_count=1048576 on the Docker host." >&2
  if is_wsl; then
    echo 'Use WSL 2. For Docker Desktop, start its WSL 2 engine and run in PowerShell: wsl -d docker-desktop -u root -- sysctl -w vm.max_map_count=1048576' >&2
    echo 'See README.md: Windows 11 with WSL 2 for persistent configuration.' >&2
  fi
  return 1
} # end of checkmaxmapcount function

# Detect lazily so add-ons on an existing stack also select the installed Compose command.
compose() {
  if [ ${#COMPOSE[@]} -eq 0 ]; then
    if docker compose version >/dev/null 2>&1; then
      COMPOSE=(docker compose)
    elif docker-compose version >/dev/null 2>&1; then
      COMPOSE=(docker-compose)
    else
      echo "${red}[DEBUG]${reset} Neither docker compose nor docker-compose is available. Please install Docker Compose." >&2
      exit 1
    fi
  fi
  load_deployment || return 1
  COMPOSE_PROJECT_NAME="$DEPLOYMENT_PROJECT" "${COMPOSE[@]}" "$@"
}

# check to ensure docker is running and you can run docker commands
checkdocker() {
  # check to ensure docker is installed or exit
  docker info >/dev/null 2>&1
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Docker is not running or you are not part of the docker group"
    if is_wsl; then
      echo 'For Docker Desktop, enable the WSL 2 engine, Linux containers, and Settings > Resources > WSL Integration for this distribution.' >&2
    fi
    exit 1
  fi

  # check to ensure either Docker Compose installation is available
  compose version >/dev/null || exit 1

  # check to ensure jq is installed or exit
  if ! [ -x "$(command -v jq)" ]; then
    echo "${red}[DEBUG]${reset} jq is not installed.  Please install jq and try again"
    exit 1
  fi

} # end of checkdocker function

# Only resources belonging to this deployment can conflict with creation.
checkcontainer() {
  local kind existing
  local -a flags
  for kind in container network volume; do
    flags=(-q)
    if [ "$kind" = container ]; then flags=(-a -q); fi
    existing=$(docker "$kind" ls "${flags[@]}" --filter "label=com.docker.compose.project=$DEPLOYMENT_PROJECT") || return 1
    if [ -n "$existing" ]; then
      echo "Docker $kind resources already exist for deployment $DEPLOYMENT_PROJECT." >&2
      return 1
    fi
  done
}

base_setup() {
  case "$1" in
    cluster|minimal|lifecycle|ingestion|multi-cluster|dedicated) printf '%s\n' "$1" ;;
    *) python3 "$SCRIPT_ROOT/ui/scenarios.py" preset -- "$1" ;;
  esac
}

load_topology() {
  load_deployment || return 1
  local setup=cluster nodes expected_nodes output_nodes monitor_nodes name
  if [ -f "$WORKDIR/SETUP" ]; then setup=$(cat "$WORKDIR/SETUP") || return 1; fi
  setup=$(base_setup "$setup") || return 1
  case "$setup" in
    cluster) expected_nodes='es01 es02 es03' ;;
    minimal|ingestion) expected_nodes=es01 ;;
    lifecycle|multi-cluster) expected_nodes='es01 es02' ;;
    dedicated) expected_nodes='es01 es02 es03 es04 es05' ;;
    *) echo 'The deployment setup marker is invalid.' >&2; return 1 ;;
  esac
  nodes=$expected_nodes
  if [ -f "$WORKDIR/ES_NODES" ]; then nodes=$(cat "$WORKDIR/ES_NODES") || return 1; fi
  if [ "$nodes" != "$expected_nodes" ]; then echo 'The Elasticsearch node marker does not match the setup.' >&2; return 1; fi
  ES_NODES=$nodes
  output_nodes=es01
  monitor_nodes=$nodes
  if [ "$setup" = cluster ]; then output_nodes=$nodes; fi
  if [ "$setup" = multi-cluster ]; then monitor_nodes=es01; fi
  ES_OUTPUT_HOSTS= ES_MONITOR_HOSTS=
  for name in $output_nodes; do ES_OUTPUT_HOSTS+="${ES_OUTPUT_HOSTS:+, }\"https://$name:9200\""; done
  for name in $monitor_nodes; do ES_MONITOR_HOSTS+="${ES_MONITOR_HOSTS:+, }\"https://$name:9200\""; done
  ES_HEALTH=yellow
  if [ "$setup" = cluster ]; then ES_HEALTH=green; fi
}

checkhealth() {
  load_topology || return 1
  local deadline=$((SECONDS + 120)) response pid port=${1:-$ES_PORT}
  echo ""
  (
    while (( SECONDS < deadline )); do
      if response=$(curl -f -s --connect-timeout 5 --max-time 10 --cacert "${WORKDIR}/ca.crt" -u "elastic:${PASSWD}" "https://localhost:$port/_cluster/health"); then
        jq -e --arg minimum "$ES_HEALTH" '.status == "green" or ($minimum == "yellow" and .status == "yellow")' <<< "$response" >/dev/null 2>&1 && exit 0
      fi
      sleep 2
    done
    echo "${red}[DEBUG]${reset} Timed out waiting for a ${ES_HEALTH} Elasticsearch cluster" >&2
    exit 1
  ) &
  pid=$!
  spinner "$pid" "${blue}[DEBUG]${reset} Checking cluster health (about 2 minutes maximum)."
  wait "$pid" || return 1
  echo ""
}

checkfleet() {
  load_deployment || return 1
  local deadline=$((SECONDS + 120)) response pid
  echo ""
  (
    while (( SECONDS < deadline )); do
      if response=$(curl -f -s -k --connect-timeout 5 --max-time 10 https://localhost:${FLEET_PORT}/api/status); then
        jq -e '.status == "HEALTHY"' <<< "$response" >/dev/null 2>&1 && exit 0
      fi
      sleep 2
    done
    echo "${red}[DEBUG]${reset} Timed out waiting for Fleet Server health" >&2
    exit 1
  ) &
  pid=$!
  spinner "$pid" "${blue}[DEBUG]${reset} Checking Fleet Server health (about 2 minutes maximum)."
  wait "$pid" || return 1
  echo ""
}

# grab the elastic password
grabpasswd() {
  chmod 700 "$WORKDIR" || exit 1
  PASSWD=''
  if [ -f .env ]; then
    chmod 600 .env || exit 1
    PASSWD=$(sed -n 's/^ELASTIC_PASSWORD=//p' .env) || return 1
  fi
  if [ -f notes ]; then
    chmod 600 notes || exit 1
    local legacy_password
    legacy_password=$(sed -n 's/^PASSWORD elastic = //p' notes) || return 1
    # Older 6.x/7.x deployments kept only the bootstrap password in .env.
    if [ $(checkversion "$VERSION") -lt $(checkversion "8.0.0") ] && [ -n "$legacy_password" ]; then
      PASSWD=$legacy_password
    elif [ -z "$PASSWD" ]; then
      PASSWD=$(sed -n 's/^ELASTIC_PASSWORD=//p' notes) || return 1
    fi
  fi
  if [ -z "${PASSWD}" ]; then
    echo "${red}[DEBUG]${reset} unable to find elastic users password"
    exit 1
  fi
} # end of grabpasswd function

mark_initialized() {
  python3 "$SCRIPT_ROOT/ui/deployments.py" mark-initialized "$WORKDIR" "$DEPLOYMENT_PROJECT" "$PORT_OFFSET"
}

# Leave an actionable marker on failure or interruption. A dashboard job may
# already own the marker across several commands, so clear only one we create.
mark_incomplete() {
  local marker="$WORKDIR/.dashboard-incomplete"
  if [[ -L "$marker" || ( -e "$marker" && ! -f "$marker" ) ]]; then
    echo 'Invalid incomplete deployment marker.' >&2
    return 1
  fi
  if [[ -e "$marker" ]]; then return 0; fi
  (umask 077; set -C; printf 'Elastic %s setup is unfinished. Inspect the deployment files and activity log before continuing.\n' "$1" > "$marker") || return 1
  created_marker=$marker
}

pullimage() {
  local image_id
  if ! image_id=$(docker image inspect --format '{{.Id}}' "$1" 2>/dev/null); then
    echo "${green}[DEBUG]${reset} Pulling $1 image... might take a while"
    docker pull "$1" || { echo "${red}[DEBUG]${reset} Unable to pull $1." >&2; return 1; }
    image_id=$(docker image inspect --format '{{.Id}}' "$1") || return 1
  else
    echo "${green}[DEBUG]${reset} $1 docker image already exists."
  fi
  # Record the exact local image even if setup fails before creating a container.
  python3 "$SCRIPT_ROOT/ui/deployments.py" image-ids "$WORKDIR" "$image_id" >/dev/null
}

# cleanup deployment
cleanup() {
  local containers networks volumes images= local_images= image used resource
  local -a container_ids=() network_ids=() volume_ids=() actual_images=()
  if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != --images ]; }; then
    echo "Usage: cleanup [--images]" >&2
    return 1
  fi
  validate_workdir || return 1
  if [ -e "$WORKDIR" ] && [ ! -d "$WORKDIR" ]; then
    echo 'Refusing cleanup: this path is not a deployment directory.' >&2
    return 1
  fi
  local target ownership
  target=$(python3 "$SCRIPT_ROOT/ui/deployments.py" cleanup-target "$WORKDIR" "$cleanup_version") || return 1
  read -r ownership DEPLOYMENT_PROJECT PORT_OFFSET <<< "$target"
  case "$ownership" in
    released)
      echo 'Released the unused deployment reservation. Docker resources and files were kept.'
      return 0 ;;
    partial|absent)
      if [[ "$ownership" == partial ]]; then rm -rf -- "$WORKDIR" || return 1; fi
      python3 "$SCRIPT_ROOT/ui/deployments.py" remove "$WORKDIR" || return 1
      echo "Removed partial deployment: $WORKDIR"
      return 0 ;;
    verified|legacy)
      [[ "$DEPLOYMENT_PROJECT" =~ ^[a-z0-9][a-z0-9_-]{0,62}$ ]] || return 1 ;;
    *) echo "Could not verify the deployment." >&2; return 1 ;;
  esac
  echo "${green}********** Cleaning up **********${reset}"
  containers=$(docker ps -aq --filter "label=com.docker.compose.project=$DEPLOYMENT_PROJECT") || return 1
  if [[ -n "$containers" ]]; then
    local owners owner count=0
    while IFS= read -r resource; do
      [[ "$resource" =~ ^[a-f0-9]{12,64}$ ]] || { echo "Invalid container identifier." >&2; return 1; }
      container_ids+=("$resource")
    done <<< "$containers"
    owners=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "${container_ids[@]}") || return 1
    while IFS= read -r owner; do
      if [[ "$owner" != "$WORKDIR" ]]; then
        echo "Refusing cleanup. Could not verify ownership of containers in $DEPLOYMENT_PROJECT." >&2
        return 1
      fi
      count=$((count + 1))
    done <<< "$owners"
    [[ "$count" == "${#container_ids[@]}" ]] || { echo 'Incomplete container ownership information.' >&2; return 1; }
  fi
  networks=$(docker network ls -q --filter "label=com.docker.compose.project=$DEPLOYMENT_PROJECT") || return 1
  volumes=$(docker volume ls -q --filter "label=com.docker.compose.project=$DEPLOYMENT_PROJECT") || return 1
  if [[ -n "$networks" ]]; then
    while IFS= read -r resource; do
      [[ "$resource" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || { echo "Invalid network identifier." >&2; return 1; }
      network_ids+=("$resource")
    done <<< "$networks"
  fi
  if [[ -n "$volumes" ]]; then
    while IFS= read -r resource; do
      [[ "$resource" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || { echo "Invalid volume identifier." >&2; return 1; }
      volume_ids+=("$resource")
    done <<< "$volumes"
  fi
  if [[ "$ownership" == legacy ]]; then
    if [[ -n "$containers" ]]; then
      # Keep the verified ownership if removal fails after deleting the containers.
      mark_initialized || return 1
    elif [[ -n "$networks" || -n "$volumes" || -d "$WORKDIR" ]]; then
      echo 'Refusing cleanup. The legacy reservation cannot establish ownership of the remaining files or Docker resources.' >&2
      return 1
    fi
  fi
  if [[ "${1:-}" == --images ]]; then
    # Tags and Compose references can move. Only container IDs and the
    # immutable receipt establish which images this deployment used.
    if [[ -n "$containers" ]]; then
      local inspected
      inspected=$(docker inspect --format '{{.Image}}' "${container_ids[@]}") || return 1
      while IFS= read -r image; do actual_images+=("$image"); done <<< "$inspected"
      [[ "${#actual_images[@]}" == "${#container_ids[@]}" ]] || { echo 'Incomplete image inspection.' >&2; return 1; }
    fi
    images=$(python3 "$SCRIPT_ROOT/ui/deployments.py" image-ids "$WORKDIR" "${actual_images[@]}") || return 1
    if [[ -n "$images" ]]; then local_images=$(docker image ls -a -q --no-trunc) || return 1; fi
  fi
  if [[ -n "$containers" ]]; then
    docker stop --time 30 "${container_ids[@]}" || return 1
    docker rm "${container_ids[@]}" || return 1
  fi
  if [[ -n "$networks" ]]; then docker network rm "${network_ids[@]}" || return 1; fi
  if [[ -n "$volumes" ]]; then docker volume rm "${volume_ids[@]}" || return 1; fi
  echo "${green}[DEBUG]${reset} Removed volumes and networks"

  for image in $images; do
    grep -Fxq -- "$image" <<< "$local_images" || continue
    echo "${green}[DEBUG]${reset} Checking deployment image for removal: $image"
    used=$(docker ps -aq --filter "ancestor=$image") || return 1
    if [ -n "$used" ]; then
      echo "${green}[DEBUG]${reset} Kept shared image $image: another container still uses it"
      continue
    fi
    docker image rm "$image" || return 1
  done

  # Keep the receipt and reservation until all requested removals succeed.
  rm -rf -- "$WORKDIR" || return 1
  python3 "$SCRIPT_ROOT/ui/deployments.py" remove "$WORKDIR" || return 1
  echo "${green}[DEBUG]${reset} Removed deployment directory: $WORKDIR"
  echo "${green}[DEBUG]${reset} All cleanedup"

} # end of cleanup function

###############################################################################################################
# build stack

apply_topology() {
  local input status=0
  input=$(mktemp "$WORKDIR/.stack-config-XXXXXX") || return 1
  if compose -f stack-compose.yml config --format json > "$input"; then
    python3 "$SCRIPT_ROOT/ui/topologies.py" "$1" "$input" "$WORKDIR/stack-compose.yml" || status=$?
  else
    echo 'This setup requires docker compose with config --format json support.' >&2
    status=1
  fi
  rm -f -- "$input" || return 1
  return "$status"
}

stack() {
  local selected=${2:-cluster} setup publish_prefix=
  setup=$(base_setup "$selected") || return 1
  # Guided exercises use local browser and API endpoints only.
  if [ "$selected" != "$setup" ]; then publish_prefix=127.0.0.1:; fi
  if [ "$selected" != cluster ]; then
    if [ $(checkversion "$VERSION") -lt $(checkversion "8.0.0") ]; then
      echo 'This deployment setup requires Elasticsearch 8.0.0 or newer.' >&2
      return 1
    fi
    if ! command -v python3 >/dev/null || ! docker compose version >/dev/null 2>&1; then
      echo 'This deployment setup requires Python 3 and docker compose with JSON config support.' >&2
      return 1
    fi
    COMPOSE=(docker compose)
  fi
  echo "${green}********** Deploying elasticsearch & kibana "${VERSION}" **********${reset}"

  # run checks to ensure you have all the prereqs
  checkdocker || exit 1
  checkmaxmapcount || exit 1

  # check to see if the directory exists should not since this is the start
  if [ -d "$WORKDIR" ]; then
    echo "${red}[DEBUG]${reset} Looks like ${WORKDIR} already exists.  Please run cleanup to delete the old deployment"
    help
    exit 1
  fi # end of if to check if WORKDIR exist

  prepare_deployment || return 1
  checkcontainer || return 1

  # create directorys and files
  mkdir -p -- "${WORKDIR%/*}" && mkdir -m 700 -- "$WORKDIR" || exit 1
  cd -- "$WORKDIR" || exit 1
  printf 'elastic\n' > PRODUCT || exit 1
  mark_incomplete stack || return 1
  mark_initialized || return 1
  mkdir temp || exit 1
  touch .env && chmod 600 .env || exit 1
  printf 'COMPOSE_PROJECT_NAME=%s\nPORT_OFFSET=%s\n' "$DEPLOYMENT_PROJECT" "$PORT_OFFSET" > .env || return 1
  echo "${VERSION}" > VERSION || exit 1
  printf '%s\n' "$selected" > SETUP || exit 1
  load_topology || exit 1
  printf '%s\n' "$ES_NODES" > ES_NODES || exit 1

  # pull stack images
  pullimage "docker.elastic.co/elasticsearch/elasticsearch:${VERSION}" || exit 1
  pullimage "docker.elastic.co/kibana/kibana:${VERSION}" || exit 1

  # generate temp elastic password
  PASSWD=$(set -o pipefail; openssl rand -base64 29 | tr -d "=+/" | cut -c1-25) || exit 1
  [ "${#PASSWD}" -eq 25 ] || exit 1

  # Start build
  # if version is 8.0.0 or higher
  if [ $(checkversion $VERSION) -ge $(checkversion "8.0.0") ]; then

    # create elasticsearch.yml
    cat > elasticsearch.yml<<EOF || return 1
network.host: 0.0.0.0
xpack.security.authc.api_key.enabled: true
path.repo: "/temp"
EOF
    chown 1000 elasticsearch.yml >/dev/null 2>&1
    echo "${green}[DEBUG]${reset} elasticsearch.yml created"

    # create kibana.yml
    cat > kibana.yml<<EOF || return 1
server.host: "0.0.0.0"
server.shutdownTimeout: "5s"
EOF
    echo "${green}[DEBUG]${reset} kibana.yml created"

    # create .env file
    cat >> .env<<EOF || return 1
ELASTIC_PASSWORD=${PASSWD}
KIBANA_PASSWORD=${PASSWD}
STACK_VERSION=${VERSION}
CLUSTER_NAME=lab
LICENSE=trial
ES_PORT=${ES_PORT}
KIBANA_PORT=${KIBANA_PORT}
MEM_LIMIT=1073741824
EOF
    echo "${green}[DEBUG]${reset} .env created"

    # start creating stack-compose.yml
    cat > stack-compose.yml<<EOF || return 1
version: "2.2"

services:
  setup:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    volumes:
      - certs:/usr/share/elasticsearch/config/certs
      - ./temp:/temp
    user: "0"
    command: >
      bash -e -o pipefail -c '
        if [ x\${ELASTIC_PASSWORD} == x ]; then
          echo "Set the ELASTIC_PASSWORD environment variable in the .env file";
          exit 1;
        elif [ x\${KIBANA_PASSWORD} == x ]; then
          echo "Set the KIBANA_PASSWORD environment variable in the .env file";
          exit 1;
        fi;
        if [ ! -f certs/ca.zip ]; then
          echo "Creating CA";
          bin/elasticsearch-certutil ca --silent --pem -out config/certs/ca.zip;
          unzip config/certs/ca.zip -d config/certs;
        fi;
        if [ ! -f certs/certs.zip ]; then
          echo "Creating certs";
          echo -ne \
          "instances:\n"\
          "  - name: es01\n"\
          "    dns:\n"\
          "      - es01\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: es02\n"\
          "    dns:\n"\
          "      - es02\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: es03\n"\
          "    dns:\n"\
          "      - es03\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: kibana\n"\
          "    dns:\n"\
          "      - kibana\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: apm\n"\
          "    dns:\n"\
          "      - apm\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: entsearch\n"\
          "    dns:\n"\
          "      - entsearch\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: fleet\n"\
          "    dns:\n"\
          "      - fleet\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          "  - name: minio01\n"\
          "    dns:\n"\
          "      - minio01\n"\
          "      - localhost\n"\
          "    ip:\n"\
          "      - 127.0.0.1\n"\
          > config/certs/instances.yml;
          bin/elasticsearch-certutil cert --silent --pem -out config/certs/certs.zip --in config/certs/instances.yml --ca-cert config/certs/ca/ca.crt --ca-key config/certs/ca/ca.key;
          unzip config/certs/certs.zip -d config/certs;
        fi;
        echo "Setting file permissions"
        chown -R root:root config/certs;
        find config/certs -type d -exec chmod 750 \{\} \;;
        find config/certs -type f -exec chmod 640 \{\} \;;
        cp config/certs/ca/ca.crt /temp/ca.crt;
        chmod 644 /temp/ca.crt;
        echo "Waiting for Elasticsearch availability";
        (( deadline = SECONDS + 120 ));
        until curl -s --connect-timeout 5 --max-time 10 --cacert config/certs/ca/ca.crt https://es01:9200 | grep -q "missing authentication credentials"; do
          if (( SECONDS >= deadline )); then echo "Timed out waiting for Elasticsearch availability" >&2; exit 1; fi;
          sleep 2;
        done;
        echo "Setting kibana_system password";
        (( deadline = SECONDS + 120 ));
        until curl -f -s --connect-timeout 5 --max-time 10 -X POST --cacert config/certs/ca/ca.crt -u elastic:\${ELASTIC_PASSWORD} -H "Content-Type: application/json" https://es01:9200/_security/user/kibana_system/_password -d "{\"password\":\"\${KIBANA_PASSWORD}\"}" | grep -q "^{}"; do
          if (( SECONDS >= deadline )); then echo "Timed out setting kibana_system password" >&2; exit 1; fi;
          sleep 2;
        done;
        echo "All done!";
      '
    healthcheck:
      test: ["CMD-SHELL", "[ -f config/certs/es01/es01.crt ]"]
      interval: 1s
      timeout: 5s
      retries: 120

  es01:
    depends_on:
      setup:
        condition: service_healthy
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    labels:
      co.elastic.logs/module: elasticsearch
    volumes:
      - certs:/usr/share/elasticsearch/config/certs
      - data01:/usr/share/elasticsearch/data
      - ./temp:/temp
      - ./elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml
    ports:
      - ${publish_prefix}\${ES_PORT}:9200
    environment:
      - node.name=es01
      - node.roles=master,data_content,data_hot,ingest,remote_cluster_client,ml,transform
      - node.attr.data=hot
      - node.attr.data2=hot
      - node.attr.zone=zone1
      - node.attr.zone2=zone1
      - cluster.name=\${CLUSTER_NAME}
      - cluster.initial_master_nodes=es01,es02,es03
      - discovery.seed_hosts=es02,es03
      - ELASTIC_PASSWORD=\${ELASTIC_PASSWORD}
      - bootstrap.memory_lock=true
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=certs/es01/es01.key
      - xpack.security.http.ssl.certificate=certs/es01/es01.crt
      - xpack.security.http.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.http.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.key=certs/es01/es01.key
      - xpack.security.transport.ssl.certificate=certs/es01/es01.crt
      - xpack.security.transport.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.license.self_generated.type=\${LICENSE}
    mem_limit: \${MEM_LIMIT}
    ulimits:
      memlock:
        soft: -1
        hard: -1
    healthcheck:
      test:
        [
          "CMD-SHELL",
          "curl -s --cacert config/certs/ca/ca.crt https://localhost:9200 | grep -q 'missing authentication credentials'",
        ]
      interval: 10s
      timeout: 10s
      retries: 120

  es02:
    depends_on:
      - es01
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    labels:
      co.elastic.logs/module: elasticsearch
    volumes:
      - certs:/usr/share/elasticsearch/config/certs
      - data02:/usr/share/elasticsearch/data
      - ./temp:/temp
      - ./elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml
    environment:
      - node.name=es02
      - node.roles=master,data_content,data_hot,ingest,remote_cluster_client,ml,transform
      - node.attr.data=hot
      - node.attr.data2=warm
      - node.attr.zone=zone1
      - node.attr.zone2=zone2
      - cluster.name=\${CLUSTER_NAME}
      - cluster.initial_master_nodes=es01,es02,es03
      - discovery.seed_hosts=es01,es03
      - bootstrap.memory_lock=true
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=certs/es02/es02.key
      - xpack.security.http.ssl.certificate=certs/es02/es02.crt
      - xpack.security.http.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.http.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.key=certs/es02/es02.key
      - xpack.security.transport.ssl.certificate=certs/es02/es02.crt
      - xpack.security.transport.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.license.self_generated.type=\${LICENSE}
    mem_limit: \${MEM_LIMIT}
    ulimits:
      memlock:
        soft: -1
        hard: -1
    healthcheck:
      test:
        [
          "CMD-SHELL",
          "curl -s --cacert config/certs/ca/ca.crt https://localhost:9200 | grep -q 'missing authentication credentials'",
        ]
      interval: 10s
      timeout: 10s
      retries: 120

  es03:
    depends_on:
      - es02
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    labels:
      co.elastic.logs/module: elasticsearch
    volumes:
      - certs:/usr/share/elasticsearch/config/certs
      - data03:/usr/share/elasticsearch/data
      - ./temp:/temp
      - ./elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml
    environment:
      - node.name=es03
      - node.roles=master,data_frozen,ingest,remote_cluster_client,ml,transform
      - xpack.searchable.snapshot.shared_cache.size=20%
      - node.attr.data=warm
      - node.attr.data2=cold
      - node.attr.zone=zone2
      - node.attr.zone2=zone3
      - cluster.name=\${CLUSTER_NAME}
      - cluster.initial_master_nodes=es01,es02,es03
      - discovery.seed_hosts=es01,es02
      - bootstrap.memory_lock=true
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=certs/es03/es03.key
      - xpack.security.http.ssl.certificate=certs/es03/es03.crt
      - xpack.security.http.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.http.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.key=certs/es03/es03.key
      - xpack.security.transport.ssl.certificate=certs/es03/es03.crt
      - xpack.security.transport.ssl.certificate_authorities=certs/ca/ca.crt
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.license.self_generated.type=\${LICENSE}
    mem_limit: \${MEM_LIMIT}
    ulimits:
      memlock:
        soft: -1
        hard: -1
    healthcheck:
      test:
        [
          "CMD-SHELL",
          "curl -s --cacert config/certs/ca/ca.crt https://localhost:9200 | grep -q 'missing authentication credentials'",
        ]
      interval: 10s
      timeout: 10s
      retries: 120

  kibana:
    depends_on:
      es01:
        condition: service_healthy
      es02:
        condition: service_healthy
      es03:
        condition: service_healthy
    image: docker.elastic.co/kibana/kibana:${VERSION}
    labels:
      co.elastic.logs/module: kibana
    volumes:
      - certs:/usr/share/kibana/config/certs
      - kibanadata:/usr/share/kibana/data
      - ./temp:/temp
      - ./kibana.yml:/usr/share/kibana/config/kibana.yml
    ports:
      - ${publish_prefix}\${KIBANA_PORT}:5601
    environment:
      - SERVERNAME=kibana
      - ELASTICSEARCH_HOSTS=https://es01:9200
      - ELASTICSEARCH_USERNAME=kibana_system
      - ELASTICSEARCH_PASSWORD=\${KIBANA_PASSWORD}
      - ELASTICSEARCH_SSL_CERTIFICATEAUTHORITIES=config/certs/ca/ca.crt
      - SERVER_SSL_ENABLED=true
      - SERVER_SSL_CERTIFICATE=config/certs/kibana/kibana.crt
      - SERVER_SSL_KEY=config/certs/kibana/kibana.key
    mem_limit: \${MEM_LIMIT}
    healthcheck:
      test:
        [
          "CMD-SHELL",
          "curl --http1.1 -s --cacert config/certs/ca/ca.crt -I https://localhost:5601 | grep -q 'HTTP/1.1 302 Found'",
        ]
      interval: 10s
      timeout: 10s
      retries: 120

volumes:
  certs:
    driver: local
  data01:
    driver: local
  data02:
    driver: local
  data03:
    driver: local
  kibanadata:
    driver: local
EOF
    echo "${green}[DEBUG]${reset} stack-compose.yml created"
    if [ "$setup" != cluster ]; then apply_topology "$setup" || return 1; fi

    # start cluster
    echo "${green}[DEBUG]${reset} Starting our deployment"
    compose -f stack-compose.yml up -d || exit 1

    # Certificate readiness starts Elasticsearch before setup finishes setting passwords.
    local setup_container setup_status
    setup_container=$(compose -f stack-compose.yml ps -a -q setup) || return 1
    [ -n "$setup_container" ] || return 1
    setup_status=$(docker wait "$setup_container") || return 1
    if [ "$setup_status" != 0 ]; then
      echo "${red}[DEBUG]${reset} Elasticsearch setup failed; check the setup container logs" >&2
      return 1
    fi

    # copy out ca.crt to ${WORKDIR}
    cp "$WORKDIR/temp/ca.crt" "$WORKDIR/" || exit 1
    chmod 644 "$WORKDIR/ca.crt" || exit 1
    echo "${green}[DEBUG]${reset} Copied ca.crt to ${WORKDIR}"

    # generate kibana encryption key
    ENCRYPTION_KEY=$(set -o pipefail; openssl rand -base64 40 | tr -d "=+/" | cut -c1-32) || exit 1
    [ "${#ENCRYPTION_KEY}" -eq 32 ] || exit 1

    # update kibana.yml with encryption keys
    cat >> kibana.yml<<EOF || return 1
xpack.security.encryptionKey: "${ENCRYPTION_KEY}"
xpack.reporting.encryptionKey: "${ENCRYPTION_KEY}"
xpack.encryptedSavedObjects.encryptionKey: "${ENCRYPTION_KEY}"
xpack.reporting.kibanaServer.hostname: "localhost"
EOF
    echo "${green}[DEBUG]${reset} Generated encryption keys for kibana"

    # restarting kibana
    compose -f stack-compose.yml restart kibana >/dev/null 2>&1 || exit 1
    echo "${green}[DEBUG]${reset} Restarted kibana to pick encryption keys"

    # end of build for 8.0.0+

  elif [ $(checkversion $VERSION) -lt $(checkversion "8.0.0") ]; then

    # start build for 8.0.0-

    # create elasticsearch.yml
    cat > elasticsearch.yml<<EOF || return 1
network.host: 0.0.0.0
path.repo: "/temp"
EOF
    if [ $(checkversion "$VERSION") -ge $(checkversion "6.7.0") ]; then
      echo 'xpack.security.authc.api_key.enabled: true' >> elasticsearch.yml || return 1
    fi
    chown 1000 elasticsearch.yml >/dev/null 2>&1
    echo "${green}[DEBUG]${reset} Created elasticsearch.yml"

    # create temp kibana.yml
    cat > kibana.yml<<EOF || return 1
elasticsearch.username: "elastic"
elasticsearch.password: "${PASSWD}"
EOF
    echo "${green}[DEBUG]${reset} Created kibana.yml"

    # create env file
    cat >> .env<<EOF || return 1
CERTS_DIR=/usr/share/elasticsearch/config/certificates
KIBANA_CERTS_DIR=/usr/share/kibana/config/certificates
COMPOSE_HTTP_TIMEOUT=600
EOF
    echo "${green}[DEBUG]${reset} Created .env file"

    # create instances file
    cat > instances.yml<<EOF || return 1
instances:
  - name: es01
    dns:
      - es01
      - localhost
    ip:
      - 127.0.0.1

  - name: es02
    dns:
      - es02
      - localhost
    ip:
      - 127.0.0.1

  - name: es03
    dns:
      - es03
      - localhost
    ip:
      - 127.0.0.1

  - name: kibana
    dns:
      - kibana
      - localhost
    ip:
      - 127.0.0.1

  - name: apm
    dns:
      - apm
      - localhost
    ip:
      - 127.0.0.1

  - name: entsearch
    dns:
      - entsearch
      - localhost
    ip:
      - 127.0.0.1

  - name: minio
    dns:
      - minio01
      - localhost
    ip:
      - 127.0.0.1

  - name: fleet
    dns:
      - fleet
      - localhost
    ip:
      - 127.0.0.1
EOF
    echo "${green}[DEBUG]${reset} Created instances.yml"

    # start creating create-certs.yml
    createcertscurrent="version: '2.2'

services:
  create_certs:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: >
      bash -e -c '
        command -v unzip >/dev/null || yum install -y -q -e 0 unzip >/dev/null 2>&1;
        if [[ ! -f /certs/bundle.zip ]]; then
          bin/elasticsearch-certutil cert --silent --pem --in config/certificates/instances.yml -out /certs/bundle.zip;
          unzip /certs/bundle.zip -d /certs;
        fi;
        chown -R 1000:0 /certs
      '
    user: \"0\"
    working_dir: /usr/share/elasticsearch
    volumes: ['certs:/certs', '.:/usr/share/elasticsearch/config/certificates']

volumes: {"certs"}
  "

    createcerts71="version: '2.2'

services:
  create_certs:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: >
      bash -e -c '
        if [[ ! -d config/certificates/certs ]]; then
          mkdir config/certificates/certs;
        fi;
        if [[ ! -f /local/certs/bundle.zip ]]; then
          bin/elasticsearch-certgen --silent --in config/certificates/instances.yml --out config/certificates/certs/bundle.zip;
          unzip config/certificates/certs/bundle.zip -d config/certificates/certs;
        fi;
        chgrp -R 0 config/certificates/certs
      '
    user: \${UID:-1000}
    working_dir: /usr/share/elasticsearch
    volumes: ['.:/usr/share/elasticsearch/config/certificates']

  "
    createcerts6="version: '2.2'

services:
  create_certs:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: >
      bash -e -c '
        if [[ ! -d config/certificates/certs ]]; then
          mkdir config/certificates/certs;
        fi;
        if [[ ! -f /local/certs/bundle.zip ]]; then
          bin/elasticsearch-certgen --silent --in config/certificates/instances.yml --out config/certificates/certs/bundle.zip;
          unzip config/certificates/certs/bundle.zip -d config/certificates/certs;
        fi;
        chgrp -R 0 config/certificates/certs
      '
    user: \${UID:-1000}
    working_dir: /usr/share/elasticsearch
    volumes: ['.:/usr/share/elasticsearch/config/certificates']
  "

    if [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ]; then
      echo "${createcertscurrent}" > create-certs.yml || return 1
    else
      echo "${createcerts6}" > create-certs.yml || return 1
    fi
    echo "${green}[DEBUG]${reset} Created create-certs.yml for ${VERSION}"

    # create certificates
    echo "${green}[DEBUG]${reset} Create certificates"
    compose -f create-certs.yml run --rm create_certs || return 1

    # create stack-compose.yml
    stackcomposecurrentp1="version: '2.2'

services:
  es01:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es01
      - node.roles=master,data_content,data_hot,ingest,remote_cluster_client,ml,transform
      - node.attr.data=hot
      - node.attr.data2=hot
      - node.attr.zone=zone1
      - node.attr.zone2=zone1
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es01/es01.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es01/es01.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data01:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure
    ports:
      - ${ES_PORT}:9200
    healthcheck:
      test: bash -o pipefail -c 'curl --connect-timeout 5 --max-time 9 --cacert \"\$CERTS_DIR/ca/ca.crt\" -sS https://localhost:9200 | grep -q \"missing authentication\"'
      interval: 30s
      timeout: 10s
      retries: 5

  es02:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es02
      - node.roles=master,data_content,data_hot,ingest,remote_cluster_client,ml,transform
      - node.attr.data=hot
      - node.attr.data2=warm
      - node.attr.zone=zone1
      - node.attr.zone2=zone2
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es02/es02.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es02/es02.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data02:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  es03:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es03
      - node.roles=master,data_frozen,ingest,remote_cluster_client,ml,transform
      - xpack.searchable.snapshot.shared_cache.size=1GB
      - node.attr.data=warm
      - node.attr.data2=cold
      - node.attr.zone=zone2
      - node.attr.zone2=zone3
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es03/es03.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es03/es03.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data03:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  kibana:
    image: docker.elastic.co/kibana/kibana:${VERSION}
    environment:
      - SERVER_NAME=kibana
      - SERVER_HOST=\"0\"
      - ELASTICSEARCH_HOSTS=[\"https://es01:9200\",\"https://es02:9200\",\"https://es03:9200\"]
      - ELASTICSEARCH_SSL_CERTIFICATEAUTHORITIES=\$KIBANA_CERTS_DIR/ca/ca.crt
      - ELASTICSEARCH_SSL_VERIFICATIONMODE=certificate
      - SERVER_SSL_CERTIFICATE=\$KIBANA_CERTS_DIR/kibana/kibana.crt
      - SERVER_SSL_KEY=\$KIBANA_CERTS_DIR/kibana/kibana.key
      - SERVER_SSL_ENABLED=true
    labels:
      co.elastic.logs/module: kibana
    volumes: ['./kibana.yml:/usr/share/kibana/config/kibana.yml', 'certs:\$KIBANA_CERTS_DIR', './temp:/temp']
    ports:
      - ${KIBANA_PORT}:5601
    restart: on-failure

  wait_until_ready:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: /usr/bin/true
    depends_on: {\"es01\": {\"condition\": \"service_healthy\"}}

volumes: {\"data01\", \"data02\", \"data03\", \"certs\"}
  "

    stackcomposecurrent="version: '2.2'

services:
  es01:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es01
      - node.attr.data=hot
      - node.attr.data2=hot
      - node.attr.zone=zone1
      - node.attr.zone2=zone1
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es01/es01.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es01/es01.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data01:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure
    ports:
      - ${ES_PORT}:9200
    healthcheck:
      test: bash -o pipefail -c 'curl --connect-timeout 5 --max-time 9 --cacert \"\$CERTS_DIR/ca/ca.crt\" -sS https://localhost:9200 | grep -q \"missing authentication\"'
      interval: 30s
      timeout: 10s
      retries: 5

  es02:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es02
      - node.attr.data=hot
      - node.attr.data2=warm
      - node.attr.zone=zone1
      - node.attr.zone2=zone2
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es02/es02.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es02/es02.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data02:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  es03:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es03
      - node.attr.data=warm
      - node.attr.data2=cold
      - node.attr.zone=zone2
      - node.attr.zone2=zone3
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es03/es03.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es03/es03.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data03:/usr/share/elasticsearch/data', 'certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  kibana:
    image: docker.elastic.co/kibana/kibana:${VERSION}
    environment:
      - SERVER_NAME=kibana
      - SERVER_HOST=\"0\"
      - ELASTICSEARCH_HOSTS=[\"https://es01:9200\",\"https://es02:9200\",\"https://es03:9200\"]
      - ELASTICSEARCH_SSL_CERTIFICATEAUTHORITIES=\$KIBANA_CERTS_DIR/ca/ca.crt
      - ELASTICSEARCH_SSL_VERIFICATIONMODE=certificate
      - SERVER_SSL_CERTIFICATE=\$KIBANA_CERTS_DIR/kibana/kibana.crt
      - SERVER_SSL_KEY=\$KIBANA_CERTS_DIR/kibana/kibana.key
      - SERVER_SSL_ENABLED=true
    labels:
      co.elastic.logs/module: kibana
    volumes: ['./kibana.yml:/usr/share/kibana/config/kibana.yml', 'certs:\$KIBANA_CERTS_DIR', './temp:/temp']
    ports:
      - ${KIBANA_PORT}:5601
    restart: on-failure

  wait_until_ready:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: /usr/bin/true
    depends_on: {\"es01\": {\"condition\": \"service_healthy\"}}

volumes: {\"data01\", \"data02\", \"data03\", \"certs\"}
  "

    stackcompose71="version: '2.2'

services:
  es01:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es01
      - node.attr.data=hot
      - node.attr.data2=hot
      - node.attr.zone=zone1
      - node.attr.zone2=zone1
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es01/es01.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es01/es01.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data01:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure
    ports:
      - ${ES_PORT}:9200
    healthcheck:
      test: bash -o pipefail -c 'curl --connect-timeout 5 --max-time 9 --cacert \"\$CERTS_DIR/ca/ca.crt\" -sS https://localhost:9200 | grep -q \"missing authentication\"'
      interval: 30s
      timeout: 10s
      retries: 5

  es02:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es02
      - node.attr.data=hot
      - node.attr.data2=warm
      - node.attr.zone=zone1
      - node.attr.zone2=zone2
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es02/es02.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es02/es02.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data02:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  es03:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es03
      - node.attr.data=warm
      - node.attr.data2=cold
      - node.attr.zone=zone2
      - node.attr.zone=zone3
      - discovery.seed_hosts=es01,es02,es03
      - cluster.initial_master_nodes=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.http.ssl.key=\$CERTS_DIR/es03/es03.key
      - xpack.security.http.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.http.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.security.transport.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.security.transport.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.security.transport.ssl.key=\$CERTS_DIR/es03/es03.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data03:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  kibana:
    image: docker.elastic.co/kibana/kibana:${VERSION}
    environment:
      - SERVER_NAME=kibana
      - SERVER_HOST=\"0\"
      - ELASTICSEARCH_HOSTS=[\"https://es01:9200\",\"https://es02:9200\",\"https://es03:9200\"]
      - ELASTICSEARCH_SSL_CERTIFICATEAUTHORITIES=\$KIBANA_CERTS_DIR/ca/ca.crt
      - ELASTICSEARCH_SSL_VERIFICATIONMODE=certificate
      - SERVER_SSL_CERTIFICATE=\$KIBANA_CERTS_DIR/kibana/kibana.crt
      - SERVER_SSL_KEY=\$KIBANA_CERTS_DIR/kibana/kibana.key
      - SERVER_SSL_ENABLED=true
    labels:
      co.elastic.logs/module: kibana
    volumes: ['./kibana.yml:/usr/share/kibana/config/kibana.yml', './certs:\$KIBANA_CERTS_DIR', './temp:/temp']
    ports:
      - ${KIBANA_PORT}:5601
    restart: on-failure

  wait_until_ready:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: /usr/bin/true
    depends_on: {\"es01\": {\"condition\": \"service_healthy\"}}

volumes: {\"data01\", \"data02\", \"data03\", \"certs\"}
  "

    stackcompose6="version: '2.2'

services:
  es01:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es01
      - node.attr.data=hot
      - node.attr.data2=hot
      - node.attr.zone=zone1
      - node.attr.zone2=zone1
      - cluster.name=docker-cluster
      - discovery.zen.minimum_master_nodes=2
      - discovery.zen.ping.unicast.hosts=es01,es02,es03
      - ELASTIC_PASSWORD=${PASSWD}
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.ssl.certificate=\$CERTS_DIR/es01/es01.crt
      - xpack.ssl.key=\$CERTS_DIR/es01/es01.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data01:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    ports:
      - ${ES_PORT}:9200
    restart: on-failure
    healthcheck:
      test: bash -o pipefail -c 'curl --connect-timeout 5 --max-time 9 --cacert \"\$CERTS_DIR/ca/ca.crt\" -sS https://localhost:9200 | grep -q \"missing authentication\"'
      interval: 30s
      timeout: 10s
      retries: 25

  es02:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es02
      - node.attr.data=hot
      - node.attr.data2=warm
      - node.attr.zone=zone1
      - node.attr.zone2=zone2
      - cluster.name=docker-cluster
      - discovery.zen.minimum_master_nodes=2
      - ELASTIC_PASSWORD=${PASSWD}
      - discovery.zen.ping.unicast.hosts=es01,es02,es03
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.ssl.certificate=\$CERTS_DIR/es02/es02.crt
      - xpack.ssl.key=\$CERTS_DIR/es02/es02.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data02:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  es03:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    environment:
      - node.name=es03
      - node.attr.data=warm
      - node.attr.data2=cold
      - node.attr.zone=zone2
      - node.attr.zone2=zone3
      - cluster.name=docker-cluster
      - discovery.zen.minimum_master_nodes=2
      - ELASTIC_PASSWORD=${PASSWD}
      - discovery.zen.ping.unicast.hosts=es01,es02,es03
      - \"ES_JAVA_OPTS=-Xms${HEAP} -Xmx${HEAP}\"
      - xpack.license.self_generated.type=trial
      - xpack.security.enabled=true
      - xpack.security.http.ssl.enabled=true
      - xpack.security.transport.ssl.enabled=true
      - xpack.security.transport.ssl.verification_mode=certificate
      - xpack.ssl.certificate_authorities=\$CERTS_DIR/ca/ca.crt
      - xpack.ssl.certificate=\$CERTS_DIR/es03/es03.crt
      - xpack.ssl.key=\$CERTS_DIR/es03/es03.key
    labels:
      co.elastic.logs/module: elasticsearch
    volumes: ['data03:/usr/share/elasticsearch/data', './certs:\$CERTS_DIR', './elasticsearch.yml:/usr/share/elasticsearch/config/elasticsearch.yml', './temp:/temp']
    restart: on-failure

  wait_until_ready:
    image: docker.elastic.co/elasticsearch/elasticsearch:${VERSION}
    command: /usr/bin/true
    depends_on: {\"es01\": {\"condition\": \"service_healthy\"}}

  kibana:
    image: docker.elastic.co/kibana/kibana:${VERSION}
    environment:
      - SERVER_NAME=kibana
      - SERVER_HOST=\"0\"
      - ELASTICSEARCH_HOSTS=[\"https://es01:9200\",\"https://es02:9200\",\"https://es03:9200\"]
      - ELASTICSEARCH_SSL_CERTIFICATEAUTHORITIES=\$KIBANA_CERTS_DIR/ca/ca.crt
      - ELASTICSEARCH_SSL_VERIFICATIONMODE=certificate
      - SERVER_SSL_CERTIFICATE=\$KIBANA_CERTS_DIR/kibana/kibana.crt
      - SERVER_SSL_KEY=\$KIBANA_CERTS_DIR/kibana/kibana.key
      - SERVER_SSL_ENABLED=true
    labels:
      co.elastic.logs/module: kibana
    volumes: ['./kibana.yml:/usr/share/kibana/config/kibana.yml', './certs:\$KIBANA_CERTS_DIR', './temp:/temp']
    ports:
      - ${KIBANA_PORT}:5601
    restart: on-failure

volumes: {\"data01\", \"data02\", \"data03\" , \"certs\"}
  "
    if [ $(checkversion $VERSION) -ge $(checkversion "7.12.0") ]; then
      echo "${stackcomposecurrentp1}" > stack-compose.yml || return 1
    elif [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ]; then
      echo "${stackcomposecurrent}" > stack-compose.yml || return 1
    elif [ $(checkversion $VERSION) -lt $(checkversion "7.2.0") ] && [ $(checkversion $VERSION) -ge $(checkversion "7.0.0") ]; then
      echo "${stackcompose71}" > stack-compose.yml || return 1
    elif [ $(checkversion $VERSION) -lt $(checkversion "7.0.0") ]; then
      echo "${stackcompose6}" > stack-compose.yml || return 1
      if [ $(checkversion $VERSION) -le $(checkversion "6.5.0") ]; then
        if [ "`uname -s`" != "Darwin" ]; then
          sed -i 's/ELASTICSEARCH_HOSTS.*/ELASTICSEARCH_URL=https:\/\/es01:9200/g' stack-compose.yml || return 1
        else
          sed -i '' -E 's/ELASTICSEARCH_HOST.*/ELASTICSEARCH_URL=https:\/\/es01:9200/g' stack-compose.yml || return 1
        fi
      fi
    fi
    echo "${green}[DEBUG]${reset} Created stack-compose.yml for ${VERSION}"


    # start cluster
    echo "${green}[DEBUG]${reset} Starting our deployment"
    compose -f stack-compose.yml up -d || return 1

    # copy the certificate authority into the homedir for the project
    if [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ]; then
      compose -f stack-compose.yml exec -T es01 /bin/bash -c "cp /usr/share/elasticsearch/config/certificates/ca/ca.crt /temp/" || return 1
      mv "${WORKDIR}/temp/ca.crt" "${WORKDIR}/" || return 1
    else
      cp "${WORKDIR}/certs/ca/ca.crt" "${WORKDIR}/" || return 1
    fi

    echo "${green}[DEBUG]${reset} Copied ca.crt into ${WORKDIR}"

    # wait for cluster to be healthy
    checkhealth || return 1

    # setup passwords
    echo "${green}[DEBUG]${reset} Setting passwords and storing them in ${PWD}/.env"
    # Flush each changed password so an interrupted setup keeps its credentials.
    (set -o pipefail
    if [ $(checkversion $VERSION) -ge $(checkversion "7.6.0") ]; then
      compose -f stack-compose.yml exec -T es01 /bin/bash -c "bin/elasticsearch-setup-passwords auto --batch \
--url https://localhost:9200"
    elif [ $(checkversion $VERSION) -lt $(checkversion "7.6.0") ] && [ $(checkversion $VERSION) -ge $(checkversion "7.0.0") ]; then
      compose -f stack-compose.yml exec -T es01 /bin/bash -c "bin/elasticsearch-setup-passwords auto --batch \
-Expack.security.http.ssl.certificate=certificates/es01/es01.crt \
-Expack.security.http.ssl.certificate_authorities=certificates/ca/ca.crt \
-Expack.security.http.ssl.key=certificates/es01/es01.key \
--url https://localhost:9200"
    elif [ $(checkversion $VERSION) -lt $(checkversion "7.0.0") ]; then
      compose -f stack-compose.yml exec -T es01 /bin/bash -c "bin/elasticsearch-setup-passwords auto --batch \
-Expack.security.http.ssl.certificate_authorities=certificates/ca/ca.crt \
--url https://localhost:9200"
    fi | awk '
      $1 == "PASSWORD" && $2 ~ /^[a-z][a-z0-9_]*$/ && $3 == "=" && NF == 4 {
        print toupper($2) "_PASSWORD=" $4 >> ".env"
        if (fflush(".env") != 0) exit 1
        next
      }
      $1 == "PASSWORD" { next }
      { print; fflush() }
    '
    ) || return 1

    # grab the new elastic password
    load_topology || return 1
    grabpasswd || return 1

    # generate kibana encryption key
    ENCRYPTION_KEY=$(set -o pipefail; openssl rand -base64 40 | tr -d "=+/" | cut -c1-32) || return 1

    # create kibana.yml
    if [ $(checkversion $VERSION) -lt $(checkversion "7.7.0") ]; then
      cat > kibana.yml<<EOF || return 1
elasticsearch.username: "elastic"
elasticsearch.password: "${PASSWD}"
xpack.security.encryptionKey: "${ENCRYPTION_KEY}"
xpack.reporting.encryptionKey: "${ENCRYPTION_KEY}"
EOF
    else
      cat > kibana.yml<<EOF || return 1
elasticsearch.username: "elastic"
elasticsearch.password: "${PASSWD}"
xpack.security.encryptionKey: "${ENCRYPTION_KEY}"
xpack.reporting.encryptionKey: "${ENCRYPTION_KEY}"
xpack.encryptedSavedObjects.encryptionKey: "${ENCRYPTION_KEY}"
EOF
    fi

    echo "${green}[DEBUG]${reset} kibana.yml re-generated with new password and encryption keys"

    # restart kibana
    compose -f stack-compose.yml restart kibana >/dev/null 2>&1 || return 1
    echo "${green}[DEBUG]${reset} Restarted kibana to pick up the new elastic password"

  fi

  checkhealth || return 1

  if [ "$setup" = multi-cluster ]; then
    echo "Secondary cluster: https://localhost:${SECONDARY_ES_PORT} (elastic credentials in .env)."
    checkhealth "$SECONDARY_ES_PORT" || return 1
  fi

  # new add local fs repository for /temp
  curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_snapshot/local_temp" -H 'Content-Type: application/json' -d'
{
  "type" : "fs",
  "settings" : {
    "location": "/temp"
  }
}' >/dev/null || return 1

  if [ "$selected" != "$setup" ]; then
    install_samples || return 1
  fi
  echo "Elasticsearch: https://localhost:${ES_PORT}  Kibana: https://localhost:${KIBANA_PORT}"
  echo "${green}[DEBUG]${reset} Complete! - stack deployed. Use Copy elastic password in the dashboard."
  echo ""
} # build stack end

install_samples() {
  # Read the password from stdin, never from a command-line argument.
  python3 "$SCRIPT_ROOT/ui/scenarios.py" install "$WORKDIR" "$VERSION" <<< "$PASSWD"
}

datagen() {
  if [ ! -f "$WORKDIR/stack-compose.yml" ] || [ "$(cat "$WORKDIR/VERSION")" != "$VERSION" ]; then
    echo "Choose an existing deployment and its installed version for sample data." >&2
    return 1
  fi
  if [ -L "$WORKDIR/datagen-compose.yml" ]; then
    echo "Invalid sample data marker." >&2
    return 1
  fi
  if [ -f "$WORKDIR/datagen-compose.yml" ]; then
    echo "Sample data is already configured. Existing data was kept."
    return 0
  fi
  cd -- "$WORKDIR" || return 1
  load_topology || return 1
  grabpasswd || return 1
  checkhealth || return 1
  mark_incomplete datagen || return 1
  install_samples
}

###############################################################################################################

monitor() {
  # check to make sure that ES is 6.6 or greater
  if [ $(checkversion $VERSION) -lt $(checkversion "6.5.0") ]; then
    echo "${red}[DEBUG]${reset} metricbeats collections started with 6.5+.  Please use legacy collections method"
    help
    return 1
  else
    echo "${green}********** Deploying metricbeat collections monitoring **********${reset}"
  fi

  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || return $?
  fi
  cd -- "${WORKDIR}" || return 1

  # check to see if monitor-compose.yml already exists.
  if [ -f "monitor-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} monitor-compose.yml already exists. Exiting."
    return 1
  fi

  # check to see if version match
  OLDVERSION=$(cat VERSION) || return 1
  if [ $(checkversion $VERSION) -gt $(checkversion $OLDVERSION) ]; then
    echo "${red}[DEBUG]${reset} Version needs to be equal or lower than stack version ${OLDVERSION}"
    return 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || return $?

  # check health
  checkhealth || return $?
  mark_incomplete monitor || return 1

  # add MB_CERTS_DIR & FB_CERTS to .env
  cat >> .env<<EOF || exit 1
MB_CERTS_DIR=/usr/share/metricbeat/certificates
FB_CERTS_DIR=/usr/share/filebeat/certificates
EOF

  echo "${green}[DEBUG]${reset} Added MB_CERTS_DIR & FB_CERTS_DIR to .env"

  # pull images
  pullimage "docker.elastic.co/beats/metricbeat:${VERSION}" || return $?
  pullimage "docker.elastic.co/beats/filebeat:${VERSION}" || return $?

  # add xpack.monitoring.kibana.collection.enabled: false to kibana.yml and restart kibana
  echo "xpack.monitoring.kibana.collection.enabled: false" >> kibana.yml || return 1
  if ! compose -f stack-compose.yml restart kibana >/dev/null 2>&1; then
    echo "${red}[DEBUG]${reset} Unable to restart kibana"
    return 1
  else
    echo "${green}[DEBUG]${reset} kibana restarted after adding xpack.monitoring.kibana.collection.enabled: false"
    sleep 2
  fi

  if [ $(checkversion $VERSION) -ge $(checkversion "8.0.0") ]; then

    # set password for remote_monitoring_user
    if ! RMUPASSWD=$(compose -f stack-compose.yml exec -T es01 bin/elasticsearch-reset-password -u remote_monitoring_user -a -s -b) || [ -z "$RMUPASSWD" ]; then
      echo "${red}[DEBUG]${reset} Unable to reset remote_monitoring_user password"
      return 1
    fi
    echo "REMOTE_MONITORING_USER=${RMUPASSWD}" >> "${WORKDIR}/.env" || return 1

    # create metricbeat_monitoring role
    if ! curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/role/metricbeat_monitoring" -H 'Content-Type: application/json' -d'
{
  "cluster": [
    "monitor"
  ],
  "indices": [
    {
      "names": [
        ".monitoring-beats-*"
      ],
      "privileges": [
        "create_index",
        "create_doc"
      ]
    }
  ]
}' >/dev/null; then
      echo "${red}[DEBUG]${reset} Unable to create metricbeat_monitoring role"
      return 1
    fi
    echo "${green}[DEBUG]${reset} Created metricbeat_monitoring role"

    # create metricbeat_monitoring_user
    if ! curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/user/metricbeat_monitoring_user" -H 'Content-Type: application/json' -d'
{
  "password": "test12345",
  "roles": [
    "metricbeat_monitoring",
    "monitoring_user",
    "kibana_admin",
    "remote_monitoring_collector",
    "remote_monitoring_agent"
  ]
}' >/dev/null; then
      echo "${red}[DEBUG]${reset} Unable to create metricbeat_monitoring_user user"
      return 1
    fi
    echo "${green}[DEBUG]${reset} Created metricbeat_monitoring_user user"

    MMUPASSWD="test12345"
    echo "METRICBEAT_MONITORING_USER=${MMUPASSWD}" >> "${WORKDIR}/.env" || return 1

    # create filebeat_writer role
    if ! curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/role/filebeat_writer" -H 'Content-Type: application/json' -d'
{
  "cluster": [
    "monitor",
    "read_pipeline",
    "read_ilm",
    "manage"
  ],
  "indices": [
    {
      "names": [
        "filebeat-*"
      ],
      "privileges": [
        "create_doc",
        "view_index_metadata",
        "create_index"
      ]
    },
    {
      "names": [
        "filebeat-*",
        ".ds-filebeat-*"
      ],
      "privileges": [
        "manage",
        "manage_follow_index",
        "all"
      ]
    }
  ]
}' >/dev/null; then
      echo "${red}[DEBUG]${reset} Unable to create filebeat_writer role"
      return 1
    fi
    echo "${green}[DEBUG]${reset} Created filebeat_writer role"

    # create filebeat_monitoring_user
    if ! curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/user/filebeat_writer_user" -H 'Content-Type: application/json' -d'
{
  "password": "test12345",
  "roles": [
    "filebeat_writer"
  ]
}' >/dev/null; then
      echo "${red}[DEBUG]${reset} Unable to create filebeat_writer_user user"
      return 1
    fi
    echo "${green}[DEBUG]${reset} Created filebeat_writer_user user"

    FWUPASSWD="test12345"
    echo "FILEBEAT_WRITER_USER=${FWUPASSWD}" >> "${WORKDIR}/.env" || return 1

  fi

  # metricbeat!!
  # Create templates
  common8="# common
http.enabled: true
http.port: 5066
http.host: 0.0.0.0

processors:
  - add_cloud_metadata: ~
  - add_docker_metadata: ~

monitoring.enabled: false

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  username: \"metricbeat_monitoring_user\"
  password: "\"${MMUPASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

metricbeat.modules:
# Module: kibana
- module: kibana
  metricsets:
    - stats
  xpack.enabled: true
  period: 10s
  hosts: [\"https://kibana:5601\"]
  username: \"remote_monitoring_user\"
  password: "\"${RMUPASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]
  "

  common7="# common
http.enabled: true
http.port: 5066
http.host: 0.0.0.0

processors:
  - add_cloud_metadata: ~
  - add_docker_metadata: ~

monitoring.enabled: false

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

metricbeat.modules:
# Module: kibana
- module: kibana
  metricsets:
    - stats
  xpack.enabled: true
  period: 10s
  hosts: [\"https://kibana:5601\"]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]
  "

  common6="# common
http.enabled: true
http.port: 5066
http.host: 0.0.0.0

processors:
  - add_cloud_metadata: ~
  - add_docker_metadata: ~

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: none
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

metricbeat.modules:
# Module: kibana
- module: kibana
  metricsets:
    - stats
  xpack.enabled: true
  period: 10s
  hosts: [\"https://kibana:5601\"]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: none
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

  "

  beats="# Module: beats
- module: beat
  metricsets:
    - stats
    - state
  period: 10s
  hosts: [\"http://metricbeat:5066\", \"http://filebeat:5066\"]
  xpack.enabled: true
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

  "

  es8="# Module: elasticsearch
- module: elasticsearch
  xpack.enabled: true
  period: 10s
  hosts: [${ES_MONITOR_HOSTS}]
  username: \"remote_monitoring_user\"
  password: "\"${RMUPASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

  "

  escurrent="# Module: elasticsearch
- module: elasticsearch
  xpack.enabled: true
  period: 10s
  hosts: [${ES_MONITOR_HOSTS}]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]

  "

  es78="# Module: elasticsearch
- module: elasticsearch
  metricsets:
    - ccr
    - cluster_stats
    - index
    - index_recovery
    - index_summary
    - ml_job
    - node_stats
    - shard
    - enrich
  xpack.enabled: true
  period: 10s
  hosts: [${ES_MONITOR_HOSTS}]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]
  "

  es74="# Module: elasticsearch
- module: elasticsearch
  metricsets:
    - ccr
    - cluster_stats
    - index
    - index_recovery
    - index_summary
    - ml_job
    - node_stats
    - shard
  xpack.enabled: true
  period: 10s
  hosts: [${ES_MONITOR_HOSTS}]
  username: \"elastic\"
  password: "\"${PASSWD}\""
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/metricbeat/certificates/ca/ca.crt\"]
  "

  # create metricbeat.yml
  # common section
  if [ "${MAJOR}" -ge 8 ]; then
    echo "${common8}" > metricbeat.yml || return 1
  elif [ ${MAJOR} = "7" ]; then
    echo "${common7}" > metricbeat.yml || return 1
  elif [ ${MAJOR} = "6" ]; then
    echo "${common6}" > metricbeat.yml || return 1
  fi

  # beats section
  if [ $(checkversion $VERSION) -ge $(checkversion "7.3.0") ]; then
    echo "${beats}" >> metricbeat.yml || return 1
  fi

  # es section
  if [ $(checkversion $VERSION) -ge $(checkversion "8.0.0") ]; then
    echo "${es8}" >> metricbeat.yml || return 1
  elif [ $(checkversion $VERSION) -ge $(checkversion "7.9.0") ] && [ $(checkversion $VERSION) -lt $(checkversion "8.0.0") ]; then
    echo "${escurrent}" >> metricbeat.yml || return 1
  elif [ $(checkversion $VERSION) -ge $(checkversion "7.5.0") ] && [ $(checkversion $VERSION) -lt $(checkversion "7.9.0") ]; then
    echo "${es78}" >> metricbeat.yml || return 1
  elif [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ] && [ $(checkversion $VERSION) -lt $(checkversion "7.5.0") ]; then
    echo "${es74}" >> metricbeat.yml || return 1
  else
    echo "${es74}" >> metricbeat.yml || return 1
    if [ "`uname -s`" != "Darwin" ]; then
      sed -i 's/full/none/g' metricbeat.yml || return 1
    else
      sed -i '' -E 's/full/none/g' metricbeat.yml || return 1
    fi
  fi

  chmod go-w metricbeat.yml >/dev/null 2>&1 || return 1
  echo "${green}[DEBUG]${reset} Created metricbeat.yml"


  # filebeatbeat!!

fb8="#
http.enabled: true
http.port: 5066
http.host: 0.0.0.0
monitoring.enabled: false

filebeat.autodiscover:
  providers:
    - type: docker
      hints.enabled: true

processors:
  - add_cloud_metadata: ~
  - add_docker_metadata: ~
  - drop_event:
      when.not.or:
        - equals:
            container.labels.com_docker_compose_project: \"${DEPLOYMENT_PROJECT}\"
        - equals:
            docker.container.labels.com_docker_compose_project: \"${DEPLOYMENT_PROJECT}\"

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  username: \"filebeat_writer_user\"
  password: \"${FWUPASSWD}\"
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/filebeat/certificates/ca/ca.crt\"]
"

fb7="#
http.enabled: true
http.port: 5066
http.host: 0.0.0.0
monitoring.enabled: false

filebeat.autodiscover:
  providers:
    - type: docker
      hints.enabled: true

filebeat.modules:
  - module: elasticsearch
  - module: kibana

processors:
  - add_cloud_metadata: ~
  - add_docker_metadata: ~
  - drop_event:
      when.not.or:
        - equals:
            container.labels.com_docker_compose_project: \"${DEPLOYMENT_PROJECT}\"
        - equals:
            docker.container.labels.com_docker_compose_project: \"${DEPLOYMENT_PROJECT}\"

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  username: \"elastic\"
  password: \"${PASSWD}\"
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: [\"/usr/share/filebeat/certificates/ca/ca.crt\"]
"

  # create filebeat.yml
  if [ $(checkversion $VERSION) -ge $(checkversion "8.0.0") ]; then
    echo "${fb8}" > filebeat.yml || return 1
  elif [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ] && [ $(checkversion $VERSION) -lt $(checkversion "8.0.0") ]; then
    echo "${fb7}" > filebeat.yml || return 1
  else
    echo "${fb7}" > filebeat.yml || return 1
    if [ "`uname -s`" != "Darwin" ]; then
      sed -i 's/full/none/g' filebeat.yml || return 1
    else
      sed -i '' -E 's/full/none/g' filebeat.yml || return 1
    fi
  fi

  echo "${green}[DEBUG]${reset} Created filebeat.yml"

  if [ $(checkversion $VERSION) -ge $(checkversion "8.0.0") ]; then
    STRINGMB="command: metricbeat --environment container --strict.perms=false"
    STRINGFB="command: filebeat --environment container --strict.perms=false"
  elif [ $(checkversion $VERSION) -ge $(checkversion "7.7.0") ] && [ $(checkversion $VERSION) -lt $(checkversion "8.0.0") ]; then
    STRINGMB="command: metricbeat --environment container --strict.perms=false"
    STRINGFB="command: filebeat --environment container --strict.perms=false"
  else
    STRINGMB="command: metricbeat -e --strict.perms=false"
    STRINGFB="command: filebeat -e --strict.perms=false"
  fi

  cat > monitor-compose.yml<<EOF || return 1
version: '2.2'

services:
  metricbeat:
    user: root
    ${STRINGMB}
    image: docker.elastic.co/beats/metricbeat:${VERSION}
    labels:
      co.elastic.logs/module: beats
    volumes: ['./metricbeat.yml:/usr/share/metricbeat/metricbeat.yml', 'certs:\$MB_CERTS_DIR', './temp:/temp', '/var/run/docker.sock:/var/run/docker.sock:ro']
    restart: on-failure
  filebeat:
    user: root
    ${STRINGFB}
    image: docker.elastic.co/beats/filebeat:${VERSION}
    labels:
      co.elastic.logs/module: beats
    volumes: ['./filebeat.yml:/usr/share/filebeat/filebeat.yml', 'certs:\$FB_CERTS_DIR', './temp:/temp', 'container_logs:/var/lib/docker/containers:ro', '/var/run/docker.sock:/var/run/docker.sock:ro']
    restart: on-failure

volumes:
  certs:
  container_logs:
    driver: local
    driver_opts:
      type: none
      o: bind
      # Resolve Docker's logs on the daemon host, including Docker Desktop's WSL VM.
      # shortcut: assumes the default data root, detect DockerRootDir if custom roots are needed.
      device: /var/lib/docker/containers
EOF

  if [ $(checkversion $VERSION) -lt $(checkversion "7.2.0") ]; then
    if [ "`uname -s`" != "Darwin" ]; then
      sed -i "/^  certs:$/d; s/'certs:/'\.\/certs:/g" monitor-compose.yml || return 1
    else
      sed -i '' -E "/^  certs:$/d; s/'certs:/'\.\/certs:/g" monitor-compose.yml || return 1
    fi
  fi

  echo "${green}[DEBUG]${reset} Created monitor-compose.yml"

  # add setting for xpack.monitoring.collection.enabled
  checkhealth || return $?

  echo "${green}[DEBUG]${reset} Setting xpack.monitoring.collection.enabled: true"
  if ! curl -f -sS -k -u "elastic:${PASSWD}" -X PUT "https://localhost:${ES_PORT}/_cluster/settings?pretty" -H 'Content-Type: application/json' -d'
{
  "persistent": {
    "xpack.monitoring.collection.enabled": true,
    "xpack.monitoring.elasticsearch.collection.enabled": false
  }
}
' >/dev/null; then
    echo "${red}[DEBUG]${reset} Unable to configure monitoring collection"
    return 1
  fi

  # add monitoring for APM if metricbeat.yml exists
  if [ -f apm-server.yml ] && [ -f metricbeat.yml ]; then
    if [ "`uname -s`" != "Darwin" ]; then
      sed -i 's/filebeat:5066"/filebeat:5066", "http:\/\/apm:5066"/g' metricbeat.yml || return 1
    else
      sed -i '' -E 's/filebeat:5066"/filebeat:5066", "http:\/\/apm:5066"/g' metricbeat.yml || return 1
    fi
    echo "${green}[DEBUG]${reset} Found APM-SERVER adding to beats monitoring"
  fi

  # TODO: need section for add monitoring for enterprise search if metricbeat.yml exists
  ##
  ##
  # add monitoring if monitoring is enabled and if enterprise search is 7.16.0+
  if [ $(checkversion $VERSION) -ge $(checkversion "7.16.0") ]; then
    if [ -f "${WORKDIR}/entsearch-compose.yml" ]; then
      echo "${green}[DEBUG]${reset} enterprise search found and the stack is 7.16.0+ - enabling enterprisesearch monitoring"
      cat >> "${WORKDIR}/metricbeat.yml"<<EOF || return 1
- module: enterprisesearch
  metricsets: ["health", "stats"]
  enabled: true
  period: 10s
  hosts: ["http://entsearch:3002"]
  username: "elastic"
  password: "${PASSWD}"
EOF

    fi
  fi

  # start service
  echo "${green}[DEBUG]${reset} Starting monitoring....."
  if ! compose -f monitor-compose.yml up -d >/dev/null 2>&1; then
    echo "${red}[DEBUG]${reset} Unable to start monitoring"
    return 1
  fi


} # End of monitor function


###############################################################################################################

snapshot() {
  local MINIO_IMAGE=cgr.dev/chainguard/minio:latest
  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || exit 1
    echo "${green}********** Deploying minio and snapshots **********${reset}"
  else
    cd "${WORKDIR}" || exit 1
    echo "${green}********** Deploying minio and snapshots **********${reset}"
  fi

  # check to see if snapshot-compose.yml already exists.
  if [ -f "snapshot-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} snapshot-compose.yml already exists. Exiting."
    exit 1
  fi

  # check to see if version match
  OLDVERSION=$(cat VERSION) || return 1
  if [ $(checkversion $VERSION) -gt $(checkversion $OLDVERSION) ]; then
    echo "${red}[DEBUG]${reset} Version needs to be equal or lower than stack version ${OLDVERSION}"
    exit 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || return 1

  # check health before continuing
  checkhealth || return 1
  mark_incomplete snapshot || return 1

  # pull image
  pullimage "$MINIO_IMAGE" || return $?

  # make data directory
  mkdir "${WORKDIR}/data" || return 1

  # Set UG
  # UG="`$(id -u)`:`$(id -g)`"
  UG="$(id -u):$(id -g)"

  # create snapshot-compose.yml
  cat > snapshot-compose.yml<<EOF || return 1
version: '2.2'

services:
  minio01:
    image: ${MINIO_IMAGE}
    user: "${UG}"
    environment:
      - MINIO_ROOT_USER=minio
      - MINIO_ROOT_PASSWORD=minio123
    volumes: ['./data:/data', './temp:/temp']
    command: server /data
    ports:
      - ${MINIO_PORT}:9000
    restart: on-failure
    healthcheck:
      test: ["CMD-SHELL", "MC_HOST_local=http://minio:minio123@localhost:9000 mc --config-dir /tmp/.mc ready local"]
      interval: 30s
      timeout: 10s
      retries: 5
  mc:
    image: ${MINIO_IMAGE}
    depends_on:
      minio01:
        condition: service_healthy
    entrypoint: >
      /bin/sh -ec '
      mc alias set s3 http://minio01:9000 minio minio123 --api s3v4;
      mc mb --ignore-existing s3/elastic;
      '
EOF

  echo "${green}[DEBUG]${reset} Starting minio"
  compose -f snapshot-compose.yml up -d minio01 >/dev/null 2>&1
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Unable to start minio container"
    exit 1
  else
    echo "${green}[DEBUG]${reset} minio01 container deployed"
  fi

  compose -f snapshot-compose.yml run --rm mc || return $?

  # find docker IP for minio01
  local minio_container
  minio_container=$(compose -f snapshot-compose.yml ps -q minio01) || return 1
  [ -n "$minio_container" ] || return 1
  IP=$(docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$minio_container") || return 1
  [ -n "${IP}" ] || return 1

  # install repository-s3 plugin & add keystore items & restart container
  for instance in $ES_NODES
  do
    compose -f stack-compose.yml exec -T "$instance" bin/elasticsearch-plugin install --batch repository-s3 >/dev/null 2>&1
    if [ $? -ne 0 ]; then
      echo "${red}[DEBUG]${reset} Unable to install repository-s3 to ${instance}"
      exit 1
    else
      echo "${green}[DEBUG]${reset} repository-s3 installed to ${instance}"
    fi
    sleep 3
    if [ $(checkversion $VERSION) -ge $(checkversion "7.0.0") ]; then
      compose -f stack-compose.yml exec -T "$instance" bin/elasticsearch-keystore add -xf s3.client.minio01.access_key <<EOF || return 1
minio
EOF
      echo "${green}[DEBUG]${reset} added s3.client.minio01.access_key to keystore to ${instance}"
      compose -f stack-compose.yml exec -T "$instance" bin/elasticsearch-keystore add -xf s3.client.minio01.secret_key <<EOF || return 1
minio123
EOF
      echo "${green}[DEBUG]${reset} added s3.client.minio01.secret to keystore to ${instance}"
    else
      compose -f stack-compose.yml exec -T "$instance" bash -c "echo '-Des.allow_insecure_settings=true' >> config/jvm.options" || return 1
      echo "${green}[DEBUG]${reset} 6.x found adding -Des.allow_insecure_Settings=true in jvm.options"
    fi
    compose -f stack-compose.yml restart "$instance" >/dev/null 2>&1 || return 1
    echo "${green}[DEBUG]${reset} Restarted ${instance} after plugin and other changes"
    sleep 7
  done

  checkhealth || return 1

  # add repsitory
  if [ $(checkversion $VERSION) -ge $(checkversion "7.0.0") ]; then
    curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_snapshot/minio01" -H 'Content-Type: application/json' -d'
{
  "type" : "s3",
  "settings" : {
    "bucket" : "elastic",
    "client" : "minio01",
    "endpoint": "'${IP}':9000",
    "protocol": "http",
    "path_style_access" : "true"
  }
}' >/dev/null || return 1

    echo "${green}[DEBUG]${reset} Added minio01 snapshot repository"

    if [ $(checkversion $VERSION) -ge $(checkversion "7.4.0") ]; then
      curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_slm/policy/minio-snapshot-policy" -H 'Content-Type: application/json' -d'{  "schedule": "0 */30 * * * ?",   "name": "<minio-snapshot-{now/d}>",   "repository": "minio01",   "config": {     "partial": true  },  "retention": {     "expire_after": "5d",     "min_count": 1,     "max_count": 20   }}' >/dev/null || return 1
      echo "${green}[DEBUG]${reset} Added minio-snapshot-policy"
      sleep 3
      curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_slm/policy/minio-snapshot-policy/_execute" >/dev/null || return 1
      echo "${green}[DEBUG]${reset} Executed minio-snapshot-policy"
    fi
  elif [ $(checkversion $VERSION) -lt $(checkversion "7.0.0") ]; then
    curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_snapshot/minio01" -H 'Content-Type: application/json' -d'
{
  "type": "s3",
  "settings": {
    "bucket": "elastic",
    "access_key": "minio",
    "secret_key": "minio123",
    "endpoint": "'${IP}':9000",
    "protocol": "http"
  }
}' >/dev/null || return 1

    echo "${green}[DEBUG]${reset} Added minio01 snapshot repository"
  fi

}  # End of snapshot function


###############################################################################################################

fleet() {
  local FLEET_IMAGE FLEET_SERVICE_TOKENS_API FLEET_SETUP FLEET_SETUP_PID
  # Fleet Server requires 7.13 or greater.
  if [ $(checkversion $VERSION) -lt $(checkversion "7.13.0") ]; then
    echo "${red}[DEBUG]${reset} Fleet Server requires 7.13.0 or later."
    help
    return 1
  fi

  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || exit 1
    echo "${green}********** Deploying FLEET **********${reset}"
  else
    cd "${WORKDIR}" || exit 1
    echo "${green}********** Deploying FLEET **********${reset}"
  fi

  # check to see if fleet-compose.yml already exists.
  if [ -f "fleet-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} fleet-compose.yml already exists. Exiting."
    exit 1
  fi

  # check to see if version match
  OLDVERSION=$(cat VERSION) || exit 1
  if [ $(checkversion $VERSION) -gt $(checkversion $OLDVERSION) ]; then
    echo "${red}[DEBUG]${reset} Version needs to be equal or lower than stack version ${OLDVERSION}"
    exit 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || exit 1

  # check health before continuing
  checkhealth || exit 1
  mark_incomplete fleet || return 1

  # Agent 9.x images moved out of beats; complete retains browser Synthetics dependencies.
  if [ $(checkversion "$VERSION") -ge $(checkversion "9.0.0") ]; then
    FLEET_IMAGE="docker.elastic.co/elastic-agent/elastic-agent-complete:${VERSION}"
  elif [ $(checkversion "$VERSION") -ge $(checkversion "8.1.0") ]; then
    FLEET_IMAGE="docker.elastic.co/beats/elastic-agent-complete:${VERSION}"
  else
    FLEET_IMAGE="docker.elastic.co/beats/elastic-agent:${VERSION}"
  fi
  pullimage "$FLEET_IMAGE" || exit 1

  # get IP
  if [[ "$OSTYPE" == "linux-gnu"* ]]; then
    IP=`ip route get 8.8.8.8 | head -1 | cut -d' ' -f7`
    echo "${green}[DEBUG]${reset} OS: LINUX   IP found: ${IP}"
  elif [[ "$OSTYPE" == "darwin"* ]]; then
    INTERFACE=`netstat -rn | grep UGScg | awk '{ print $NF }'| tail -n1`
    IP=`ifconfig ${INTERFACE} | grep -v inet6 | grep inet | awk '{ print $2 }'`
    echo "${green}[DEBUG]${reset} OS: macOS   IP found: ${IP}"
  else
    IP="NEED-2-UPDATE"
    echo "${red}[DEBUG]${reset} OS: UNKNONW(script only works with linux or macOS)   IP found: ${IP}"
  fi

  # add to .env
  cat >> .env<<EOF || exit 1
FLEET_CERTS_DIR=/usr/share/elastic-agent/certificates
EOF

  # add to elasticsearch.yml if it doesnt exist
  if [ `grep -c "xpack.security.authc.api_key.enabled" "${WORKDIR}/elasticsearch.yml"` = 0 ]; then
    cat >> elasticsearch.yml<<EOF || exit 1
xpack.security.authc.api_key.enabled: true
EOF
    # restart elasticsearch
    for instance in $ES_NODES
    do
      compose -f stack-compose.yml restart "$instance" >/dev/null 2>&1 || exit 1
      sleep 10
      echo "${green}[DEBUG]${reset} Restarting ${instance} for FLEET"
    done

    checkhealth || exit 1

  fi

  # bootstrap fleet on ES & KB
  echo "${green}[DEBUG]${reset} Setting up kibana for fleet"
  echo ""
  (
    local deadline=$((SECONDS + 120))
    while (( SECONDS < deadline )); do
      # Kibana may still be restarting after Elasticsearch becomes healthy.
      if FLEET_SETUP=$(curl -f -sS -k --connect-timeout 5 --max-time 10 -u "elastic:${PASSWD}" -XPOST https://localhost:${KIBANA_PORT}/api/fleet/setup --header 'kbn-xsrf: true'); then
        jq -e '.isInitialized == true' <<< "$FLEET_SETUP" >/dev/null 2>&1 && exit 0
      fi
      sleep 2
    done
    echo "${red}[DEBUG]${reset} Timed out waiting for Fleet setup" >&2
    exit 1
  ) &
  FLEET_SETUP_PID=$!
  spinner "$FLEET_SETUP_PID" "${blue}[DEBUG]${reset} Waiting for Fleet setup (about 2 minutes maximum)."
  wait "$FLEET_SETUP_PID" || exit 1
  echo ""

  # create fleet.yml
  if [ ! -f "${WORKDIR}/fleet.yml" ]; then
    # touch ${WORKDIR}/fleet.yml
    cat > "${WORKDIR}/fleet.yml" <<EOF || exit 1
agent.monitoring:
  enabled: true
  logs: true
  metrics: true
  http:
      enabled: true
      host: 0.0.0.0
      port: 6791
EOF
  fi

  # Setting Fleet URL
  echo "${green}[DEBUG]${reset} Setting Fleet URL as https://${IP}:${FLEET_PORT}"
  # API compatibility follows the running Kibana version, which may be newer than this Agent.
  FLEET_SERVICE_TOKENS_API="service-tokens"
  if [ $(checkversion "$OLDVERSION") -ge $(checkversion "9.0.0") ]; then
    FLEET_SERVICE_TOKENS_API="service_tokens"
    curl -f -sS -k -u "elastic:${PASSWD}" -XPOST "https://localhost:${KIBANA_PORT}/api/fleet/fleet_server_hosts" \
    --header 'kbn-xsrf: true' \
    --header 'Content-Type: application/json' \
    -d '{"name":"Default","host_urls":["https://'${IP}':'${FLEET_PORT}'"],"is_default":true}' >/dev/null
  else
    curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${KIBANA_PORT}/api/fleet/settings" \
    --header 'kbn-xsrf: true' \
    --header 'Content-Type: application/json' \
    -d '{"fleet_server_hosts":["https://'${IP}':'${FLEET_PORT}'"]}' >/dev/null
  fi
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Unable to configure Fleet Server hosts" >&2
    exit 1
  fi

  # Create the service token shared by both Agent configuration branches.
  SERVICETOKEN=$(set -o pipefail; curl -f -sS -k -u "elastic:${PASSWD}" -XPOST "https://localhost:${KIBANA_PORT}/api/fleet/${FLEET_SERVICE_TOKENS_API}" --header 'kbn-xsrf: true' | jq -er '.value | select(type == "string" and length > 0)')
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Unable to create a Fleet Server service token" >&2
    exit 1
  fi

  if [ $(checkversion $VERSION) -lt $(checkversion "8.1.0") ]; then

    # Get policy_id
    if ! POLICYID=$(set -o pipefail; curl -f -sS -k -u "elastic:${PASSWD}" -XGET https://localhost:${KIBANA_PORT}/api/fleet/agent_policies | jq -er '.items[] | select(.name | contains("Server policy")) | .id | select(type == "string" and length > 0)'); then
      echo "${red}[DEBUG]${reset} Unable to get a Fleet Server policy" >&2
      exit 1
    fi
    echo "${green}[DEBUG]${reset} Fleet Server Policy ID: ${POLICYID}"

    # Get enrollment token
    if ! ENROLLTOKEN=$(set -o pipefail; curl -f -sS -k -u "elastic:${PASSWD}" -XGET "https://localhost:${KIBANA_PORT}/api/fleet/enrollment-api-keys" | jq -er --arg policy "$POLICYID" '.list[] | select(.policy_id == $policy) | .api_key | select(type == "string" and length > 0)'); then
      echo "${red}[DEBUG]${reset} Unable to get a Fleet Server enrollment token" >&2
      exit 1
    fi
    echo "${green}[DEBUG]${reset} Fleet Server enrollment token found"

#    # Setting Fleet URL
#    echo "${green}[DEBUG]${reset} Setting Fleet URL"
#    curl -k -u "elastic:${PASSWD}" -XPUT "https://localhost:5601/api/fleet/settings" \
#    --header 'kbn-xsrf: true' \
#    --header 'Content-Type: application/json' \
#    -d '{"fleet_server_hosts":["https://'${IP}':'${FLEET_PORT}'"]}' >/dev/null 2>&1
#
#    sleep 5

    ## ssl ca
    if [ -f "${WORKDIR}/ca.temp" ]; then
      rm -f -- "${WORKDIR}/ca.temp" || exit 1
    fi
    while read line
    do
      echo "    ${line}" >> "${WORKDIR}/ca.temp" || exit 1
    done < "${WORKDIR}/ca.crt" || exit 1
    CA=$(set -o pipefail; jq -R -s '.' < "${WORKDIR}/ca.temp" | tr -d '"') || exit 1
    rm -f -- "${WORKDIR}/ca.temp" || exit 1

    if [ $(checkversion $VERSION) -lt $(checkversion "8.0.0") ]; then
      generate_post_data()
        {
          cat <<EOF
{
  "hosts":["https://${IP}:${ES_PORT}"],
  "config_yaml":"ssl:\n  verification_mode: none\n  certificate_authorities:\n  - |\n${CA}"
}
EOF
        }

      curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${KIBANA_PORT}/api/fleet/outputs/fleet-default-output" \
      --header 'kbn-xsrf: true' \
      --header 'Content-Type: application/json' \
      -d "$(generate_post_data)" >/dev/null || {
        echo "${red}[DEBUG]${reset} Unable to configure the Fleet Elasticsearch output" >&2
        exit 1
      }

      sleep 5
    else

      generate_post_data()
      {
        cat <<EOF
{
  "name": "default",
  "type": "elasticsearch",
  "hosts": ["https://${IP}:${ES_PORT}"],
  "is_default": true,
  "is_default_monitoring": true,
  "ca_trusted_fingerprint": "${FINGERPRINT}",
  "config_yaml": "ssl:\n  verification_mode: none\n  certificate_authorities:\n  - |\n${CA}"
}
EOF
      }

      curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${KIBANA_PORT}/api/fleet/outputs/fleet-default-output" \
      --header 'kbn-xsrf: true' \
      --header 'Content-Type: application/json' \
      -d "$(generate_post_data)" >/dev/null || {
        echo "${red}[DEBUG]${reset} Unable to configure the Fleet Elasticsearch output" >&2
        exit 1
      }

      sleep 5

    fi

    # generate fleet-compose.yml
    cat > fleet-compose.yml<<EOF || exit 1
version: '2.2'

services:
  fleet:
    user: root
    image: ${FLEET_IMAGE}
    environment:
      - FLEET_SERVER_ENABLE=true
      - FLEET_URL=https://fleet:8220
      - FLEET_CA=/usr/share/elastic-agent/certificates/ca/ca.crt
      - FLEET_SERVER_ELASTICSEARCH_HOST=https://es01:9200
      - FLEET_SERVER_ELASTICSEARCH_CA=/usr/share/elastic-agent/certificates/ca/ca.crt
      - FLEET_SERVER_CERT=/usr/share/elastic-agent/certificates/fleet/fleet.crt
      - FLEET_SERVER_CERT_KEY=/usr/share/elastic-agent/certificates/fleet/fleet.key
      - FLEET_SERVER_SERVICE_TOKEN=${SERVICETOKEN}
      - CERTIFICATE_AUTHORITIES=/usr/share/elastic-agent/certificates/ca/ca.crt
    ports:
      - ${FLEET_PORT}:8220
      - ${APM_PORT}:8200
    restart: on-failure
    volumes: ['certs:\$FLEET_CERTS_DIR', './temp:/temp', './fleet.yml:/usr/share/elastic-agent/fleet.yml']

volumes: {"certs"}
EOF

    echo "${green}[DEBUG]${reset} Created fleet-compose.yml"

  elif [ $(checkversion $VERSION) -ge $(checkversion "8.1.0") ]; then

    # Create Fleet server policy
    echo "${green}[DEBUG]${reset} Creating Fleet Server Policy"
    curl -f -sS -k -u "elastic:${PASSWD}" "https://localhost:${KIBANA_PORT}/api/fleet/agent_policies?sys_monitoring=true" \
    --header 'kbn-xsrf: true' \
    --header 'Content-Type: application/json' \
    -d '{"id":"fleet-server-policy","name":"Fleet Server policy","description":"","namespace":"default","monitoring_enabled":["logs","metrics"],"has_fleet_server":true}' >/dev/null || {
      echo "${red}[DEBUG]${reset} Unable to create a Fleet Server policy" >&2
      exit 1
    }

    sleep 5

#    # Setting Fleet URL
#    echo "${green}[DEBUG]${reset} Setting Fleet URL"
#    curl -k -u "elastic:${PASSWD}" -XPUT "https://localhost:5601/api/fleet/settings" \
#    --header 'kbn-xsrf: true' \
#    --header 'Content-Type: application/json' \
#    -d '{"fleet_server_hosts":["https://'${IP}':'${FLEET_PORT}'"]}' >/dev/null 2>&1
#
#    sleep 5

    # setting Elasticsearch URL and SSL certificate and fingerprint
    echo "${green}[DEBUG]${reset} Setting Elasticsearch URL & Fingerprint & SSL CA"

    ## fingerprint
    FINGERPRINT=$(set -o pipefail; openssl x509 -fingerprint -sha256 -noout -in "${WORKDIR}/ca.crt" | awk -F"=" {' print $2 '} | sed s/://g) || exit 1
    [ -n "$FINGERPRINT" ] || exit 1

    ## ssl ca
    if [ -f "${WORKDIR}/ca.temp" ]; then
      rm -f -- "${WORKDIR}/ca.temp" || exit 1
    fi
    while read line
    do
      echo "    ${line}" >> "${WORKDIR}/ca.temp" || exit 1
    done < "${WORKDIR}/ca.crt" || exit 1
    CA=$(set -o pipefail; jq -R -s '.' < "${WORKDIR}/ca.temp" | tr -d '"') || exit 1
    rm -f -- "${WORKDIR}/ca.temp" || exit 1

    generate_post_data()
    {
      cat <<EOF
{
  "name": "default",
  "type": "elasticsearch",
  "hosts": ["https://${IP}:${ES_PORT}"],
  "is_default": true,
  "is_default_monitoring": true,
  "ca_trusted_fingerprint": "${FINGERPRINT}",
  "config_yaml": "ssl:\n  verification_mode: none\n  certificate_authorities:\n  - |\n${CA}"
}
EOF
    }

    curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${KIBANA_PORT}/api/fleet/outputs/fleet-default-output" \
    --header 'kbn-xsrf: true' \
    --header 'Content-Type: application/json' \
    -d "$(generate_post_data)" >/dev/null || {
      echo "${red}[DEBUG]${reset} Unable to configure the Fleet Elasticsearch output" >&2
      exit 1
    }

    sleep 5

    # generate fleet-compose.yml
    cat > fleet-compose.yml<<EOF || exit 1
version: '2.2'

services:
  fleet:
    user: root
    image: ${FLEET_IMAGE}
    environment:
      - FLEET_SERVER_ENABLE=true
      - FLEET_URL=https://fleet:8220
      - FLEET_CA=/usr/share/elastic-agent/certificates/ca/ca.crt
      - FLEET_SERVER_ELASTICSEARCH_HOST=https://es01:9200
      - FLEET_SERVER_ELASTICSEARCH_CA=/usr/share/elastic-agent/certificates/ca/ca.crt
      - FLEET_SERVER_CERT=/usr/share/elastic-agent/certificates/fleet/fleet.crt
      - FLEET_SERVER_CERT_KEY=/usr/share/elastic-agent/certificates/fleet/fleet.key
      - FLEET_SERVER_SERVICE_TOKEN=${SERVICETOKEN}
      - FLEET_SERVER_POLICY_ID=fleet-server-policy
      - CERTIFICATE_AUTHORITIES=/usr/share/elastic-agent/certificates/ca/ca.crt
    ports:
      - ${FLEET_PORT}:8220
      - ${APM_PORT}:8200
    restart: on-failure
    volumes: ['certs:\$FLEET_CERTS_DIR', './temp:/temp', './fleet.yml:/usr/share/elastic-agent/fleet.yml']

volumes: {"certs"}
EOF

    echo "${green}[DEBUG]${reset} Created fleet-compose.yml"

  fi

  compose -f fleet-compose.yml up -d
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Unable to start Fleet Server" >&2
    exit 1
  fi
  echo "${green}[DEBUG]${reset} Started FLEET SERVER. - Please give it about a minute for things to settle before you go into the FLEET app."

  echo ""
  echo "${red}[DEBUG]${reset} Not sure if its my script or a bug but even when the Fleet server is registered correctly and healthy and you send the kibana API call to set the default fleet output"
  echo "${red}[DEBUG]${reset} It updates the Fleet Settings in kibana but does not update the Fleet server's state.yml in 7.x"
  echo "${red}[DEBUG]${reset} Please browse to Fleet Settings and add something like \"# dork\" to the ${green}Elasticsearch output configuration (YAML)${reset} section and SAVE to update it"
} # End of FLEET


###############################################################################################################

entsearch() {
  if [ $(checkversion "$VERSION") -lt $(checkversion "7.7.0") ] || [ $(checkversion "$VERSION") -ge $(checkversion "9.0.0") ]; then
    echo "${red}[DEBUG]${reset} Enterprise Search requires version 7.7.0 through 8.x."
    help
    return 1
  fi

  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || return 1
    echo "${green}********** Deploying Enterprise Search **********${reset}"
  else
    cd "${WORKDIR}" || return 1
    echo "${green}********** Deploying Enterprise Search **********${reset}"
  fi

  # check to see if entsearch-compose.yml already exists.
  if [ -f "entsearch-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} entsearch-compose.yml already exists. Exiting."
    return 1
  fi

  # check to see if version match
  OLDVERSION=$(cat VERSION) || return 1
  if [ $(checkversion "$OLDVERSION") -ge $(checkversion "9.0.0") ]; then
    echo "${red}[DEBUG]${reset} Enterprise Search is unavailable on Elasticsearch 9.x."
    return 1
  fi
  if [ $(checkversion $VERSION) -gt $(checkversion $OLDVERSION) ]; then
    echo "${red}[DEBUG]${reset} Version needs to be equal or lower than stack version ${OLDVERSION}"
    return 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || return 1

  # check health before continuing
  checkhealth || return 1
  mark_incomplete entsearch || return 1

  # pull image
  pullimage "docker.elastic.co/enterprise-search/enterprise-search:${VERSION}" || return $?

  # generate kibana encryption key
  ENCRYPTION_KEY=$(set -o pipefail; openssl rand -base64 40 | tr -d "=+/" | cut -c1-32) || return 1

  # add to .env
  cat >> .env<<EOF || return 1
ENTSEARCH_CERTS_DIR=/usr/share/enterprise-search/config/certificates
EOF
  echo "${green}[DEBUG]${reset} Added ENTSEARCH_CERTS_DIR to .env"

  # add to elasticsearch.yml
  if [ `grep -c "xpack.security.authc.api_key.enabled" "${WORKDIR}/elasticsearch.yml"` = 0 ]; then
    cat >> elasticsearch.yml<<EOF || return 1
xpack.security.authc.api_key.enabled: true
EOF
  echo "${green}[DEBUG]${reset} Added xpack.security.authc.api_key.enabled to elasticsearch.yml"
  fi

  # adding action.auto_create_index
  cat >> elasticsearch.yml<<EOF || return 1
action.auto_create_index: ".ent-search-*-logs-*,-.ent-search-*,-test-.ent-search-*,+*"
EOF
  echo "${green}[DEBUG]${reset} Added action.auto_create_index to elasticsearch.yml"

  # add to kibana.yml
  if [ $(checkversion $VERSION) -ge $(checkversion "7.10.0") ]; then
    cat >> kibana.yml<<EOF || return 1
enterpriseSearch.host: "http://entsearch:3002"
EOF
  echo "${green}[DEBUG]${reset} Added enterpriseSearch.host to kibana.yml"
  fi

  # restart elasticsearch
  for instance in $ES_NODES kibana
  do
    compose -f stack-compose.yml restart "$instance" >/dev/null 2>&1 || return 1
    sleep 10
    echo "${green}[DEBUG]${reset} Restarting ${instance} for Enterprise Search"
  done

  checkhealth || return 1

  # create enterprise-search.yml
  cat > enterprise-search.yml<<EOF || return 1
elasticsearch.host: https://es01:9200
elasticsearch.ssl.enabled: true
elasticsearch.ssl.certificate_authority: /usr/share/enterprise-search/config/certificates/ca/ca.crt

elasticsearch.username: elastic
elasticsearch.password: ${PASSWD}

# ent_search.auth.default.source: standard
ent_search.ssl.enabled: false

ent_search.listen_host: 0.0.0.0
ent_search.listen_port: 3002
ent_search.external_url: http://localhost:${ENTSEARCH_PORT}

filebeat_log_directory: /var/log/enterprise-search
log_directory: /var/log/enterprise-search
secret_management.encryption_keys: [${ENCRYPTION_KEY}]
secret_session_key: "${ENCRYPTION_KEY}"
EOF

  echo "${green}[DEBUG]${reset} Created enterprise-search.yml"

  # generate entsearch-compose.yml
  cat > entsearch-compose.yml<<EOF || return 1
version: '2.2'

services:
  entsearch:
    image: docker.elastic.co/enterprise-search/enterprise-search:${VERSION}
    environment:
      - "ENT_SEARCH_DEFAULT_PASSWORD=${PASSWD}"
      - "allow_es_settings_modification=true"
      - "elasticsearch.startup_retry.interval=15"
    volumes: ['./enterprise-search.yml:/usr/share/enterprise-search/config/enterprise-search.yml', 'certs:\$ENTSEARCH_CERTS_DIR', './temp:/temp']
    ports:
      - ${ENTSEARCH_PORT}:3002
    restart: on-failure

volumes: {"certs"}
EOF

  echo "${green}[DEBUG]${reset} Created entsearch-compose.yml"

  compose -f entsearch-compose.yml up -d >/dev/null 2>&1 || return 1
  echo "${green}[DEBUG]${reset} Started Enterprise Search.  It takes a ${red}WHILE!!${reset} to finish install. Please run ${COMPOSE[*]} -f entsearch-compose.yml logs -f entsearch to view progress"
  echo "Open http://localhost:${ENTSEARCH_PORT} and sign in as enterprise_search using the password stored in .env, or open Kibana on newer versions."
  # echo "${green}[DEBUG]${reset} If you are redirected to http://localhost:3002 then edit elasticstack/enterprise-search.yml and change ent_search.external_url: http://localhost:${ENTSEARCH_PORT} to localhost to your IP"


  # add monitoring if monitoring is enabled and if enterprise search is 7.16.0+
  if [ $(checkversion $VERSION) -ge $(checkversion "7.16.0") ]; then
    if [ -f "${WORKDIR}/monitor-compose.yml" ]; then
      echo "${green}[DEBUG]${reset} monitoring found and the stack is 7.16.0+ - enabling enterprisesearch monitoring"
      cat >> "${WORKDIR}/metricbeat.yml"<<EOF || return 1
- module: enterprisesearch
  metricsets: ["health", "stats"]
  enabled: true
  period: 10s
  hosts: ["http://entsearch:3002"]
  username: "elastic"
  password: "${PASSWD}"
EOF
      compose -f monitor-compose.yml restart metricbeat >/dev/null 2>&1 || return 1
      echo "${green}[DEBUG]${reset} metricbeat container restarted"
    fi
  fi

} # End of Enterprise Search

###############################################################################################################

apm() {
  # adding monitoring
  VERSION=${1}
  version "${VERSION}" || return $?
  if [ $(checkversion "$VERSION") -ge $(checkversion "7.16.0") ]; then
    echo "${red}[DEBUG]${reset} This standalone APM configuration supports versions before 7.16.0. Please use fleet for newer versions."
    return 1
  fi

  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || return $?
  fi
  cd -- "${WORKDIR}" || return 1
  echo "${green}********** Deploying apm-server **********${reset}"

  # check to see if apm-compose.yml already exists.
  if [ -f "apm-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} apm-compose.yml already exists. Exiting."
    return 1
  fi

  # check to see if version match
  OLDVERSION=$(cat VERSION) || return 1
  if [ $(checkversion $VERSION) -gt $(checkversion $OLDVERSION) ]; then
    echo "${red}[DEBUG]${reset} Version needs to be equal or lower than stack version ${OLDVERSION}"
    return 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || return $?

  # check health before continuing
  checkhealth || return $?
  mark_incomplete apm || return 1

  # pull image
  pullimage "docker.elastic.co/apm/apm-server:${VERSION}" || return $?

  # add APM_CERTS_DIR to .env
  cat >> .env<<EOF || return 1
APM_CERTS_DIR=/usr/share/apm-server/certificates
EOF


  # create apm-server.yml
  cat > apm-server.yml<<EOF || return 1
apm-server:
  host: "0.0.0.0:8200"

  ssl:
    enabled: false
    certificate: '/usr/share/apm-server/certificates/apm/apm.crt'
    key: '/usr/share/apm-server/certificates/apm/apm.key'

  kibana:
    enabled: true
    host: "kibana:5601"
    protocol: "https"
    username: "elastic"
    password: "${PASSWD}"
    ssl.enabled: true
    ssl.verification_mode: full
    ssl.certificate_authorities: ["/usr/share/apm-server/certificates/ca/ca.crt"]

output.elasticsearch:
  hosts: [${ES_OUTPUT_HOSTS}]
  enabled: true
  protocol: "https"
  username: "elastic"
  password: "${PASSWD}"
  ssl.enabled: true
  ssl.verification_mode: full
  ssl.certificate_authorities: ["/usr/share/apm-server/certificates/ca/ca.crt"]

http.enabled: true
http.host: 0.0.0.0
http.port: 5066
EOF

  echo "${green}[DEBUG]${reset} apm-server.yml created"

  if [ ${MAJOR} = "7" ] && [ ${MINOR} -ge "7" ]; then
    STRINGAPM="command: apm-server --environment container --strict.perms=false"
  else
    STRINGAPM="command: apm-server -e --strict.perms=false"
  fi

  apm7="version: '2.2'

services:
  apm:
    image: docker.elastic.co/apm/apm-server:${VERSION}
    ${STRINGAPM}
    volumes: ['certs:\$APM_CERTS_DIR', './apm-server.yml:/usr/share/apm-server/apm-server.yml', './temp:/temp']
    ports:
      - ${APM_PORT}:8200
    restart: on-failure

volumes: {\"certs\"}
  "

  apm6="version: '2.2'

services:
  apm:
    image: docker.elastic.co/apm/apm-server:${VERSION}
    ${STRINGAPM}
    volumes: ['./certs:\$APM_CERTS_DIR', './apm-server.yml:/usr/share/apm-server/apm-server.yml', './temp:/temp']
    ports:
      - ${APM_PORT}:8200
    restart: on-failure
  "

  if [ $(checkversion $VERSION) -ge $(checkversion "7.2.0") ]; then
    echo "${apm7}" > apm-compose.yml || return 1
  else
    echo "${apm6}" > apm-compose.yml || return 1
  fi

  # starting APM
  if ! compose -f apm-compose.yml up -d >/dev/null 2>&1; then
    echo "${red}[DEBUG]${reset} Unable to start APM"
    return 1
  else
    echo "${green}[DEBUG]${reset} APM started"
  fi

  # add monitoring for APM if metricbeat.yml exists
  if [ -f metricbeat.yml ]; then
    if [ "`uname -s`" != "Darwin" ]; then
      sed -i 's/filebeat:5066"/filebeat:5066", "http:\/\/apm:5066"/g' metricbeat.yml || return 1
    else
      sed -i '' -E 's/filebeat:5066"/filebeat:5066", "http:\/\/apm:5066"/g' metricbeat.yml || return 1
    fi
    if ! compose -f monitor-compose.yml restart metricbeat >/dev/null 2>&1; then
      echo "${red}[DEBUG]${reset} Unable to restart metricbeat"
      return 1
    fi
    echo "${green}[DEBUG]${reset} added apm monitoring and restarted metricbeat"
  fi

} # End of apm function

# LDAP
ldap() {
  if [ $(checkversion "$VERSION") -lt $(checkversion "7.0.0") ]; then
    echo "${red}[DEBUG]${reset} This LDAP configuration requires Elasticsearch 7.0.0 or later."
    return 1
  fi

  # check to see if ${WORKDIR} exits
  if [ ! -d "${WORKDIR}" ]; then
    echo "${red}[DEBUG]${reset} Deployment does not exist.  Starting deployment first"
    stack "${VERSION}" || return 1
    echo "${green}********** Deploying OpenLDAP server and configure the stack with LDAP **********${reset}"
  else
    cd "${WORKDIR}" || return 1
    echo "${green}********** Deploying OpenLDAP server and configure the stack with LDAP **********${reset}"
  fi

  # check to see if ldap-compose.yml already exists.
  if [ -f "ldap-compose.yml" ]; then
    echo "${red}[DEBUG]${reset} ldap-compose.yml already exists. Exiting."
    return 1
  fi

  OLDVERSION=$(cat VERSION) || return 1
  if [ $(checkversion "$OLDVERSION") -lt $(checkversion "7.0.0") ]; then
    echo "${red}[DEBUG]${reset} This LDAP configuration requires Elasticsearch 7.0.0 or later."
    return 1
  fi

  # grab the elastic password
  load_topology || return 1
  grabpasswd || return 1

  # check health before continuing
  checkhealth || return 1
  mark_incomplete ldap || return 1

  # pull image
  pullimage "osixia/openldap" || return $?

  # create ldif
  echo "${green}[DEBUG]${reset} Generating ldap.ldif"
  cat > ldap.ldif <<EOF || return 1
# Entry 2: cn=user1,dc=example,dc=org
dn: cn=user1,dc=example,dc=org
cn: user1
displayname: user1
givenname: user1
mail: user1@lab.lab
objectclass: inetOrgPerson
objectclass: top
sn: user1
userpassword: user1

# Entry 3: cn=user2,dc=example,dc=org
dn: cn=user2,dc=example,dc=org
cn: user2
displayname: user2
givenname: user2
mail: user2@lab.lab
objectclass: inetOrgPerson
objectclass: top
sn: user2
userpassword: user2

# Entry 4: ou=groups,dc=example,dc=org
dn: ou=groups,dc=example,dc=org
objectclass: organizationalUnit
objectclass: top
ou: groups

# Entry 5: cn=admins,ou=groups,dc=example,dc=org
dn: cn=admins,ou=groups,dc=example,dc=org
cn: admins
objectclass: groupOfUniqueNames
objectclass: top
uniquemember: cn=user1,dc=example,dc=org

# Entry 6: cn=users,ou=groups,dc=example,dc=org
dn: cn=users,ou=groups,dc=example,dc=org
cn: users
objectclass: groupOfUniqueNames
objectclass: top
uniquemember: cn=user2,dc=example,dc=org

# Entry 7: ou=users,dc=example,dc=org
dn: ou=users,dc=example,dc=org
objectclass: organizationalUnit
objectclass: top
ou: users
EOF

  # create ldap-compose.yml
  cat > ldap-compose.yml<<EOF || return 1
version: '2.2'

services:
  ldap:
    image: osixia/openldap
    volumes: ['./ldap.ldif:/tmp/ldap.ldif', './temp:/temp']
    ports:
      - ${LDAP_PORT}:389
    restart: on-failure
EOF

  # Start OpenLDAP
  echo "${green}[DEBUG]${reset} Starting OpenLDAP"
  compose -f ldap-compose.yml up -d >/dev/null 2>&1
  if [ $? -ne 0 ]; then
    echo "${red}[DEBUG]${reset} Unable to start openldap container"
    return 1
  else
    echo "${green}[DEBUG]${reset} OpenLDAP container deployed"
  fi

  sleep 10

  # import ldap.ldif
  echo "${green}[DEBUG]${reset} Importing ldap.ldif"
  compose -f ldap-compose.yml exec -T ldap ldapadd -x -D "cn=admin,dc=example,dc=org" -w admin -f /tmp/ldap.ldif -H ldap://localhost -ZZ >/dev/null 2>&1 || return 1

  # updating elasticsearch.yml
  echo "${green}[DEBUG]${reset} Updating elasticsearch.yml"
  cat >> elasticsearch.yml<<EOF || return 1

xpack:
  security:
    authc:
      realms:
        ldap:
          ldap1:
            order: 0
            url: "ldap://ldap"
            bind_dn: "cn=admin, dc=example, dc=org"
            user_search:
              base_dn: "dc=example,dc=org"
              filter: "(cn={0})"
            group_search:
              base_dn: "dc=example,dc=org"
EOF


  # Creating role_mapping
  echo "${green}[DEBUG]${reset} Creating role_mappings"

  curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/role_mapping/ldap-admin" -H 'Content-Type: application/json' -d'
{
    "enabled" : true,
    "roles" : [
      "superuser"
    ],
    "rules" : {
      "all" : [
        {
          "field" : {
            "realm.name" : "ldap1"
          }
        },
        {
          "field" : {
            "groups" : "cn=admins,ou=groups,dc=example,dc=org"
          }
        }
      ]
    },
    "metadata" : { }
  }'  >/dev/null || return 1

  curl -f -sS -k -u "elastic:${PASSWD}" -XPUT "https://localhost:${ES_PORT}/_security/role_mapping/ldap-user" -H 'Content-Type: application/json' -d'
{
    "enabled" : true,
    "roles" : [
      "kibana_admin",
      "beats_admin",
      "machine_learning_admin",
      "watcher_admin",
      "transform_admin",
      "rollup_admin",
      "logstash_admin",
      "ingest_admin",
      "viewer"
    ],
    "rules" : {
      "all" : [
        {
          "field" : {
            "realm.name" : "ldap1"
          }
        },
        {
          "field" : {
            "groups" : "cn=users,ou=groups,dc=example,dc=org"
          }
        }
      ]
    },
    "metadata" : { }
  }' >/dev/null || return 1

  echo "${green}[DEBUG]${reset} Adding xpack.security.authc.realms.ldap.ldap1.secure_bind_password to keystore and restarting instances"
  for instance in $ES_NODES
  do
    compose -f stack-compose.yml exec -T "$instance" bin/elasticsearch-keystore add -xf xpack.security.authc.realms.ldap.ldap1.secure_bind_password <<EOF || return 1
admin
EOF
  compose -f stack-compose.yml restart "$instance" >/dev/null 2>&1 || return 1
  done

  # wait for cluster to be healthy
  checkhealth || return 1

  echo "${green}[DEBUG]${reset} LDAP configured"
  echo "The example LDAP administrator and user accounts are configured."
  echo ""
} # end of ldap

###############################################################################################################

if [ "${1}" != "cleanup" ]; then
  VERSION=${2}
  version "${VERSION}" || exit 1
  select_workdir
  validate_workdir || exit 1
  case "$1" in
    monitor|snapshot|fleet|entsearch|apm|ldap|datagen)
      if [ -d "$WORKDIR" ]; then
        python3 "$SCRIPT_ROOT/ui/deployments.py" check-activation "$WORKDIR" || exit 1
      fi ;;
  esac
fi

case ${1} in
  build|start|stack)
    stack "${2}" "${3:-cluster}"
    ;;
  datagen)
    datagen
    ;;
  monitor)
    if [ $(checkversion $VERSION) -ge $(checkversion "6.5.0") ]; then
      monitor "${2}"
    else
      help
      exit 1
    fi
    ;;
  snapshot)
    snapshot "${2}"
    ;;
  fleet)
    if [ $(checkversion $VERSION) -ge $(checkversion "7.13.0") ]; then
      fleet "${2}"
    else
      help
      exit 1
    fi
    ;;
  entsearch)
    if [ $(checkversion $VERSION) -ge $(checkversion "7.7.0") ] && [ $(checkversion "$VERSION") -lt $(checkversion "9.0.0") ]; then
      entsearch "${2}"
    else
      help
      exit 1
    fi
    ;;
  apm)
    apm "${2}"
    ;;
  ldap)
    ldap "${2}"
    ;;
  cleanup)
    if [ -n "${2:-}" ] && [ "$2" != --images ]; then
      VERSION=$2
      cleanup_version=$VERSION
      version "$VERSION" || exit 1
      select_workdir
      shift
    fi
    cleanup "${@:2}"
    ;;
  *)
    help
    exit 1
    ;;
esac
result=$?
if [[ "$result" == 0 && -n "$created_marker" ]]; then
  rm -f -- "$created_marker" || exit 1
fi
exit "$result"
