"""Запуск из каталога bot/: python3 -m unittest -v tests.test_bot"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from app import commands, main
from app.config import Config, list_to_regex, parse_duration
from app.prom import Prom
from app.queries import Q
from tests.fake_prom import State, serve


class Base(unittest.TestCase):
    def setUp(self):
        self.state = State()
        self.srv, url = serve(self.state)
        self.logs = tempfile.TemporaryDirectory()
        now = datetime.now(timezone(timedelta(hours=5)))
        stamp = lambda m: (now - timedelta(minutes=m)).isoformat(timespec="microseconds")
        with open(os.path.join(self.logs.name, "auth.log"), "w") as f:
            f.write(f"{stamp(31)} srv sshd-session[100]: Failed password for invalid user admin from 203.0.113.7 port 1 ssh2\n")
            f.write(f"{stamp(30)} srv sshd-session[101]: Failed password for root from 203.0.113.7 port 2 ssh2\n")
            f.write(f"{stamp(20)} srv sshd-session[102]: Accepted publickey for demo-user from 192.0.2.48 port 3 ssh2\n")
            f.write(f"{stamp(19)} srv sudo:  demo-user : TTY=pts/0 ; PWD=/home ; USER=root ; COMMAND=/usr/bin/docker ps\n")
            f.write(f"{stamp(3000)} srv sshd-session[9]: Failed password for root from 198.51.100.1 port 4 ssh2\n")
        with open(os.path.join(self.logs.name, "secret.log"), "w") as f:
            f.write(f"{stamp(5)} srv sshd-session[1]: Failed password for root from 192.0.2.99 port 4 ssh2\n")
        self.cfg = Config(prom_url=url, log_dir=self.logs.name, grafana_url="")
        self.prom = Prom(url)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.logs.cleanup()

    def run_cmd(self, text):
        return commands.handle(text, self.cfg, self.prom)


class Commands(Base):
    def test_status(self):
        out = self.run_cmd("/status")
        self.assertIn("CPU: 12.0%", out)
        self.assertIn("ядер: 8", out)
        self.assertIn("Контейнеры</b>: 3 с метриками", out)
        self.assertIn("/mnt/data", out)                       # диск с минимальным запасом (inode ~0%)
        self.assertIn("old-app", out)                         # пропал из метрик
        self.assertIn("источник данных недоступен", out)
        self.assertNotIn("остановлен ", out.replace("Остановлены ли", ""))
        self.assertIn("cAdvisor (контейнеры): ✅", out)

    def test_containers_lists_test_container(self):
        out = self.run_cmd("/containers")
        self.assertIn("1. mon-selftest — 30.0%", out)
        self.assertIn("nextcloud-db-1 <i>(nextcloud/db)</i>", out)   # группировка по сервису Compose
        self.assertIn("лимит не задан", out)
        self.assertIn("(30% лимита)", out)                      # 20 МБ из 64 МиБ

    def test_container_detail(self):
        out = self.run_cmd("/container mon-selftest")
        self.assertIn("CPU: 30.0%", out)
        self.assertIn("макс. 95.0%", out)
        self.assertIn("Сетевых счётчиков нет", out)
        self.assertIn("время старта менялось 1 раз", out)
        self.assertIn("источника этих данных нет", out)

    def test_container_gone_is_not_called_stopped(self):
        out = self.run_cmd("/container old-app")
        self.assertIn("источник данных недоступен", out)
        self.assertIn("подтвердить нельзя", out)

    def test_container_rejects_injection(self):
        self.assertIn("Недопустимое имя", self.run_cmd('/container x"}or{a="'))
        self.assertIn("не найден", self.run_cmd("/container nope"))

    def test_disk(self):
        out = self.run_cmd("/disk")
        self.assertLess(out.index("/mnt/data"), out.index("<code>/</code>"))
        self.assertIn("inode свободно 0%", out)

    def test_collector_down(self):
        self.state.cadvisor_up = False
        out = self.run_cmd("/containers")
        self.assertIn("источник данных недоступен", out)
        self.assertIn("не значит, что контейнеры остановлены", out)
        self.assertIn("cAdvisor (контейнеры): ❌ недоступен", self.run_cmd("/status"))
        self.assertIn("источник данных недоступен", self.run_cmd("/container mon-selftest"))

    def test_prometheus_down(self):
        out = commands.handle("/status", self.cfg, Prom("http://127.0.0.1:1", timeout=1))
        self.assertIn("Prometheus недоступен", out)

    def test_security_reads_only_allowed_logs(self):
        out = self.run_cmd("/security")
        self.assertIn("Неудачные проверки пароля или ключа: 2", out)
        self.assertIn("Успешные входы по SSH: 1", out)
        self.assertNotIn("203.0.113.7", out)
        self.assertNotIn("192.0.2.48", out)
        self.assertNotIn("demo-user", out)
        self.assertIn("Команды через sudo: 1", out)
        self.assertNotIn("192.0.2.99", out)                    # secret.log не в ALLOWED_LOGS
        self.assertNotIn("198.51.100.1", out)                  # старше 24 часов

    def test_analyze_without_llm_key(self):
        out = self.run_cmd("/analyze")
        self.assertIn("Анализ за 1h", out)
        self.assertIn("максимум 85.0%", out)
        self.assertIn("mon-selftest: 95.0% одного ядра", out)
        self.assertIn("Гипотезы", out)
        self.assertIn("Проверьте его логи за", out)
        self.assertIn("только совпадение по времени", out)     # события журнала рядом с пиком
        self.assertIn("не задан ключ ANTHROPIC_API_KEY", out)
        self.assertIn("отчёт по доступным фактам", out)

    def test_analyze_sends_only_aggregates_and_aliases(self):
        self.cfg.llm_send_security = True
        with patch("app.analyze.llm.explain", return_value=(None, "test")) as explain:
            self.run_cmd("/analyze")
        payload = explain.call_args.args[1]
        encoded = json.dumps(payload)
        for identifier in ("demo-user", "192.0.2.48", "203.0.113.7", "mon-selftest"):
            self.assertNotIn(identifier, encoded)
        self.assertEqual(set(payload["linux_events"]), {"counts", "journals_available"})
        self.assertTrue(payload["linux_events"]["counts"])
        self.assertTrue(all(name.startswith("container_") for name in payload["containers"]["top_memory"]))

    def test_analyze_little_data_and_bad_period(self):
        self.state.history = 300
        out = self.run_cmd("/analyze 24h")
        self.assertIn("Данных мало", out)
        self.assertIn("Период: 15m, 1h или 24h", self.run_cmd("/analyze 2d"))

    def test_analyze_sources_down(self):
        self.state.cadvisor_up = False
        out = self.run_cmd("/analyze 15m")
        self.assertIn("cAdvisor (контейнеры): сейчас недоступен", out)
        self.assertIn("Метрик контейнеров за", out)

    def test_grafana_and_help(self):
        self.assertIn("не настроены", self.run_cmd("/grafana"))
        self.cfg.grafana_url = "http://192.0.2.80:3000"
        self.assertIn("http://192.0.2.80:3000/d/docker-containers", self.run_cmd("/grafana"))
        self.assertIn("/analyze", self.run_cmd("/start"))


class Units(unittest.TestCase):
    def test_config(self):
        self.assertEqual(parse_duration("45s", 30), 45)
        self.assertEqual(parse_duration("oops", 30), 30)
        self.assertEqual(list_to_regex(["/", "/mnt/*", "a.b"]), "/|/mnt/.*|a\\\\.b")
        with self.assertRaises(ValueError):
            Config.from_env({"CONTAINER_EXCLUDE": 'x"}'})
        cfg = Config.from_env({"SCRAPE_INTERVAL": "1m", "CONTAINER_EXCLUDE": "server-monitor-*", "MOUNT_INCLUDE": "/,/home",
                               "TELEGRAM_ALLOWED_CHAT_IDS": "12, -100", "ALLOWED_LOGS": "auth.log,../etc/shadow"})
        self.assertEqual(cfg.rate_window, 240)
        self.assertEqual(cfg.allowed_chats, {12})
        self.assertEqual(cfg.allowed_logs, ["auth.log"])
        q = Q(cfg)
        self.assertIn('name!="",name!~"server-monitor-.*"', q.c_mem())
        self.assertIn('mountpoint=~"/|/home"', q.fs_avail())
        self.assertIn("[240s]", q.cpu())

    def test_only_matching_private_chat_is_authorized(self):
        allowed = {12}
        message = {"chat": {"id": 12, "type": "private"}, "from": {"id": 12}}
        self.assertEqual(main.authorized_chat(message, allowed), 12)
        self.assertIsNone(main.authorized_chat(message, {88}))
        self.assertIsNone(main.authorized_chat({**message, "from": {"id": 88}}, allowed))
        self.assertIsNone(main.authorized_chat({**message, "chat": {"id": 12, "type": "group"}}, allowed))
        self.assertIsNone(main.authorized_chat({}, allowed))

    def test_split(self):
        chunks = main.split("\n".join(["x" * 100] * 100))
        self.assertTrue(all(len(c) <= main.LIMIT for c in chunks))
        self.assertEqual(sum(c.count("x") for c in chunks), 10000)


if __name__ == "__main__":
    unittest.main()
