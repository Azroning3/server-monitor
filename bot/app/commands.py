"""Разбор команды и выбор обработчика. Используется и Telegram-циклом, и CLI."""
from __future__ import annotations

from . import analyze, collect, security
from .config import Config
from .prom import Prom, PromError

HELP = """<b>Команды</b>
/status — сводка по серверу, контейнерам и источникам метрик
/containers — до пяти контейнеров с наибольшим CPU и RAM
/container &lt;имя&gt; — показатели контейнера и изменения за час
/disk — диски с минимальным запасом места или inode
/security — события из разрешённых журналов Linux
/analyze [15m|1h|24h] — анализ метрик и событий (по умолчанию 1h)
/grafana — ссылки на дашборды

Бот только читает метрики и журналы: ничего не перезапускает и не меняет."""


def handle(text: str, cfg: Config, prom: Prom | None = None) -> str:
    prom = prom or Prom(cfg.prom_url)
    parts = text.strip().split()
    if not parts:
        return HELP
    cmd = parts[0].lstrip("/").split("@")[0].lower()
    arg = parts[1] if len(parts) > 1 else ""
    try:
        if cmd == "status":
            return collect.status(prom, cfg)
        if cmd == "containers":
            return collect.containers_cmd(prom, cfg)
        if cmd == "container":
            return collect.container_cmd(prom, cfg, arg)
        if cmd == "disk":
            return collect.disk_cmd(prom, cfg)
        if cmd == "security":
            return security.security_cmd(cfg)
        if cmd == "analyze":
            period = arg.lower() or "1h"
            if period not in analyze.PERIODS:
                return "Период: 15m, 1h или 24h. Пример: <code>/analyze 24h</code>"
            return analyze.analyze(prom, cfg, period)
        if cmd == "grafana":
            return collect.grafana_cmd(cfg)
    except PromError as ex:
        return (f"⚠️ {collect.NO_SRC}: {ex}.\n"
                "Prometheus не отвечает, поэтому о сервере и контейнерах сейчас ничего сказать нельзя.")
    return HELP
