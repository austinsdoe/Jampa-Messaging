"""Minimal health data. No identifiers from customers or messages."""

import json, os, shutil, time
from pathlib import Path


def read(path):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def recent(value, seconds):
    return type(value) in (float, int) and 0 <= time.time() - value < seconds


def gateway():
    data = read(os.environ.get("GATEWAY_STATUS", "/status/gateway.json"))
    live = recent(data.get("timestamp"), 90)
    state = {
        k: live and data.get(k) is True
        for k in ("jasmin", "redis", "rabbitmq", "simulator")
    }
    state["receipts"] = live and recent(data.get("delivery"), 720)
    return state


def health():
    from portal.store import ROOT, identity

    state = {
        "database": False,
        "scheduler": recent(read(ROOT / "tick.json").get("time"), 120),
    }
    try:
        with identity() as c:
            state["database"] = bool(
                c.execute("select 1 from members limit 1").fetchone()
            )
    except Exception:
        pass
    return state


def snapshot():
    from portal.store import ROOT

    disk = shutil.disk_usage(ROOT)
    data = health() | gateway()
    data["backup"] = recent(read(ROOT.parent / "backup.json").get("time"), 26 * 3600)
    data["storage"] = disk.free > max(disk.total * 0.10, 512 * 1024**2)
    return data


if __name__ == "__main__":
    import sys

    data = gateway() if sys.argv[1] == "gateway" else snapshot()
    print(json.dumps(data))
    sys.exit(0 if all(data.values()) else 1)
