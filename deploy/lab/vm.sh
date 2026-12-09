#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
  echo "Usage: $0 {start|stop} STATE_DIRECTORY" >&2
  exit 64
fi

state=$(realpath -m "$2")
image_name=debian-13-genericcloud-amd64.qcow2
image_url=https://cloud.debian.org/images/cloud/trixie/latest

case "$1" in
  start)
    umask 077
    mkdir -p "$state"
    if [[ -e "$state/qemu.pid" ]]; then
      echo 'Use a fresh state directory for each VM.' >&2
      exit 1
    fi
    base_image=${LAB_BASE_IMAGE:-"$state/$image_name"}
    if [[ -z "${LAB_BASE_IMAGE:-}" ]]; then
      curl -fsSL --retry 3 "$image_url/SHA512SUMS" -o "$state/SHA512SUMS"
      curl -fsSL --retry 3 "$image_url/$image_name" -o "$base_image"
    fi
    base_image=$(realpath "$base_image")
    checksum_file=${LAB_CHECKSUMS:-"$state/SHA512SUMS"}
    expected=$(awk -v image="$image_name" '$2 == image {print $1}' "$checksum_file")
    [[ "$expected" =~ ^[a-f0-9]{128}$ ]]
    actual=$(sha512sum "$base_image" | cut -d ' ' -f1)
    [[ "$actual" == "$expected" ]] || { echo 'Debian image checksum mismatch' >&2; exit 1; }

    ssh-keygen -q -t ed25519 -N '' -C server-monitor-lab -f "$state/client-key"
    ssh-keygen -q -t ed25519 -N '' -C server-monitor-lab-guest -f "$state/host-key"
    port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
    printf '[127.0.0.1]:%s %s\n' "$port" "$(cut -d ' ' -f1,2 "$state/host-key.pub")" > "$state/known_hosts"
    private_key=$(sed 's/^/    /' "$state/host-key")
    cat > "$state/user-data" <<CLOUD
#cloud-config
hostname: server-monitor-lab
ssh_pwauth: false
ssh_deletekeys: true
ssh_genkeytypes: []
ssh_keys:
  ed25519_private: |
$private_key
  ed25519_public: $(cat "$state/host-key.pub")
users:
  - name: lab
    shell: /bin/bash
    sudo: ['ALL=(ALL) NOPASSWD:ALL']
    lock_passwd: true
    ssh_authorized_keys:
      - $(cat "$state/client-key.pub")
CLOUD
    printf 'instance-id: server-monitor-lab\nlocal-hostname: server-monitor-lab\n' > "$state/meta-data"
    genisoimage -quiet -output "$state/seed.iso" -volid cidata -joliet -rock "$state/user-data" "$state/meta-data"
    qemu-img create -q -f qcow2 -F qcow2 -b "$base_image" "$state/guest.qcow2" 16G
    accelerator=tcg
    cpu=max
    if [[ -r /dev/kvm && -w /dev/kvm ]]; then
      accelerator=kvm
      cpu=host
    fi
    qemu-system-x86_64 -machine "q35,accel=$accelerator" -cpu "$cpu" -m 1536 -smp 2 \
      -drive "if=virtio,format=qcow2,file=$state/guest.qcow2" \
      -drive "media=cdrom,readonly=on,file=$state/seed.iso" \
      -nic "user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:$port-:22" \
      -display none -serial "file:$state/serial.log" -monitor none \
      -daemonize -pidfile "$state/qemu.pid"

    cat > "$state/ssh-config" <<SSH
Host server-monitor-lab
  HostName 127.0.0.1
  User lab
  Port $port
  IdentityFile "$state/client-key"
  IdentitiesOnly yes
  UserKnownHostsFile "$state/known_hosts"
  StrictHostKeyChecking yes
  BatchMode yes
  ConnectTimeout 4
SSH
    for ((attempt=0; attempt<90; attempt++)); do
      if ssh -q -F "$state/ssh-config" server-monitor-lab true; then
        status=0
        ssh -F "$state/ssh-config" server-monitor-lab 'cloud-init status --wait --long' || status=$?
        if (( status != 0 && status != 2 )); then
          exit "$status"
        fi
        # cloud-init exits 2 for recoverable warnings. Assert the lab identity before using it.
        ssh -F "$state/ssh-config" server-monitor-lab \
          'test "$(cat /var/lib/cloud/data/instance-id)" = server-monitor-lab && sudo -n true'
        exit 0
      fi
      sleep 2
    done
    echo "VM SSH did not start. See $state/serial.log." >&2
    exit 1
    ;;
  stop)
    if [[ -f "$state/qemu.pid" ]]; then
      pid=$(cat "$state/qemu.pid")
      if [[ "$pid" =~ ^[0-9]+$ ]] && [[ -r "/proc/$pid/cmdline" ]] &&
        tr '\0' '\n' < "/proc/$pid/cmdline" | grep -Fq -- "if=virtio,format=qcow2,file=$state/guest.qcow2"; then
        kill "$pid"
      fi
      rm -f "$state/qemu.pid"
    fi
    ;;
  *) exit 64 ;;
esac
