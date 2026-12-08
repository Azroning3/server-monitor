"""Сводка событий из разрешённых журналов Linux (/security).

Бот читает только файлы, перечисленные в ALLOWED_LOGS, внутри каталога LOG_DIR,
и только на чтение. Если у вас уже есть своя реализация сводки — замените
функцию summarize(), сохранив её сигнатуру: её же использует /analyze.
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html import escape as e

from .config import Config

MAX_BYTES = 20 * 1024 * 1024
_LEGACY = re.compile(r"^([A-Z][a-z]{2}) +(\d+) (\d\d:\d\d:\d\d) ")
_PATTERNS = [
    ("ssh_fail", re.compile(r"sshd(?:-session)?\[\d+\]: Failed \w+ for (?:invalid user )?(?P<user>\S+) from (?P<ip>\S+)")),
    ("ssh_invalid", re.compile(r"sshd(?:-session)?\[\d+\]: Invalid user (?P<user>\S*) from (?P<ip>\S+)")),
    ("ssh_ok", re.compile(r"sshd(?:-session)?\[\d+\]: Accepted (?P<method>\w+) for (?P<user>\S+) from (?P<ip>\S+)")),
    ("sudo", re.compile(r"sudo(?:\[\d+\])?: +(?P<user>\S+) : .*COMMAND=")),
    ("sudo_fail", re.compile(r"sudo(?:\[\d+\])?: .*authentication failure.*?(?:ruser=(?P<user>\S+))?")),
]
TITLES = {"ssh_fail": "неудачный вход по SSH", "ssh_invalid": "попытка входа под несуществующим пользователем",
          "ssh_ok": "успешный вход по SSH", "sudo": "команда через sudo", "sudo_fail": "ошибка аутентификации sudo"}


@dataclass
class Summary:
    start: float
    end: float
    counts: Counter = field(default_factory=Counter)
    events: list[tuple[float, str]] = field(default_factory=list)        # (ts, kind) — для /analyze
    read: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _ts(line: str, cfg: Config, now: float) -> float | None:
    head = line[:40].split(" ", 1)[0]
    if len(head) >= 19 and head[4] == "-" and "T" in head:
        try:
            dt = datetime.fromisoformat(head)
            return (dt if dt.tzinfo else dt.replace(tzinfo=cfg.tz)).timestamp()
        except ValueError:
            return None
    m = _LEGACY.match(line)
    if m:
        year = datetime.fromtimestamp(now, cfg.tz).year
        try:
            dt = datetime.strptime(f"{year} {m.group(1)} {m.group(2)} {m.group(3)}", "%Y %b %d %H:%M:%S").replace(tzinfo=cfg.tz)
        except ValueError:
            return None
        if dt.timestamp() > now + 86400:      # запись из прошлого года
            dt = dt.replace(year=year - 1)
        return dt.timestamp()
    return None


def _lines(path: str):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > MAX_BYTES:
            f.seek(size - MAX_BYTES)
            f.readline()
        for raw in f:
            yield raw.decode("utf-8", "replace")


def summarize(cfg: Config, start: float, end: float | None = None) -> Summary:
    end = end or time.time()
    s = Summary(start, end)
    for name in cfg.allowed_logs:
        base = os.path.join(cfg.log_dir, name)
        # Ротированный файл нужен, только если период начинается раньше текущего журнала.
        for path in (base + ".1", base):
            if not os.path.isfile(path):
                if path == base:
                    s.problems.append(f"{name}: файл не найден")
                continue
            try:
                if path.endswith(".1") and os.path.getmtime(path) < start:
                    continue
                for line in _lines(path):
                    ts = _ts(line, cfg, end)
                    if ts is None or ts < start or ts > end:
                        continue
                    for kind, rx in _PATTERNS:
                        m = rx.search(line)
                        if not m:
                            continue
                        s.counts[kind] += 1
                        s.events.append((ts, kind))
                        break
                if path == base:
                    s.read.append(name)
            except OSError as ex:
                s.problems.append(f"{name}: нет доступа ({ex.strerror})")
    s.events.sort()
    return s


def security_cmd(cfg: Config, period: int = 86400) -> str:
    now = time.time()
    s = summarize(cfg, now - period, now)
    fmt = lambda ts: datetime.fromtimestamp(ts, cfg.tz).strftime("%d.%m %H:%M")
    out = [f"<b>События безопасности за {period // 3600} ч</b>",
           "Журналы: " + (", ".join(e(x) for x in s.read) or "ни один не прочитан")]
    out += [f"⚠️ {e(p)}" for p in s.problems]
    if s.read:
        out.append(f"SSH. Неудачные проверки пароля или ключа: {s.counts['ssh_fail']}")
        if s.counts["ssh_invalid"]:
            out.append(f"Обращения под несуществующими пользователями: {s.counts['ssh_invalid']}")
        out.append(f"Успешные входы по SSH: {s.counts['ssh_ok']}")
        if latest_login := next((ts for ts, kind in reversed(s.events) if kind == "ssh_ok"), None):
            out.append(f"  Последний вход: {fmt(latest_login)}")
        out.append(f"Команды через sudo: {s.counts['sudo']}")
        if s.counts["sudo_fail"]:
            out.append(f"Ошибки аутентификации sudo: {s.counts['sudo_fail']}")
    return "\n".join(out)
