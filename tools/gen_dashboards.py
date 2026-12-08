#!/usr/bin/env python3
"""Генерирует grafana/dashboards/*.json. Запуск: python3 tools/gen_dashboards.py

JSON хранится в репозитории и подхватывается Grafana через provisioning;
этот скрипт нужен только чтобы править панели не вручную.
"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
OUT = Path(__file__).resolve().parent.parent / "grafana" / "dashboards"

NET = 'device!~"lo|veth.*|docker.*|br-.*|tailscale.*|virbr.*"'
DISK = 'device!~"loop.*|ram.*|zram.*|dm-.*|sr.*"'
FS = 'fstype!~"tmpfs|devtmpfs|overlay|squashfs|ramfs|nsfs|iso9660|efivarfs|autofs|fuse.*",mountpoint=~"$mountpoint"'
C = 'name=~"$container",container_label_com_docker_compose_project=~"$project"'


class Board:
    def __init__(self):
        self.panels, self.y, self.x, self.row_h, self.pid = [], 0, 0, 0, 0

    def _place(self, w, h):
        if self.x + w > 24:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        self.pid += 1
        return pos

    def row(self, title):
        self.x, self.y, self.row_h = 0, self.y + self.row_h, 0
        self.pid += 1
        self.panels.append({"type": "row", "title": title, "id": self.pid, "collapsed": False,
                            "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}})
        self.y += 1

    def _targets(self, exprs):
        return [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i),
                 **({"instant": True} if inst else {})}
                for i, (e, l, *inst) in enumerate(exprs)]

    def ts(self, title, exprs, unit="short", w=12, h=8, stack=False, vmax=None, desc=""):
        defaults = {"unit": unit, "min": 0,
                    "custom": {"fillOpacity": 15 if stack else 8, "lineWidth": 1, "showPoints": "never",
                               "spanNulls": False,
                               "stacking": {"mode": "normal" if stack else "none"}}}
        if vmax is not None:
            defaults["max"] = vmax
        self.panels.append({
            "type": "timeseries", "title": title, "description": desc, "id": None,
            "datasource": DS, "gridPos": self._place(w, h), "targets": self._targets(exprs),
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                        "tooltip": {"mode": "multi", "sort": "desc"}}})
        self.panels[-1]["id"] = self.pid

    def stat(self, title, expr, unit="short", w=4, h=4, thresholds=None, mappings=None):
        steps = thresholds or [{"color": "green", "value": None}]
        self.panels.append({
            "type": "stat", "title": title, "id": None, "datasource": DS, "gridPos": self._place(w, h),
            "targets": self._targets([(expr, "", True)]),
            "fieldConfig": {"defaults": {"unit": unit, "mappings": mappings or [],
                                         "thresholds": {"mode": "absolute", "steps": steps}}, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "none"}})
        self.panels[-1]["id"] = self.pid

    def table(self, title, exprs, w=24, h=8, unit="short"):
        self.panels.append({
            "type": "table", "title": title, "id": None, "datasource": DS, "gridPos": self._place(w, h),
            "targets": [{**t, "format": "table"} for t in self._targets([(e, l, True) for e, l in exprs])],
            "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
            "transformations": [{"id": "organize", "options": {"excludeByName": {"Time": True}}}],
            "options": {"showHeader": True}})
        self.panels[-1]["id"] = self.pid


def var(name, label, query, multi=True):
    return {"type": "query", "name": name, "label": label, "datasource": DS,
            "query": {"query": query, "refId": "v"}, "definition": query, "refresh": 2, "sort": 1,
            "multi": multi, "includeAll": True, "allValue": ".*",
            "current": {"selected": True, "text": "All", "value": "$__all"}}


def dashboard(uid, title, panels, variables, tags):
    return {"uid": uid, "title": title, "tags": tags, "timezone": "browser", "schemaVersion": 39,
            "version": 1, "editable": False, "graphTooltip": 1, "refresh": "1m",
            "time": {"from": "now-1h", "to": "now"},
            "timepicker": {"refresh_intervals": ["30s", "1m", "5m", "15m"]},
            "templating": {"list": variables}, "annotations": {"list": []}, "panels": panels}


UP_MAP = [{"type": "value", "options": {"0": {"text": "нет данных", "color": "red"},
                                        "1": {"text": "доступен", "color": "green"}}}]
RG = [{"color": "red", "value": None}, {"color": "green", "value": 1}]
WARN = lambda a, b: [{"color": "green", "value": None}, {"color": "orange", "value": a}, {"color": "red", "value": b}]


def host():
    b = Board()
    b.row("Сводка")
    b.stat("CPU", '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval])))', "percent",
           thresholds=WARN(70, 90))
    b.stat("Логических ядер", "count(count by (cpu) (node_cpu_seconds_total))", "none", w=3)
    b.stat("RAM доступно", "node_memory_MemAvailable_bytes", "bytes")
    b.stat("Swap занято", "node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes", "bytes", w=3)
    b.stat("Uptime", "time() - node_boot_time_seconds", "s", w=4)
    b.stat("node-exporter", 'up{job="node"}', "none", w=3, thresholds=RG, mappings=UP_MAP)
    b.stat("cAdvisor", 'up{job="cadvisor"}', "none", w=3, thresholds=RG, mappings=UP_MAP)
    b.row("CPU и память")
    b.ts("Загрузка CPU по режимам",
         [('100 * sum by (mode) (rate(node_cpu_seconds_total{mode!="idle"}[$__rate_interval])) '
           '/ scalar(count(count by (cpu) (node_cpu_seconds_total)))', "{{mode}}")],
         "percent", stack=True, vmax=100)
    b.ts("Load average и число ядер",
         [("node_load1", "load 1m"), ("node_load5", "load 5m"), ("node_load15", "load 15m"),
          ("count(count by (cpu) (node_cpu_seconds_total))", "ядер")])
    b.ts("Память", [("node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes", "занято"),
                    ("node_memory_MemAvailable_bytes", "доступно"),
                    ("node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes", "swap занято")], "bytes")
    b.ts("Активность swap (страниц/с)", [("rate(node_vmstat_pswpin[$__rate_interval])", "swap-in"),
                                           ("rate(node_vmstat_pswpout[$__rate_interval])", "swap-out")], "ops")
    b.row("Диски")
    b.ts("Свободное место, %", [(f"100 * node_filesystem_avail_bytes{{{FS}}} / node_filesystem_size_bytes{{{FS}}}",
                                 "{{mountpoint}}")], "percent", vmax=100)
    b.ts("Свободные inode, %", [(f"100 * node_filesystem_files_free{{{FS}}} / (node_filesystem_files{{{FS}}} > 0)",
                                 "{{mountpoint}}")], "percent", vmax=100)
    b.ts("Дисковый I/O", [(f"sum by (device) (rate(node_disk_read_bytes_total{{{DISK}}}[$__rate_interval]))", "чтение {{device}}"),
                          (f"sum by (device) (rate(node_disk_written_bytes_total{{{DISK}}}[$__rate_interval]))", "запись {{device}}")],
         "Bps")
    b.ts("Сеть", [(f"sum by (device) (rate(node_network_receive_bytes_total{{{NET}}}[$__rate_interval]))", "↓ {{device}}"),
                  (f"sum by (device) (rate(node_network_transmit_bytes_total{{{NET}}}[$__rate_interval]))", "↑ {{device}}")],
         "Bps")
    b.row("Источники метрик")
    b.ts("Доступность источников (up)", [("up", "{{job}}")], "none", w=24, h=6, vmax=1)
    mp = var("mountpoint", "Точка монтирования",
             'label_values(node_filesystem_size_bytes{fstype!~"tmpfs|devtmpfs|overlay|squashfs|ramfs|nsfs|iso9660|efivarfs|autofs|fuse.*"}, mountpoint)')
    return dashboard("linux-host", "Linux Host Overview", b.panels, [mp], ["linux", "host"])


def docker():
    b = Board()
    b.row("Сводка")
    b.stat("Контейнеров с метриками", f"count(container_last_seen{{{C}}})", "none", w=6)
    b.stat("CPU всех выбранных", f"100 * sum(rate(container_cpu_usage_seconds_total{{{C}}}[$__rate_interval]))",
           "percent", w=6)
    b.stat("RAM всех выбранных", f"sum(container_memory_working_set_bytes{{{C}}})", "bytes", w=6)
    b.stat("cAdvisor", 'up{job="cadvisor"}', "none", w=6, thresholds=RG, mappings=UP_MAP)
    b.row("CPU и память")
    b.ts("CPU по контейнерам (100% = одно ядро)",
         [(f"100 * sum by (name) (rate(container_cpu_usage_seconds_total{{{C}}}[$__rate_interval]))", "{{name}}")], "percent")
    b.ts("Память (working set)", [(f"sum by (name) (container_memory_working_set_bytes{{{C}}})", "{{name}}")], "bytes")
    b.ts("Память относительно лимита, %",
         [(f"100 * sum by (name) (container_memory_working_set_bytes{{{C}}}) "
           f"/ (sum by (name) (container_spec_memory_limit_bytes{{{C}}}) > 0)", "{{name}}")],
         "percent", desc="Показаны только контейнеры с заданным лимитом памяти.")
    b.ts("CPU по сервисам Compose",
         [(f"100 * sum by (container_label_com_docker_compose_project, container_label_com_docker_compose_service) "
           f"(rate(container_cpu_usage_seconds_total{{{C},container_label_com_docker_compose_service!=\"\"}}[$__rate_interval]))",
           "{{container_label_com_docker_compose_project}}/{{container_label_com_docker_compose_service}}")], "percent")
    b.row("Сеть и диск")
    b.ts("Сеть: приём", [(f"sum by (name) (rate(container_network_receive_bytes_total{{{C}}}[$__rate_interval]))", "{{name}}")],
         "Bps", desc="У контейнеров в сети хоста собственных сетевых счётчиков нет.")
    b.ts("Сеть: передача", [(f"sum by (name) (rate(container_network_transmit_bytes_total{{{C}}}[$__rate_interval]))", "{{name}}")], "Bps")
    b.ts("Диск: чтение", [(f"sum by (name) (rate(container_fs_reads_bytes_total{{{C}}}[$__rate_interval]))", "{{name}}")], "Bps")
    b.ts("Диск: запись", [(f"sum by (name) (rate(container_fs_writes_bytes_total{{{C}}}[$__rate_interval]))", "{{name}}")], "Bps")
    b.row("Список")
    b.table("Контейнеры (последний раз замечен)",
            [(f"max by (name, image, container_label_com_docker_compose_project, container_label_com_docker_compose_service) "
              f"(container_last_seen{{{C}}}) * 1000", "")], unit="dateTimeFromNow")
    proj = var("project", "Проект Compose", 'label_values(container_last_seen{name!=""}, container_label_com_docker_compose_project)')
    cont = var("container", "Контейнер",
               'label_values(container_last_seen{name!="",container_label_com_docker_compose_project=~"$project"}, name)')
    return dashboard("docker-containers", "Docker Containers Overview", b.panels, [proj, cont], ["docker", "containers"])


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, d in (("linux-host-overview.json", host()), ("docker-containers-overview.json", docker())):
        (OUT / name).write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("written", name, len(d["panels"]), "panels")
