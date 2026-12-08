"""Те же ответы, что в Telegram, но в терминал: python -m app.cli status | containers | container ИМЯ | ..."""
import re
import sys
from html import unescape

from .commands import handle
from .config import Config

if __name__ == "__main__":
    text = handle(" ".join(sys.argv[1:]) or "help", Config.from_env())
    print(unescape(re.sub(r"<[^>]+>", "", text)))
