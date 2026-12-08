"""Сбор текущих показателей и тексты ответов на /status, /containers, /container, /disk, /grafana."""
from __future__ import annotations

import re
import time
from datetime import datetime
from html import escape as e

from .config import Config
from .prom import Prom
from .queries import JOBS, Q

NO_SRC = "источник данных недоступен"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")


# ---------- форматирование ----------
def fb(v: float | None) -> str:
    if v is None:
        return "н/д"
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if abs(v) < 1024 or unit == "ТиБ":
            return f"{v:.0f} {unit}" if unit == "Б" else f"{v:.1f} {unit}"
        v /= 1024
    return "н/д"


def fr(v: float | None) -> str:
    return "н/д" if v is None else fb(v) + "/с"


def fp(v: float | None, digits: int = 1) -> str:
    return "н/д" if v is None else f"{v:.{digits}f}%"


def fdur(sec: float | None) -> str:
    if sec is None:
        return "н/д"
    sec = int(sec)
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    return f"{d}д {h}ч" if d else (f"{h}ч {m}м" if h else f"{m}м")


def ftime(ts: float, cfg: Config, with_date: bool = False) -> str:
    return datetime.fromtimestamp(ts, cfg.tz).strftime("%d.%m %H:%M" if with_date else "%H:%M")


# ---------- чтение ----------
def scalar(prom: Prom, expr: str) -> float | None:
    r = prom.query(expr)
    return r[0][1] if r else None


def by(prom: Prom, expr: str, label: str = "name") -> dict[str, float]:
    return {m.get(label, ""): v for m, v in prom.query(expr)}


def sources(prom: Prom) -> dict[str, bool | None]:
    """Состояние источников по метрике up: True/False, None — цель не найдена."""
    state: dict[str, bool | None] = {j: None for j in JOBS}
    for m, v in prom.query(Q.up):
        if m.get("job") in state:
            state[m["job"]] = v == 1
    return state


def sources_text(src: dict[str, bool | None]) -> str:
    lines = ["<b>Источники метрик</b>"]
    for job, title in JOBS.items():
        s = src.get(job)
        mark = "✅ доступен" if s else ("❌ недоступен" if s is False else "❔ не найден в Prometheus")
        lines.append(f"{title}: {mark}")
    return "\n".join(lines)


def containers(prom: Prom, q: Q) -> dict[str, dict]:
    """Текущие показатели по контейнерам, у которых есть свежие метрики."""
    out: dict[str, dict] = {}
    for m, _ in prom.query(q.c_meta()):
        out[m.get("name", "")] = {
            "image": m.get("image", ""),
            "project": m.get("container_label_com_docker_compose_project", ""),
            "service": m.get("container_label_com_docker_compose_service", ""),
        }
    for key, expr in (("cpu", q.c_cpu()), ("mem", q.c_mem()), ("limit", q.c_mem_limit()), ("rx", q.c_net_rx()),
                      ("tx", q.c_net_tx()), ("io_r", q.c_io_r()), ("io_w", q.c_io_w())):
        for name, v in by(prom, expr).items():
            if name in out:
                out[name][key] = v
    for c in out.values():
        lim = c.get("limit")
        # Лимит 0 или больше памяти хоста означает «не задан».
        c["mem_pct"] = 100 * c["mem"] / lim if c.get("mem") is not None and lim and lim < 2 ** 60 else None
    return out


def missing_containers(prom: Prom, q: Q, current: set[str]) -> list[str]:
    """Контейнеры, которые были в метриках за последний час, а сейчас метрик нет."""
    return sorted(set(by(prom, q.c_seen("1h"))) - current)


def label(name: str, c: dict) -> str:
    if c.get("service"):
        return f"{e(name)} <i>({e(c['project'])}/{e(c['service'])})</i>"
    return e(name)


