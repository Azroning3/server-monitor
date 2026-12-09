# Server Monitor · staging deployment and rollback

This lab exercises delivery of the Server Monitor bot on a fresh Debian VM. The VM runs the regular Compose stack. The release changes the **bot image only**. Prometheus, cAdvisor, Node Exporter, Grafana and their data volumes are outside the rollback scope.

```mermaid
flowchart LR
    C["Commit"] --> T["Unit tests and Compose validation"]
    T --> B["Build images and publish release bundle"]
    B --> V["Disposable Debian VM"]
    P["Ansible: Docker and lab configuration"] --> V
    V --> H{"Bot status and collectors healthy?"}
    H -->|Yes| G["Record last known-good image"]
    H -->|No| R["Restore and verify last known-good image"]
```

## Release and rollback

[GitHub Actions](../.github/workflows/staging-deploy.yml) builds the bot once, packages the image and the two drill variants into a workflow artifact, and records a SHA-256 checksum. The release tag includes the Git commit SHA. The deployment job retrieves that artifact without rebuilding the bot on the target. It boots a new Debian 13 guest in QEMU and provisions it with Ansible.

The VM has a separate Docker daemon. SSH is forwarded to an ephemeral port on the runner's loopback interface with a per-VM key and a pinned host key. No repository or production credentials are needed. Grafana and the exporters listen on guest loopback. The configuration leaves Telegram and the optional model API disabled.

[deploy.sh](../deploy/deploy.sh) takes an exclusive lock and records the exact image ID only after the candidate starts and the readiness check passes. The check runs the bot's status handler and verifies that Prometheus has successful samples from both Node Exporter and cAdvisor. If the candidate fails, the script restarts the previous known-good image and runs the same checks on it. The command returns a failure even when recovery succeeds.

| Exit | Outcome |
| --- | --- |
| `0` | The candidate passed readiness and was recorded as known good. |
| `10` | The candidate failed, and rollback passed readiness. |
| `11` | Rollback or removal of a failed first deployment failed. This needs investigation. |
| `12` | There was no previous release. The script removed the failed bot container. |
| `75` | Another deployment holds the lock. |

This is an in-place update of one container. There can be a short interruption during replacement. The scope excludes production networking, database migrations and Telegram delivery. The baseline and candidate use the same application code with distinct image metadata so the drill can verify the image switch. The broken variant intentionally exits during startup.

## Observed run · 9 December 2026

[Recorded Debian 13 VM run](../deploy/evidence/debian-13-lab.log) · Docker Engine 26.1.5, Compose 2.26.1.

| Scenario | Observed outcome |
| --- | --- |
| Bootstrap | Baseline passed readiness in 18 s, including the initial collector samples. |
| Good update | The candidate with image ID `9ea76870ee29…` passed readiness and was recorded as known good. |
| Broken update | The bot exited during startup. The deployment script restored the exact candidate image, verified its readiness and returned exit `10`. The failed deployment and recovery took 44 s end to end. |
| Stack after recovery | The bot status command, Node Exporter, cAdvisor and Grafana passed. Prometheus and Grafana kept their original container IDs. |

The 44 s include deployment, readiness retries and rollback. They are the elapsed time for this run, not a measurement of production downtime.

## Reproduce

Run **Staging deploy and rollback** from the repository's Actions tab. It also runs for changes to the lab and application on pull requests and on pushes to `main`.

On an x86-64 Linux workstation, install QEMU, qemu-img, genisoimage, Ansible Core 2.20, an SSH client and Docker. Run from the repository root. The local Docker commands below build images only. The VM performs the deployment.

```bash
set -euo pipefail
state=$(mktemp -d)
trap 'deploy/lab/vm.sh stop "$state/vm"' EXIT
revision=$(git rev-parse HEAD)

deploy/lab/build-images.sh "$revision" "$state/release"
deploy/lab/vm.sh start "$state/vm"
ANSIBLE_SSH_ARGS="-F $state/vm/ssh-config" ansible-playbook \
  -i 'server-monitor-lab,' deploy/lab/provision.yml

tar -cf - compose.yaml prometheus grafana deploy |
  ssh -F "$state/vm/ssh-config" server-monitor-lab \
    'sudo tar --no-same-owner -xf - -C /opt/server-monitor-lab'
scp -F "$state/vm/ssh-config" "$state/release"/images.* server-monitor-lab:
ssh -F "$state/vm/ssh-config" server-monitor-lab \
  "sudo /opt/server-monitor-lab/deploy/lab/drill.sh '$revision' /home/lab"
```

The workflow publishes the verification log as `deployment-evidence`. The expected final line reports the restored image and healthy bot status, both collectors and Grafana. The drill also asserts that the original Prometheus and Grafana containers survive the rollback.
