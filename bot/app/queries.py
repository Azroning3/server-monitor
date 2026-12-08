"""Все PromQL-запросы бота собраны здесь. Пользовательский ввод в них не попадает:
имя контейнера из /container сверяется со списком имён, полученным из Prometheus."""
from __future__ import annotations

from .config import Config, list_to_regex

NET_DEV = 'device!~"lo|veth.*|docker.*|br-.*|tailscale.*|virbr.*"'
DISK_DEV = 'device!~"loop.*|ram.*|zram.*|dm-.*|sr.*"'
FS_TYPES = 'fstype!~"tmpfs|devtmpfs|overlay|squashfs|ramfs|nsfs|iso9660|efivarfs|autofs|fuse.*"'
JOBS = {"node": "node-exporter (хост)", "cadvisor": "cAdvisor (контейнеры)", "prometheus": "Prometheus"}


class Q:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        # name!="" оставляет только контейнеры Docker и отсекает системные cgroups.
        c = ['name!=""']
        if cfg.container_include:
            c.append(f'name=~"{list_to_regex(cfg.container_include)}"')
        if cfg.container_exclude:
            c.append(f'name!~"{list_to_regex(cfg.container_exclude)}"')
        self.c = ",".join(c)
        f = [FS_TYPES]
        if cfg.mount_include:
            f.append(f'mountpoint=~"{list_to_regex(cfg.mount_include)}"')
        if cfg.mount_exclude:
            f.append(f'mountpoint!~"{list_to_regex(cfg.mount_exclude)}"')
        self.f = ",".join(f)

    def w(self, step: int = 0) -> str:
        return f"{max(self.cfg.rate_window, step)}s"

    # --- хост ---
    def cpu(self, step=0): return f'100 * (1 - avg(rate(node_cpu_seconds_total{{mode="idle"}}[{self.w(step)}])))'
    cores = "count(count by (cpu) (node_cpu_seconds_total))"
    load = ("node_load1", "node_load5", "node_load15")
    mem_avail = "node_memory_MemAvailable_bytes"
    mem_total = "node_memory_MemTotal_bytes"
    mem_avail_pct = "100 * node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes"
    swap_total = "node_memory_SwapTotal_bytes"
    swap_used = "node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes"
    uptime = "time() - node_boot_time_seconds"
    up = "up"
    def swap_in(self, step=0): return f"rate(node_vmstat_pswpin[{self.w(step)}])"
    def swap_out(self, step=0): return f"rate(node_vmstat_pswpout[{self.w(step)}])"
    def disk_read(self, step=0): return f"sum(rate(node_disk_read_bytes_total{{{DISK_DEV}}}[{self.w(step)}]))"
    def disk_write(self, step=0): return f"sum(rate(node_disk_written_bytes_total{{{DISK_DEV}}}[{self.w(step)}]))"
    def net_rx(self, step=0): return f"sum(rate(node_network_receive_bytes_total{{{NET_DEV}}}[{self.w(step)}]))"
    def net_tx(self, step=0): return f"sum(rate(node_network_transmit_bytes_total{{{NET_DEV}}}[{self.w(step)}]))"

    # --- файловые системы ---
    def fs_avail(self): return f"max by (mountpoint) (node_filesystem_avail_bytes{{{self.f}}})"
    def fs_size(self): return f"max by (mountpoint) (node_filesystem_size_bytes{{{self.f}}})"
    def fs_inodes_free(self): return f"max by (mountpoint) (node_filesystem_files_free{{{self.f}}})"
    def fs_inodes(self): return f"max by (mountpoint) (node_filesystem_files{{{self.f}}})"

    # --- контейнеры ---
    def c_meta(self):
        return ("max by (name, image, container_label_com_docker_compose_project, "
                f"container_label_com_docker_compose_service) (container_last_seen{{{self.c}}})")
    def c_seen(self, period="1h"): return f"max by (name) (max_over_time(container_last_seen{{{self.c}}}[{period}]))"
    def c_cpu(self, step=0): return f"100 * sum by (name) (rate(container_cpu_usage_seconds_total{{{self.c}}}[{self.w(step)}]))"
    def c_mem(self): return f"sum by (name) (container_memory_working_set_bytes{{{self.c}}})"
    def c_mem_limit(self): return f"sum by (name) (container_spec_memory_limit_bytes{{{self.c}}})"
    def c_net_rx(self, step=0): return f"sum by (name) (rate(container_network_receive_bytes_total{{{self.c}}}[{self.w(step)}]))"
    def c_net_tx(self, step=0): return f"sum by (name) (rate(container_network_transmit_bytes_total{{{self.c}}}[{self.w(step)}]))"
    def c_io_r(self, step=0): return f"sum by (name) (rate(container_fs_reads_bytes_total{{{self.c}}}[{self.w(step)}]))"
    def c_io_w(self, step=0): return f"sum by (name) (rate(container_fs_writes_bytes_total{{{self.c}}}[{self.w(step)}]))"
    def c_starts(self, period="1h"): return f"sum by (name) (changes(container_start_time_seconds{{{self.c}}}[{period}]))"
