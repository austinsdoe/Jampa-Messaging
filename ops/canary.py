"""Exercise the real patched gateway with fixed, non-routable simulator fixtures."""

import json
import os
from pathlib import Path
import socket
import time
import uuid

import guard
from core.engine import lab, need
from core.worker import cycle, run_once

STATUS = Path(os.environ.get("GATEWAY_STATUS", "/status/gateway.json"))
PORTS = {"jasmin": 1401, "rabbitmq": 5672, "redis": 6379, "simulator": 2776}


def transmit(core, phone):
    job = core.submit(
        uuid.uuid4().hex, phone, "Jampa synthetic probe", adapter="jasmin_lab"
    )
    need(run_once(core), "handoff unavailable")
    end = time.monotonic() + 25
    while time.monotonic() < end:
        cycle([core])
        if core.get(job)["state"] == "delivered":
            return
        time.sleep(0.4)
    raise TimeoutError("synthetic receipt overdue")


def check():
    guard.grant(["99900071", "99900073"], ttl=120)
    core = lab("school")
    transmit(core, "+231000000001")
    transmit(core, "+12025550123")
    transmit(lab("overseas"), "+231000000001")


def publish(data):
    tmp = STATUS.with_suffix(".partial")
    tmp.write_text(json.dumps(data))
    tmp.replace(STATUS)


def main():
    last = 0
    while True:
        result = {"timestamp": int(time.time()), "delivery": last}
        for service, port in PORTS.items():
            try:
                with socket.create_connection(("127.0.0.1", port), 2):
                    result[service] = True
            except OSError:
                result[service] = False
        if not all(result[k] for k in PORTS):
            publish(result)
            raise RuntimeError("gateway dependency unavailable")
        if time.time() - last >= 600:
            check()
            result["delivery"] = last = int(time.time())
            print(
                "PASS synthetic Jasmin domestic, outbound and inbound receipts",
                flush=True,
            )
        result["timestamp"] = int(time.time())
        publish(result)
        time.sleep(15)


if __name__ == "__main__":
    main()
