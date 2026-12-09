#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ! "$1" =~ ^[a-f0-9]{40}$ ]]; then
  echo "Usage: $0 GIT_COMMIT RELEASE_BUNDLE_DIRECTORY" >&2
  exit 64
fi
if [[ $(cat /var/lib/cloud/data/instance-id 2>/dev/null) != server-monitor-lab || $EUID != 0 ]]; then
  echo 'This drill requires the disposable Server Monitor VM.' >&2
  exit 64
fi

revision=$1
bundle=$(realpath "$2")
cd /opt/server-monitor-lab
if [[ -e .last-good ]]; then
  echo 'Run the drill in a fresh VM.' >&2
  exit 1
fi
baseline=server-monitor-lab:baseline-$revision
candidate=server-monitor-lab:release-$revision
broken=server-monitor-lab:broken-$revision
compose=(docker compose --env-file .env -p server-monitor-lab -f compose.yaml)

check_grafana() {
  python3 - <<'PY'
import json
import urllib.request
with urllib.request.urlopen("http://127.0.0.1:3000/api/health", timeout=5) as response:
    assert json.load(response)["database"] == "ok"
PY
}

# shellcheck source=/dev/null
printf 'Guest: %s\n' "$(. /etc/os-release && echo "$PRETTY_NAME")"
printf 'Docker: %s\n' "$(docker version --format '{{.Server.Version}}')"
docker compose version
(cd "$bundle" && sha256sum --strict -c images.sha256)
docker image load -i "$bundle/images.tar.gz"
"${compose[@]}" config --quiet
"${compose[@]}" up -d --no-build node-exporter cadvisor prometheus grafana

stable_before=$(date +%s)
deploy/deploy.sh "$baseline"
printf 'Baseline deployment: %s s\n' "$(( $(date +%s) - stable_before ))"
deploy/deploy.sh "$candidate"
check_grafana
prometheus_id=$("${compose[@]}" ps -q prometheus)
grafana_id=$("${compose[@]}" ps -q grafana)
read -r known_good good_id < .last-good
[[ "$known_good" == "$candidate" ]]

failed_before=$(date +%s)
result=0
deploy/deploy.sh "$broken" || result=$?
if (( result != 10 )); then
  echo "Expected rejection followed by verified rollback (10), got $result." >&2
  exit 1
fi
printf 'Failed deployment and rollback: %s s (exit %s)\n' "$(( $(date +%s) - failed_before ))" "$result"

read -r active active_id < .last-good
[[ "$active" == "$candidate" && "$active_id" == "$good_id" ]]
bot_id=$("${compose[@]}" ps -q bot)
[[ "$(docker inspect --format '{{.Image}}' "$bot_id")" == "$good_id" ]]
"${compose[@]}" exec -T bot python - < deploy/probe.py
check_grafana
[[ "$("${compose[@]}" ps -q prometheus)" == "$prometheus_id" ]]
[[ "$("${compose[@]}" ps -q grafana)" == "$grafana_id" ]]
echo 'PASS: expected image restored; bot status, both collectors and Grafana healthy; Prometheus and Grafana containers unchanged.'
