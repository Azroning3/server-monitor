"""/analyze: факты и гипотезы считаются кодом; ИИ только объясняет их простым языком."""
from __future__ import annotations

import time
from html import escape as e

from . import llm, security
from .collect import NO_SRC, fb, fp, fr, ftime, scalar, sources
from .config import Config
from .prom import Prom
from .queries import JOBS, Q

PERIODS = {"15m": 900, "1h": 3600, "24h": 86400}
NEAR = 300  # события в пределах ±5 минут считаются совпавшими по времени


def _stats(pts: list[tuple[float, float]]) -> dict | None:
    if not pts:
        return None
    vals = [v for _, v in pts]
    tmax = max(pts, key=lambda p: p[1])
    tmin = min(pts, key=lambda p: p[1])
    return {"n": len(pts), "avg": sum(vals) / len(vals), "max": tmax[1], "t_max": tmax[0],
            "min": tmin[1], "t_min": tmin[0], "last": vals[-1]}


def _at(pts: list[tuple[float, float]], t: float, tol: float) -> float | None:
    best = min(pts, key=lambda p: abs(p[0] - t), default=None)
    return best[1] if best and abs(best[0] - t) <= tol else None


def analyze(prom: Prom, cfg: Config, period_key: str = "1h", now: float | None = None) -> str:
    period = PERIODS[period_key]
    now = now or time.time()
    start = now - period
    step = max(cfg.scrape_interval, period // 120)
    expected = period // step + 1
    q = Q(cfg)
    T = lambda ts: ftime(ts, cfg, with_date=period > 3600)
    span = f"{T(start)}–{T(now)}"

    def one(expr):
        r = prom.range(expr, start, now, step)
        return r[0][1] if r else []

    def named(expr):
        return {m.get("name", ""): pts for m, pts in prom.range(expr, start, now, step)}

    facts: list[str] = []
    hyps: list[str] = []
    notes: list[str] = []
    ctx: dict = {"period": period_key, "from": T(start), "to": T(now), "host": {}, "containers": {}}

    # --- источники ---
    src = sources(prom)
    up_hist = {m.get("job"): pts for m, pts in prom.range(Q.up, start, now, step)}
    ctx["sources"] = {}
    for job, title in JOBS.items():
        pts = up_hist.get(job, [])
        down = sum(1 for _, v in pts if v == 0)
        state = "доступен" if src[job] else ("недоступен" if src[job] is False else "не найден")
        ctx["sources"][title] = {"now": state, "down_minutes": round(down * step / 60), "points": len(pts), "expected": expected}
        if not src[job]:
            notes.append(f"{title}: сейчас {state} — {NO_SRC}.")
        if down and pts:
            notes.append(f"{title}: был недоступен примерно {max(1, round(down * step / 60))} мин за период {span}.")

    # --- хост ---
    cpu = one(q.cpu(step))
    cores = scalar(prom, Q.cores) if src["node"] else None
    series = {"cpu": cpu, "load1": one("node_load1"), "mem_avail_pct": one(Q.mem_avail_pct), "mem_avail": one(Q.mem_avail),
              "swap_out": one(q.swap_out(step)), "disk_read": one(q.disk_read(step)), "disk_write": one(q.disk_write(step)),
              "net_rx": one(q.net_rx(step)), "net_tx": one(q.net_tx(step))}
    st = {k: _stats(v) for k, v in series.items()}
    c_cpu, c_mem = named(q.c_cpu(step)), named(q.c_mem())
    c_cpu_st = {n: _stats(p) for n, p in c_cpu.items()}
    container_aliases = {
        name: f"container_{index}"
        for index, name in enumerate(sorted(c_cpu.keys() | c_mem.keys()), start=1)
    }

    if st["cpu"] and st["cpu"]["n"] < max(3, expected // 2):
        notes.append(f"Данных мало: {st['cpu']['n']} точек из {expected} ожидаемых за {span} "
                     "(сбор начался недавно или прерывался). Выводы ниже — только по имеющимся точкам.")

    if st["cpu"]:
        s = st["cpu"]
        facts.append(f"CPU хоста за {span}: в среднем {fp(s['avg'])}, максимум {fp(s['max'])} в {T(s['t_max'])}"
                     + (f" (ядер: {cores:.0f})" if cores else "") + ".")
        ctx["host"]["cpu_percent"] = {"avg": round(s["avg"], 1), "max": round(s["max"], 1), "max_at": T(s["t_max"]), "cores": cores}
        if s["max"] >= 20 and s["max"] - s["avg"] >= 10:
            t = s["t_max"]
            top = max(((n, _at(p, t, step)) for n, p in c_cpu.items()), key=lambda x: x[1] or -1, default=None)
            lo, hi = T(t - NEAR), T(t + NEAR)
            if top and top[1] and top[1] >= 5:
                share = f", это около {fp(top[1] / cores, 0)} всего CPU хоста" if cores else ""
                hyps.append(f"В {T(t)} нагрузка CPU на хосте выросла до {fp(s['max'])} (среднее за период {fp(s['avg'])}). "
                            f"В тот же момент больше всех CPU потреблял контейнер {e(top[0])}: {fp(top[1])} одного ядра{share} "
                            f"(его среднее за период {fp(c_cpu_st[top[0]]['avg'])}). Проверьте его логи за {lo}–{hi}.")
            elif c_cpu:
                hyps.append(f"В {T(t)} нагрузка CPU на хосте выросла до {fp(s['max'])}, но ни один контейнер в этот момент "
                            f"не потреблял больше 5% ядра. Возможно, источник нагрузки вне контейнеров — проверьте процессы хоста за {lo}–{hi}.")
            else:
                hyps.append(f"В {T(t)} нагрузка CPU на хосте выросла до {fp(s['max'])}; метрик контейнеров за этот момент нет, "
                            "связать пик с контейнером нельзя.")
    elif src["node"] is not True:
        facts.append(f"Метрик хоста за {span} нет: {NO_SRC} (node-exporter).")

    if st["load1"]:
        s = st["load1"]
        over = f" — выше числа ядер ({cores:.0f})" if cores and s["max"] > cores else ""
        facts.append(f"Load average (1 мин): в среднем {s['avg']:.2f}, максимум {s['max']:.2f} в {T(s['t_max'])}{over}.")
        ctx["host"]["load1"] = {"avg": round(s["avg"], 2), "max": round(s["max"], 2), "max_at": T(s["t_max"])}

    if st["mem_avail_pct"]:
        s, sb = st["mem_avail_pct"], st["mem_avail"]
        facts.append(f"Доступная RAM: в среднем {fp(s['avg'], 0)}, минимум {fp(s['min'], 0)}"
                     + (f" ({fb(sb['min'])})" if sb else "") + f" в {T(s['t_min'])}.")
        ctx["host"]["mem_available_percent"] = {"avg": round(s["avg"]), "min": round(s["min"]), "min_at": T(s["t_min"])}
        if s["min"] < 20 or s["avg"] - s["min"] >= 10:
            t = s["t_min"]
            top = max(((n, _at(p, t, step)) for n, p in c_mem.items()), key=lambda x: x[1] or -1, default=None)
            if top and top[1]:
                hyps.append(f"В {T(t)} доступная RAM опустилась до {fp(s['min'], 0)} (в среднем {fp(s['avg'], 0)}). "
                            f"Больше всех памяти в этот момент занимал контейнер {e(top[0])}: {fb(top[1])}. "
                            f"Проверьте его логи за {T(t - NEAR)}–{T(t + NEAR)}.")

    if st["swap_out"] and st["swap_out"]["max"] > 0:
        s = st["swap_out"]
        facts.append(f"Swap-out: до {s['max']:.0f} страниц/с в {T(s['t_max'])} — системе не хватало оперативной памяти.")
        ctx["host"]["swap_out_pages_per_s"] = {"max": round(s["max"]), "max_at": T(s["t_max"])}
    elif st["swap_out"]:
        facts.append("Активности swap-out за период не было.")

    for key, title in (("disk_write", "Запись на диск"), ("disk_read", "Чтение с диска"), ("net_rx", "Сеть, приём"), ("net_tx", "Сеть, передача")):
        if st[key]:
            s = st[key]
            facts.append(f"{title}: в среднем {fr(s['avg'])}, максимум {fr(s['max'])} в {T(s['t_max'])}.")
            ctx["host"][key + "_bytes_per_s"] = {"avg": round(s["avg"]), "max": round(s["max"]), "max_at": T(s["t_max"])}

    # --- контейнеры ---
    if c_cpu_st:
        top = sorted(c_cpu_st.items(), key=lambda kv: -kv[1]["avg"])[:5]
        facts.append("Контейнеры с наибольшим средним CPU: "
                     + "; ".join(f"{e(n)} — {fp(s['avg'])} (макс. {fp(s['max'])} в {T(s['t_max'])})" for n, s in top) + ".")
        ctx["containers"]["top_cpu_percent_of_core"] = {container_aliases[n]: {"avg": round(s["avg"], 1), "max": round(s["max"], 1), "max_at": T(s["t_max"])} for n, s in top}
    c_mem_st = {n: _stats(p) for n, p in c_mem.items()}
    if c_mem_st:
        top = sorted(c_mem_st.items(), key=lambda kv: -kv[1]["max"])[:5]
        facts.append("Контейнеры с наибольшей RAM: " + "; ".join(f"{e(n)} — до {fb(s['max'])}" for n, s in top) + ".")
        ctx["containers"]["top_memory"] = {container_aliases[n]: fb(s["max"]) for n, s in top}
    if src["cadvisor"]:
        for n, pts in sorted(c_mem.items()):
            if pts[-1][0] < now - 3 * step:
                notes.append(f"Метрики контейнера {e(n)} пропали в {T(pts[-1][0])}: {NO_SRC}. "
                             "Остановлен ли контейнер, по метрикам подтвердить нельзя.")
            elif pts[0][0] > start + 3 * step and st["cpu"] and st["cpu"]["n"] >= expected // 2:
                notes.append(f"Метрики контейнера {e(n)} появились в {T(pts[0][0])}.")
    elif not c_mem:
        facts.append(f"Метрик контейнеров за {span} нет: {NO_SRC} (cAdvisor).")

    # --- события Linux ---
    sec = security.summarize(cfg, start, now)
    if sec.read:
        total = sum(sec.counts.values())
        facts.append(f"Журналы ({', '.join(sec.read)}): " + (
            "; ".join(f"{security.TITLES[k]} — {v}" for k, v in sec.counts.most_common()) if total else "событий за период нет") + ".")
        if st["cpu"] and st["cpu"]["max"] >= 20 and st["cpu"]["max"] - st["cpu"]["avg"] >= 10:
            t = st["cpu"]["t_max"]
            near = [k for ts, k in sec.events if abs(ts - t) <= NEAR]
            if near:
                kinds = ", ".join(sorted({security.TITLES[k] for k in near}))
                hyps.append(f"В пределах 5 минут от пика CPU ({T(t)}) в журналах есть события: {kinds} ({len(near)} шт.). "
                            "Связь не доказана — это только совпадение по времени.")
    notes += [f"Журнал {p}." for p in sec.problems]
    if cfg.llm_send_security:
        ctx["linux_events"] = {"counts": {security.TITLES[k]: v for k, v in sec.counts.items()}, "journals_available": bool(sec.read)}

    # --- сборка отчёта ---
    out = [f"<b>Анализ за {period_key}</b> ({span})", "", "<b>Факты</b>"]
    out += [f"• {f}" for f in facts] or ["• данных за период нет"]
    if hyps:
        out += ["", "<b>Гипотезы</b> (совпадения по времени, не доказанные причины)"] + [f"• {h}" for h in hyps]
    if notes:
        out += ["", "<b>Качество данных</b>"] + [f"• {n}" for n in notes]
    text, reason = llm.explain(cfg, ctx)
    if text:
        out += ["", "<b>Пояснение ИИ</b>", e(text)]
    else:
        out += ["", f"<i>Пояснение ИИ недоступно ({reason}); выше — отчёт по доступным фактам.</i>"]
    return "\n".join(out)
