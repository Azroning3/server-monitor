"""Поддельный Prometheus HTTP API для тестов бота без Docker.

Отвечает на /api/v1/query и /api/v1/query_range по подстрокам выражения.
Сценарий: пик CPU хоста 30 минут назад, в тот же момент контейнер mon-selftest грузит CPU;
контейнер old-app был в метриках, но сейчас пропал.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GIB = 1024 ** 3
CONTAINERS = {
    "mon-selftest": {"image": "busybox:1.36", "project": "", "service": "", "mem": 20e6, "limit": 64 * 1024 ** 2},
    "vaultwarden": {"image": "vaultwarden/server:1.32", "project": "vault", "service": "app", "mem": 180e6, "limit": 0},
    "nextcloud-db-1": {"image": "postgres:16", "project": "nextcloud", "service": "db", "mem": 900e6, "limit": 2 * GIB},
}


class State:
    def __init__(self):
        self.now = time.time()
        self.peak = self.now - 1800
        self.cadvisor_up = True
        self.node_up = True
        self.history = 7 * 86400          # сколько секунд истории «накоплено»


def _near_peak(st: State, t: float) -> bool:
    return abs(t - st.peak) <= 150


def evaluate(st: State, expr: str, t: float) -> list[tuple[dict, float]]:
    if t < st.now - st.history:
        return []
    if expr == "up":
        return [({"job": "prometheus"}, 1), ({"job": "node"}, float(st.node_up)), ({"job": "cadvisor"}, float(st.cadvisor_up))]
    if "container_" in expr:
        if not st.cadvisor_up:
            return []
        if "max_over_time(container_last_seen" in expr:
            return [({"name": n}, t) for n in [*CONTAINERS, "old-app"]]
        out = []
        for n, c in CONTAINERS.items():
            lab = {"name": n}
            if "container_last_seen" in expr:
                lab.update(image=c["image"], container_label_com_docker_compose_project=c["project"],
                           container_label_com_docker_compose_service=c["service"])
                v = t
            elif "container_cpu_usage_seconds_total" in expr:
                v = (95.0 if _near_peak(st, t) else 30.0) if n == "mon-selftest" else 2.0
            elif "container_memory_working_set_bytes" in expr:
                v = c["mem"]
            elif "container_spec_memory_limit_bytes" in expr:
                v = c["limit"]
            elif "container_network" in expr:
                if n == "mon-selftest":
                    continue
                v = 1500.0
            elif "container_fs_" in expr:
                v = 4096.0
            elif "container_start_time_seconds" in expr:
                v = 1.0 if n == "mon-selftest" else 0.0
            else:
                continue
            out.append((lab, v))
        if "old-app" not in CONTAINERS and "container_memory_working_set_bytes" in expr and t < st.now - 2400:
            out.append(({"name": "old-app"}, 50e6))
        return out
    if not st.node_up:
        return []
    table = [
        ('node_cpu_seconds_total{mode="idle"}', 85.0 if _near_peak(st, t) else 12.0),
        ("count(count by (cpu)", 8.0),
        ("node_load15", 0.4), ("node_load5", 0.6), ("node_load1", 3.5 if _near_peak(st, t) else 0.5),
        ("100 * node_memory_MemAvailable_bytes", 93.0),
        ("node_memory_MemAvailable_bytes", 28 * GIB), ("node_memory_MemTotal_bytes", 30 * GIB),
        ("node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes", 0.0), ("node_memory_SwapTotal_bytes", 4 * GIB),
        ("node_vmstat_pswp", 0.0), ("node_boot_time_seconds", 3 * 86400 + 4 * 3600),
        ("node_disk_read_bytes_total", 20e3), ("node_disk_written_bytes_total", 300e3),
        ("node_network_receive_bytes_total", 50e3), ("node_network_transmit_bytes_total", 12e3),
    ]
    for key, v in table:
        if key in expr:
            return [({}, v)]
    fs = {"/": (190 * GIB, 233 * GIB, 14e6, 15e6), "/mnt/data": (40 * GIB, 900 * GIB, 100.0, 60e6)}
    for key, idx in (("node_filesystem_avail_bytes", 0), ("node_filesystem_size_bytes", 1),
                     ("node_filesystem_files_free", 2), ("node_filesystem_files", 3)):
        if key in expr:
            return [({"mountpoint": mp}, vals[idx]) for mp, vals in fs.items()]
    return []


def serve(state: State) -> tuple[ThreadingHTTPServer, str]:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            p = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
            expr = p["query"][0]
            if self.path.endswith("/query_range"):
                start, end, step = float(p["start"][0]), float(p["end"][0]), int(p["step"][0])
                series: dict[str, dict] = {}
                t = start
                while t <= end:
                    for lab, v in evaluate(state, expr, t):
                        s = series.setdefault(json.dumps(lab, sort_keys=True), {"metric": lab, "values": []})
                        s["values"].append([t, str(v)])
                    t += step
                result = list(series.values())
            else:
                result = [{"metric": lab, "value": [state.now, str(v)]} for lab, v in evaluate(state, expr, state.now)]
            body = json.dumps({"status": "success", "data": {"result": result}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":  # ручной запуск: python -m tests.fake_prom [cadvisor-down]
    import sys
    st = State()
    st.cadvisor_up = "cadvisor-down" not in sys.argv
    srv, url = serve(st)
    print(url, flush=True)
    threading.Event().wait()
