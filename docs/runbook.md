# Operator runbook

[Back to Server Monitor](../README.md)

## Local and private access

The Compose file uses host networking. Node Exporter, cAdvisor and Prometheus bind to loopback. Grafana also defaults to loopback. From a workstation, open a tunnel and visit `http://127.0.0.1:3000`.

```bash
ssh -N -L 3000:127.0.0.1:3000 user@server
```

For Tailscale access, set `GRAFANA_BIND_ADDR` to the server's own Tailscale address and `GRAFANA_PUBLIC_URL` to the private URL reachable by your clients. Keep Grafana authentication enabled. Use your own bind address and credentials in `.env`.

The default scrape interval is 30 seconds and storage retention is seven days. `CONTAINER_INCLUDE`, `CONTAINER_EXCLUDE`, `MOUNT_INCLUDE` and `MOUNT_EXCLUDE` filter the bot's responses. Grafana has its own selectors.

## Permissions

| Component | Access |
| --- | --- |
| Node Exporter | Host PID namespace and a read-only host filesystem mount for metrics |
| cAdvisor | Host filesystem and cgroup mounts. Its `/var/run` mount includes the Docker socket, which is privileged access even with a read-only bind mount. |
| Telegram bot | User 65532, no capabilities, no Docker socket, and a read-only log mount. File names are restricted by `ALLOWED_LOGS`. |
| Grafana | Its own data volume plus read-only dashboard and datasource provisioning |

Only enable `CADVISOR_PRIVILEGED` if you have tested and documented a specific compatibility need. `LOG_GID` must correspond to a group that can read your configured authentication logs. On a host without the expected log files, `/security` reports the missing source. This build reads configured files, not the journal API directly.

`LLM_SEND_SECURITY=false` is the default. Enabling it permits aggregate event counts in the model request. The Telegram and cloud model channels are separate, and neither is needed to reproduce the fixture demo.

## Checks

```bash
docker compose ps
curl -fsS http://127.0.0.1:9090/-/ready
docker compose exec bot python -m app.cli status
docker compose exec -e ANTHROPIC_API_KEY= bot python -m app.cli analyze 15m
```

Use `./scripts/verify.sh` only on an isolated test deployment. It creates a load-generating test container and temporarily stops the cAdvisor service in the Compose project. Keep the configured Grafana password out of shell history.

## Backup and recovery

Store a protected copy of the configuration separately from the public repository. Grafana and Prometheus keep state in named volumes. Schedule and test backups according to which dashboard changes and metrics history you need to preserve.
