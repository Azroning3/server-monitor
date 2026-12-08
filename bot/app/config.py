"""Настройки бота из переменных окружения."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

_DUR = re.compile(r"^(\d+)(s|m|h|d)$")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}
# Допустимые символы в элементах списков включения/исключения: они попадают в PromQL.
_SAFE_ITEM = re.compile(r"^[A-Za-z0-9_.\-/*]+$")


def parse_duration(text: str, default: int) -> int:
    m = _DUR.match((text or "").strip())
    return int(m.group(1)) * _UNIT[m.group(2)] if m else default


def parse_list(text: str) -> list[str]:
    items = [x.strip() for x in (text or "").split(",") if x.strip()]
    bad = [x for x in items if not _SAFE_ITEM.match(x)]
    if bad:
        raise ValueError(f"недопустимые символы в списке: {bad}")
    return items


def list_to_regex(items: list[str]) -> str:
    """['/', '/mnt/*'] -> регулярное выражение для PromQL-строки в двойных кавычках."""
    return "|".join(x.replace(".", "\\\\.").replace("*", ".*") for x in items)


@dataclass
class Config:
    prom_url: str = "http://127.0.0.1:9090"
    scrape_interval: int = 30
    token: str = ""
    allowed_chats: set[int] = field(default_factory=set)
    container_include: list[str] = field(default_factory=list)
    container_exclude: list[str] = field(default_factory=list)
    mount_include: list[str] = field(default_factory=list)
    mount_exclude: list[str] = field(default_factory=list)
    log_dir: str = "/host-logs"
    allowed_logs: list[str] = field(default_factory=lambda: ["auth.log"])
    llm_key: str = ""
    llm_model: str = "claude-opus-5-5"
    llm_send_security: bool = False
    grafana_url: str = ""
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))

    @property
    def rate_window(self) -> int:
        """Окно для rate(): не меньше четырёх интервалов сбора."""
        return max(4 * self.scrape_interval, 60)

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Config":
        e = os.environ if env is None else env
        try:
            tz = ZoneInfo(e.get("TZ") or "UTC")
        except Exception:
            tz = ZoneInfo("UTC")
        chats = {int(x) for x in re.split(r"[,\s]+", e.get("TELEGRAM_ALLOWED_CHAT_IDS", "")) if x.isascii() and x.isdecimal() and int(x) > 0}
        logs = [x for x in parse_list(e.get("ALLOWED_LOGS", "auth.log")) if "/" not in x and "*" not in x and ".." not in x]
        return cls(
            prom_url=(e.get("PROMETHEUS_URL") or "http://127.0.0.1:9090").rstrip("/"),
            scrape_interval=parse_duration(e.get("SCRAPE_INTERVAL", ""), 30),
            token=e.get("TELEGRAM_BOT_TOKEN", "").strip(),
            allowed_chats=chats,
            container_include=parse_list(e.get("CONTAINER_INCLUDE", "")),
            container_exclude=parse_list(e.get("CONTAINER_EXCLUDE", "")),
            mount_include=parse_list(e.get("MOUNT_INCLUDE", "")),
            mount_exclude=parse_list(e.get("MOUNT_EXCLUDE", "")),
            log_dir=e.get("LOG_DIR", "/host-logs"),
            allowed_logs=logs,
            llm_key=e.get("ANTHROPIC_API_KEY", "").strip(),
            llm_model=e.get("LLM_MODEL") or "claude-opus-5-5",
            llm_send_security=(e.get("LLM_SEND_SECURITY", "false").strip().lower() == "true"),
            grafana_url=e.get("GRAFANA_PUBLIC_URL", "").strip().rstrip("/"),
            tz=tz,
        )
