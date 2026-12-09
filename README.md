# Server Monitor

A monitoring stack for a self-hosted Linux server and its Docker workloads. Prometheus keeps a history, Grafana shows it, and a private Telegram bot answers operational questions on demand.

**Ubuntu / Docker Compose / Python / Prometheus / Grafana**

| Ask in Telegram | Get back |
| --- | --- |
| `/status` | CPU, available RAM, swap activity, disk, network, uptime, and collector health |
| `/containers` | The highest CPU and memory consumers, grouped by Compose service where labels exist |
| `/container NAME` | Current values and a one-hour comparison |
| `/disk` | Filesystems sorted by free space or inode pressure |
| `/security` | Counts of SSH and sudo events from configured Linux logs |
| `/analyze [15m\|1h\|24h]` | Measured facts, possible correlations, and an optional model explanation |
| `/grafana` | Private dashboard links when a Grafana URL is configured |

![Synthetic bot output showing host status and a collector outage](docs/media/demo-preview.png)

## Architecture

```mermaid
flowchart LR
    subgraph Host["Linux host"]
        direction TB
        Node["Node Exporter"]
        Containers["cAdvisor"]
        Journal["Selected auth logs"]
        Prom["Prometheus"]
        Grafana["Grafana"]
        Bot["Python bot"]

        Prom -->|"Scrapes host metrics"| Node
        Prom -->|"Scrapes container metrics"| Containers
        Grafana -->|"Queries history"| Prom
        Bot -->|"Queries known PromQL"| Prom
        Bot -->|"Read-only log access"| Journal
    end

    Client["Telegram private chat"]
    Model["Optional LLM API"]
    Bot <-->|"Outbound long polling and replies"| Client
    Bot -->|"Aggregates and aliases only"| Model
```

Prometheus scrapes every 30 seconds and keeps seven days of history by default. Grafana provisions **Linux Host Overview** and **Docker Containers Overview** from the repository. The bot has no inbound port or Docker socket. Configured owners can query it in private chats.

## Staging deployment and rollback

A separate Debian VM runs a release drill: package the bot image, deploy it, reject a broken release, and restore the last known-good image. The drill checks the bot against the real monitoring stack in the VM. [Case study and runbook](docs/staging-deploy.md).

## Demo without a server

Requires Python 3.11 or later. The demo runs the real command handlers against a local fixture and uses no Telegram token, Docker daemon or LLM key.

```bash
python3 bot/demo.py
python3 -m unittest discover -s bot/tests -t bot -v
```

The demo shows a healthy system, analyses a synthetic CPU spike, and then simulates an exporter outage. See the [failure case and sample output](docs/collector-outage.md).

## Deploy on Linux

```bash
cp .env.example .env
# Set a unique GRAFANA_ADMIN_PASSWORD in .env.
# Set TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHAT_IDS to enable Telegram.
docker compose up -d --build
docker compose exec bot python -m app.cli status
```

The CLI remains available without a Telegram token. LLM access is optional. See the [operator runbook](docs/runbook.md) for access, permissions and validation.

## Security and CI

- Only configured numeric user IDs can issue commands in their own private Telegram chat.
- Prometheus and the exporters bind to loopback. Grafana defaults to loopback and can be bound to a private Tailscale address.
- The bot runs as a non-root user with a read-only root filesystem. cAdvisor has separate host mounts, including access to the Docker socket.
- Telegram security reports contain event counts and the last successful login time. External model requests contain numeric summaries and container aliases. Linux event counts are opt-in.
- The [CI workflow](.github/workflows/checks.yml) runs tests, validates Compose, scans Git history with Gitleaks, builds the bot image and blocks on fixable high or critical Trivy findings.

The monitoring stack was observed running on its Linux host. The portfolio copy's demo, unit tests and Compose configuration can be checked locally. The CI workflow runs when the repository is pushed to GitHub.
