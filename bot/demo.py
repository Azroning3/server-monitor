"""Exercise the bot command handlers against synthetic Prometheus data."""

import re
from html import unescape

from app.commands import handle
from app.config import Config
from app.prom import Prom
from tests.fake_prom import State, serve


def main() -> None:
    state = State()
    server, url = serve(state)
    cfg = Config(prom_url=url, allowed_logs=[])
    prom = Prom(url)

    def show(command: str) -> None:
        print(f"\n$ {command}")
        report = handle(command, cfg, prom)
        print(unescape(re.sub(r"<[^>]+>", "", report)))

    try:
        print("Demo using synthetic metrics; no Telegram or LLM credentials.")
        show("/status")
        show("/analyze 1h")
        print("\n--- Simulated cAdvisor outage ---")
        state.cadvisor_up = False
        show("/containers")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
