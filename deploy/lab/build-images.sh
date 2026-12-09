#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ! "$1" =~ ^[a-f0-9]{40}$ ]]; then
  echo "Usage: $0 GIT_COMMIT OUTPUT_DIRECTORY" >&2
  exit 64
fi
revision=$1
destination=$(realpath -m "$2")
cd "$(dirname "$0")/../.."
mkdir -p "$destination"

baseline=server-monitor-lab:baseline-$revision
candidate=server-monitor-lab:release-$revision
broken=server-monitor-lab:broken-$revision
docker build --pull --label "org.opencontainers.image.revision=$revision" -t "$candidate" bot
docker build --build-arg "BASE=$candidate" -t "$baseline" - <<'DOCKERFILE'
ARG BASE
FROM ${BASE}
LABEL io.server-monitor.lab.variant="baseline"
DOCKERFILE
docker build --build-arg "BASE=$candidate" -t "$broken" - <<'DOCKERFILE'
ARG BASE
FROM ${BASE}
LABEL io.server-monitor.lab.variant="broken"
CMD ["python", "-c", "raise SystemExit('intentional lab startup failure')"]
DOCKERFILE
docker image save "$baseline" "$candidate" "$broken" | gzip -1 > "$destination/images.tar.gz"
(
  cd "$destination"
  sha256sum images.tar.gz > images.sha256
)