# ---------- команды ----------
def status(prom: Prom, cfg: Config) -> str:
    q = Q(cfg)
    src = sources(prom)
    out = []
    if src["node"]:
        cores = scalar(prom, q.cores)
        l1, l5, l15 = (scalar(prom, x) for x in q.load)
        avail, total = scalar(prom, q.mem_avail), scalar(prom, q.mem_total)
        sw_used, sw_total = scalar(prom, q.swap_used), scalar(prom, q.swap_total)
        out += [
            f"<b>Сервер</b> · uptime {fdur(scalar(prom, q.uptime))}",
            f"CPU: {fp(scalar(prom, q.cpu()))} · load {_f(l1)} / {_f(l5)} / {_f(l15)} · ядер: {_f(cores, 0)}",
            f"RAM: доступно {fb(avail)} из {fb(total)}" + (f" ({fp(100 * avail / total, 0)})" if avail is not None and total else ""),
            f"Swap: занято {fb(sw_used)} из {fb(sw_total)} · in {_f(scalar(prom, q.swap_in()))} / out {_f(scalar(prom, q.swap_out()))} стр/с",
            f"Диск I/O: чтение {fr(scalar(prom, q.disk_read()))}, запись {fr(scalar(prom, q.disk_write()))}",
            f"Сеть: ↓ {fr(scalar(prom, q.net_rx()))}, ↑ {fr(scalar(prom, q.net_tx()))}",
        ]
        rows = disk_rows(prom, q)
        if rows:
            w = rows[0]
            out.append(f"Диски: меньше всего запаса на {e(w['mount'])} — свободно {fp(w['free_pct'], 0)} места"
                       + (f", {fp(w['inode_pct'], 0)} inode" if w["inode_pct"] is not None else ""))
    else:
        out.append(f"<b>Сервер</b>: {NO_SRC} (node-exporter)")
    out.append("")
    if src["cadvisor"]:
        cs = containers(prom, q)
        out.append(f"<b>Контейнеры</b>: {len(cs)} с метриками")
        projects = sorted({c["project"] for c in cs.values() if c["project"]})
        if projects:
            out.append("Проекты Compose: " + ", ".join(e(p) for p in projects))
        top_cpu = max(cs.items(), key=lambda kv: kv[1].get("cpu", -1), default=None)
        top_mem = max(cs.items(), key=lambda kv: kv[1].get("mem", -1), default=None)
        if top_cpu and top_cpu[1].get("cpu") is not None:
            out.append(f"Больше всего CPU: {e(top_cpu[0])} — {fp(top_cpu[1]['cpu'])} одного ядра")
        if top_mem and top_mem[1].get("mem") is not None:
            out.append(f"Больше всего RAM: {e(top_mem[0])} — {fb(top_mem[1]['mem'])}")
        gone = missing_containers(prom, q, set(cs))
        if gone:
            out.append(f"⚠️ Нет свежих метрик ({NO_SRC}): " + ", ".join(e(x) for x in gone)
                       + ". Остановлены ли они, по метрикам подтвердить нельзя.")
    else:
        out.append(f"<b>Контейнеры</b>: {NO_SRC} (cAdvisor)")
    out += ["", sources_text(src)]
    return "\n".join(out)


def _f(v: float | None, digits: int = 2) -> str:
    return "н/д" if v is None else f"{v:.{digits}f}"


def containers_cmd(prom: Prom, cfg: Config) -> str:
    q = Q(cfg)
    src = sources(prom)
    if not src["cadvisor"]:
        return (f"<b>Контейнеры</b>: {NO_SRC} — cAdvisor не отвечает Prometheus. "
                "Это не значит, что контейнеры остановлены.\n\n" + sources_text(src))
    cs = containers(prom, q)
    if not cs:
        return "<b>Контейнеры</b>: cAdvisor доступен, но метрик контейнеров нет (или все отфильтрованы списками)."

    def block(title, key, fmt):
        rows = sorted((kv for kv in cs.items() if kv[1].get(key) is not None), key=lambda kv: -kv[1][key])[:5]
        lines = [f"<b>{title}</b>"]
        for i, (name, c) in enumerate(rows, 1):
            lines.append(f"{i}. {label(name, c)} — {fmt(c)}")
        return lines if rows else [f"<b>{title}</b>", "данных пока нет"]

    def mem_fmt(c):
        return fb(c["mem"]) + (f" ({fp(c['mem_pct'], 0)} лимита)" if c["mem_pct"] is not None else " (лимит не задан)")

    out = block("Топ по CPU (100% = одно ядро)", "cpu", lambda c: fp(c["cpu"]))
    out += [""] + block("Топ по RAM", "mem", mem_fmt)
    out += ["", f"Всего контейнеров с метриками: {len(cs)}"]
    gone = missing_containers(prom, q, set(cs))
    if gone:
        out.append(f"⚠️ Нет свежих метрик ({NO_SRC}): " + ", ".join(e(x) for x in gone))
    return "\n".join(out)


