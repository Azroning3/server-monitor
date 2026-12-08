"""Минимальный клиент Prometheus HTTP API (только чтение)."""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.parse
import urllib.request


class PromError(Exception):
    pass


def _num(text: str) -> float | None:
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class Prom:
    def __init__(self, url: str, timeout: float = 10.0):
        self.url, self.timeout = url.rstrip("/"), timeout

    def _post(self, path: str, params: dict) -> list:
        data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(self.url + path, data=data)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = json.load(r)
        except urllib.error.HTTPError as ex:
            raise PromError(f"Prometheus ответил HTTP {ex.code}") from ex
        except (urllib.error.URLError, OSError, ValueError) as ex:
            raise PromError(f"Prometheus недоступен: {getattr(ex, 'reason', ex)}") from ex
        if body.get("status") != "success":
            raise PromError(f"ошибка запроса: {body.get('error', 'неизвестно')}")
        return body["data"]["result"]

    def query(self, expr: str) -> list[tuple[dict, float]]:
        """Мгновенный запрос -> [(labels, value)] без NaN/Inf."""
        out = []
        for s in self._post("/api/v1/query", {"query": expr}):
            v = _num(s["value"][1])
            if v is not None:
                out.append((s["metric"], v))
        return out

    def range(self, expr: str, start: float, end: float, step: int) -> list[tuple[dict, list[tuple[float, float]]]]:
        """Запрос за период -> [(labels, [(ts, value), ...])]."""
        res = self._post("/api/v1/query_range", {"query": expr, "start": f"{start:.0f}", "end": f"{end:.0f}", "step": str(step)})
        out = []
        for s in res:
            pts = [(float(t), v) for t, raw in s["values"] if (v := _num(raw)) is not None]
            if pts:
                out.append((s["metric"], pts))
        return out
