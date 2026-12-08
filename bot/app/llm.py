"""Пояснение ИИ для /analyze. Любая неудача возвращает (None, причина) — отчёт уходит без него."""
from __future__ import annotations

import json

from .config import Config

SYSTEM = """Ты помогаешь владельцу небольшого Linux-сервера с Docker понять, что происходило за выбранный период.
На вход приходит JSON со статистикой хоста, условными обозначениями контейнеров, состоянием источников \
и, при наличии, агрегированными счётчиками событий Linux.

Напиши короткое пояснение простым русским языком, без жаргона и без разметки Markdown или HTML.
- Опирайся только на числа и время из JSON; ничего не додумывай. К каждому выводу приводи конкретные числа и период.
- Совпадение по времени — это гипотеза, а не причина: так и называй («возможно», «гипотеза»).
- Если данных мало или источник метрик был недоступен, скажи об этом прямо и не делай выводов из отсутствия данных. \
Пропавшие метрики контейнера не означают, что он остановлен.
- Заверши одной-тремя проверками, которые человек может сделать сам (например, посмотреть логи контейнера за указанные минуты). \
Не предлагай ничего перезапускать или менять в конфигурации: бот этого не делает.
- Если всё спокойно, так и скажи в двух-трёх предложениях. Весь ответ — не длиннее 1500 знаков."""


def explain(cfg: Config, context: dict) -> tuple[str | None, str]:
    if not cfg.llm_key:
        return None, "не задан ключ ANTHROPIC_API_KEY"
    try:
        import anthropic
    except ImportError:
        return None, "не установлена библиотека anthropic"
    try:
        client = anthropic.Anthropic(api_key=cfg.llm_key, timeout=90.0, max_retries=1)
        resp = client.beta.messages.create(
            model=cfg.llm_model,
            max_tokens=8000,
            thinking={"type": "adaptive"},
            output_config={"effort": "low"},
            # Если модель отклонит запрос, сервер сам повторит его на запасной модели.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
        )
    except anthropic.AuthenticationError:
        return None, "ключ API отклонён"
    except anthropic.RateLimitError:
        return None, "превышен лимит запросов к модели"
    except anthropic.APIStatusError as ex:
        return None, f"модель ответила ошибкой HTTP {ex.status_code}"
    except anthropic.APIConnectionError:
        return None, "модель недоступна по сети"
    except Exception as ex:  # отчёт важнее пояснения
        return None, f"ошибка обращения к модели ({type(ex).__name__})"
    if resp.stop_reason == "refusal":
        return None, "модель отклонила запрос"
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return (text, "") if text else (None, "модель вернула пустой ответ")