def container_cmd(prom: Prom, cfg: Config, name: str) -> str:
    q = Q(cfg)
    name = name.strip()
    if not name:
        return "Укажите имя: <code>/container имя</code>"
    if not _NAME.match(name):
        return "Недопустимое имя контейнера."
    src = sources(prom)
    if not src["cadvisor"]:
        return f"<b>{e(name)}</b>: {NO_SRC} — cAdvisor не отвечает Prometheus.\n\n" + sources_text(src)
    cs = containers(prom, q)
    known = set(cs) | set(by(prom, q.c_seen("1h")))
    if name not in known:
        near = [n for n in sorted(known) if name.lower() in n.lower()][:5]
        return f"Контейнер <b>{e(name)}</b> не найден в метриках за последний час." + (
            "\nПохожие: " + ", ".join(e(n) for n in near) if near else "")
    now = time.time()
    step = max(cfg.scrape_interval, 60)

    def hour(expr_fn):
        for m, pts in prom.range(expr_fn(step) if callable(expr_fn) else expr_fn, now - 3600, now, step):
            if m.get("name") == name:
                return [v for _, v in pts]
        return []

    def line(title, cur, hist, fmt):
        if not hist:
            return f"{title}: {fmt(cur)}"
        return f"{title}: {fmt(cur)} · час назад {fmt(hist[0])} · среднее {fmt(sum(hist) / len(hist))} · макс. {fmt(max(hist))}"

    if name not in cs:
        return (f"<b>{e(name)}</b>: свежих метрик нет — {NO_SRC}. Контейнер был в метриках в течение последнего часа; "
                "остановлен ли он, по метрикам подтвердить нельзя.")
    c = cs[name]
    out = [f"<b>{label(name, c)}</b>", f"Образ: <code>{e(c['image'])}</code>",
           line("CPU", c.get("cpu"), hour(q.c_cpu), fp),
           line("RAM", c.get("mem"), hour(q.c_mem()), fb),
           "RAM к лимиту: " + (fp(c["mem_pct"], 0) + f" от {fb(c.get('limit'))}" if c["mem_pct"] is not None else "лимит не задан"),
           line("Сеть ↓", c.get("rx"), hour(q.c_net_rx), fr),
           line("Сеть ↑", c.get("tx"), hour(q.c_net_tx), fr),
           line("Диск чтение", c.get("io_r"), hour(q.c_io_r), fr),
           line("Диск запись", c.get("io_w"), hour(q.c_io_w), fr)]
    if c.get("rx") is None:
        out.append("Сетевых счётчиков нет (так бывает у контейнеров в сети хоста).")
    starts = by(prom, q.c_starts("1h")).get(name)
    if starts:
        out.append(f"За час время старта менялось {starts:.0f} раз(а) — контейнер пересоздавался или перезапускался.")
    out.append("Состояние, healthcheck и счётчик перезапусков: источника этих данных нет "
               "(cAdvisor их не отдаёт, доступа к Docker у бота нет).")
    return "\n".join(out)


def disk_rows(prom: Prom, q: Q) -> list[dict]:
    avail, size = by(prom, q.fs_avail(), "mountpoint"), by(prom, q.fs_size(), "mountpoint")
    ifree, itotal = by(prom, q.fs_inodes_free(), "mountpoint"), by(prom, q.fs_inodes(), "mountpoint")
    rows = []
    for mp, total in size.items():
        if not total or mp not in avail:
            continue
        ip = 100 * ifree[mp] / itotal[mp] if itotal.get(mp) and mp in ifree else None
        rows.append({"mount": mp, "avail": avail[mp], "size": total, "free_pct": 100 * avail[mp] / total, "inode_pct": ip})
    rows.sort(key=lambda r: min(r["free_pct"], r["inode_pct"] if r["inode_pct"] is not None else 100))
    return rows


def disk_cmd(prom: Prom, cfg: Config) -> str:
    q = Q(cfg)
    src = sources(prom)
    if not src["node"]:
        return f"<b>Диски</b>: {NO_SRC} (node-exporter).\n\n" + sources_text(src)
    rows = disk_rows(prom, q)
    if not rows:
        return "<b>Диски</b>: подходящих точек монтирования нет (проверьте MOUNT_INCLUDE / MOUNT_EXCLUDE)."
    out = ["<b>Диски — от меньшего запаса к большему</b>"]
    for r in rows[:8]:
        flag = "🔴" if min(r["free_pct"], r["inode_pct"] or 100) < 10 else ("🟡" if min(r["free_pct"], r["inode_pct"] or 100) < 20 else "🟢")
        out.append(f"{flag} <code>{e(r['mount'])}</code> — свободно {fb(r['avail'])} из {fb(r['size'])} ({fp(r['free_pct'], 0)})"
                   + (f", inode свободно {fp(r['inode_pct'], 0)}" if r["inode_pct"] is not None else ", inode: н/д"))
    if len(rows) > 8:
        out.append(f"…и ещё {len(rows) - 8}")
    return "\n".join(out)


def grafana_cmd(cfg: Config) -> str:
    if not cfg.grafana_url:
        return "Ссылки на Grafana не настроены (переменная GRAFANA_PUBLIC_URL пуста)."
    u = e(cfg.grafana_url)
    return ("<b>Grafana</b> (доступна только локально или через Tailscale)\n"
            f"Linux Host Overview: {u}/d/linux-host\n"
            f"Docker Containers Overview: {u}/d/docker-containers")
