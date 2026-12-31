import json, time
from portal.app import schedule
from portal.store import ROOT
from .status import snapshot

last = None
while True:
    schedule()
    tmp = ROOT / "tick.partial"
    tmp.write_text(json.dumps({"time": time.time()}))
    tmp.replace(ROOT / "tick.json")
    state = snapshot()
    if last != state:
        print(json.dumps({"event": "service_change", "checks": state}), flush=True)
        last = state
    time.sleep(10)
