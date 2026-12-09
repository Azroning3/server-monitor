"""Check the released bot's status command and both Prometheus collectors."""

import json
import urllib.parse
import urllib.request

from app.commands import handle
from app.config import Config

config = Config.from_env()
query = urllib.parse.urlencode({"query": 'up{job=~"node|cadvisor"}'})
with urllib.request.urlopen(f"{config.prom_url}/api/v1/query?{query}", timeout=5) as response:
    result = json.load(response)

if result["status"] != "success":
    raise SystemExit("Prometheus query failed")
collectors = {sample["metric"]["job"]: sample["value"][1] for sample in result["data"]["result"]}
if collectors != {"node": "1", "cadvisor": "1"}:
    raise SystemExit("Expected fresh healthy node and cAdvisor samples")
if not handle("status", config).strip():
    raise SystemExit("The bot returned an empty status response")
