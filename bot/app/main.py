"""Telegram-бот на long polling. Отвечает только на команды из разрешённых чатов и сам ничего не присылает."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .commands import handle
from .config import Config

log = logging.getLogger("bot")
LIMIT = 3900


class Telegram:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method: str, params: dict, timeout: float = 20) -> dict:
        data = urllib.parse.urlencode(params).encode()
        try:
            with urllib.request.urlopen(self.base + method, data=data, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as ex:
            return {"ok": False, "error_code": ex.code, "description": ex.read().decode("utf-8", "replace")[:200]}

    def send(self, chat_id: int, text: str) -> None:
        for chunk in split(text):
            r = self.call("sendMessage", {"chat_id": chat_id, "text": chunk, "parse_mode": "HTML",
                                          "disable_web_page_preview": "true"})
            if not r.get("ok"):  # например, разметка сломалась на границе куска
                self.call("sendMessage", {"chat_id": chat_id, "text": re.sub(r"<[^>]+>", "", chunk)})


def split(text: str) -> list[str]:
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > LIMIT and cur:
            chunks.append(cur)
            cur = ""
        cur += (("\n" if cur else "") + line)[:LIMIT]
    return chunks + [cur] if cur else chunks


def authorized_chat(message: dict, allowed_chats: set[int]) -> int | None:
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    sender = (message.get("from") or {}).get("id")
    if chat.get("type") == "private" and chat_id in allowed_chats and sender == chat_id:
        return chat_id
    return None


def run(cfg: Config) -> None:
    tg = Telegram(cfg.token)
    offset, delay = 0, 1
    log.info("бот запущен; разрешённых чатов: %d", len(cfg.allowed_chats))
    while True:
        try:
            r = tg.call("getUpdates", {"offset": offset, "timeout": 50, "allowed_updates": '["message"]'}, timeout=65)
            if not r.get("ok"):
                raise RuntimeError(f"getUpdates: {r.get('error_code')}")
            delay = 1
        except Exception as ex:
            log.warning("Telegram недоступен (%s), повтор через %d с", type(ex).__name__, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        for upd in r["result"]:
            offset = upd["update_id"] + 1
            msg = upd.get("message") or {}
            chat, text = authorized_chat(msg, cfg.allowed_chats), msg.get("text") or ""
            if chat is None:
                log.info("сообщение из неразрешённого чата пропущено")
                continue
            if not text.startswith("/"):
                continue
            try:
                tg.call("sendChatAction", {"chat_id": chat, "action": "typing"})
                tg.send(chat, handle(text, cfg))
            except Exception:
                log.exception("ошибка при обработке команды")
                try:
                    tg.send(chat, "Не удалось выполнить команду: внутренняя ошибка бота. Подробности в логах контейнера.")
                except Exception:
                    pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config.from_env()
    if not cfg.token:
        log.warning("TELEGRAM_BOT_TOKEN не задан: Telegram не опрашивается, доступен только CLI (python -m app.cli).")
        while True:
            time.sleep(3600)
    if not cfg.allowed_chats:
        log.warning("TELEGRAM_ALLOWED_CHAT_IDS пуст: бот никому не отвечает.")
    run(cfg)


if __name__ == "__main__":
    main()
