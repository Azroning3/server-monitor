#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 1 || ! "$1" =~ ^server-monitor-lab:[a-z0-9][a-z0-9-]{0,79}$ ]]; then
  echo 'Usage: deploy.sh server-monitor-lab:<release-tag>' >&2
  exit 64
fi
if [[ $(cat /var/lib/cloud/data/instance-id 2>/dev/null) != server-monitor-lab || $EUID != 0 ]]; then
  echo 'Deployment is limited to the disposable Server Monitor VM, as root.' >&2
  exit 64
fi

release=$1
cd /opt/server-monitor-lab
state=.last-good
exec 9>.deploy.lock
flock -n 9 || { echo 'Another deployment holds the lock.' >&2; exit 75; }

image_id() { docker image inspect --format '{{.Id}}' "$1"; }
compose() {
  local ref=$1
  shift
  SERVER_MONITOR_IMAGE=$ref docker compose --env-file .env -p server-monitor-lab \
    -f compose.yaml -f deploy/compose.release.yaml "$@"
}

wait_ready() {
  local ref=$1 expected_id=$2 container state_now attempt
  for ((attempt=1; attempt<=15; attempt++)); do
    container=$(compose "$ref" ps -a -q bot)
    if [[ -n "$container" ]]; then
      state_now=$(docker inspect --format '{{.State.Running}} {{.Image}}' "$container")
      if [[ "$state_now" == "true $expected_id" ]] &&
        compose "$ref" exec -T bot python - < deploy/probe.py >/dev/null 2>&1; then
        return 0
      fi
    fi
    sleep 2
  done
  return 1
}

activate() {
  compose "$1" up -d --no-deps --no-build --pull never bot &&
    wait_ready "$1" "$2"
}

target_id=$(image_id "$release")
previous=
previous_id=
if [[ -f "$state" ]]; then
  read -r previous previous_id < "$state"
  if [[ "$(image_id "$previous")" != "$previous_id" ]]; then
    echo 'The recorded rollback image is missing or its tag changed; refusing deployment.' >&2
    exit 1
  fi
fi

recover() {
  local failed=$?
  local container
  trap - EXIT INT TERM
  if (( failed == 0 )); then
    return
  fi
  set +e
  echo "Release $release failed its deployment or readiness check." >&2
  container=$(compose "$release" ps -a -q bot)
  if [[ -n "$container" ]]; then
    docker logs --tail 6 "$container" >&2
  fi
  if [[ -n "$previous" ]]; then
    if activate "$previous" "$previous_id"; then
      echo "Rollback verified: $previous ($previous_id)."
      exit 10
    fi
    echo "Rollback failed: $previous did not pass readiness." >&2
    exit 11
  fi
  if compose "$release" rm --stop --force bot; then
    echo 'No previous release. Removed the failed bot container.' >&2
    exit 12
  fi
  echo 'No previous release and removing the failed container did not succeed.' >&2
  exit 11
}

trap recover EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
echo "Deploying $release ($target_id)."
activate "$release" "$target_id"
tmp=$(mktemp .last-good.XXXXXX)
printf '%s %s\n' "$release" "$target_id" > "$tmp"
mv -f "$tmp" "$state"
trap - EXIT INT TERM
echo "Release verified: $release ($target_id)."
