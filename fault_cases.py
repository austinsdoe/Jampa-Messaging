"""Controlled outage probes. NO live credentials, real traffic or external endpoints."""

import sys
import time
import os
import json
import pathlib
from suite import check, events, send, wait, statuses, guard, control, D

mode = sys.argv[1]
marker = "SYNTHETIC_STORAGE_PROBE_407821"
if mode == "cache-submit":
    d = "99958881"
    guard.grant([d])
    x = send.send(d, dlr=True)
    (D / "delayed.json").write_text(json.dumps(x))
    assert wait(lambda: statuses().get(d) == "ESME_ROK")
elif mode == "cache-down":
    job = json.loads((D / "delayed.json").read_text())["id"]
    check(
        "terminal callback while Redis stopped",
        [e.get("message_status") for e in events() if e.get("id") == job]
        == ["ESME_ROK", "DELIVRD"],
    )
elif mode == "cache-observe":
    x = json.loads((D / "delayed.json").read_text())
    records = [i["message_status"] for i in events() if i.get("id") == x["id"]]
    check(
        "receipt survives volatile Redis outage", records.count("DELIVRD") == 1, records
    )
    check(
        "independent durable receipt",
        guard.resolve(x["id"]) == "DELIVRD",
        guard.resolve(x["id"]),
    )
    from recover_events import recover, ingest

    check(
        "journal repair and late callback deduplication",
        recover(x["id"])
        and not recover(x["id"])
        and not ingest(x["id"], "DELIVRD", "late callback"),
    )
    check(
        "no second submission after cache interruption",
        sum(i.get("dst") == x["dst"] for i in events()) == 1,
    )
elif mode == "queue":
    control("pause")
    time.sleep(0.6)
    ds = ["99996%05d" % i for i in range(1000)]
    guard.grant(ds)
    # Codes here are synthetic storage markers. Never route authentication data this way.
    a = send.send(ds[0], marker)
    guard.grant(["99997%05d" % i for i in range(999)])
    replies = send.batch("99997", 999)
    guard.block(replies[0]["dst"], "revoked")
    (D / "outage.json").write_text(json.dumps([a] + replies))
    check(
        "offline enqueue before broker shutdown",
        sum(bool(r["id"]) for r in [a] + replies) == 1000,
    )
elif mode == "scan":
    base = pathlib.Path(os.environ["ROOT_PATH"])
    for path in ("db", "var/log/jasmin"):
        hits = 0
        for p in (base / path).rglob("*"):
            if p.is_file() and not p.is_symlink() and marker.encode() in p.read_bytes():
                hits += 1
        check(
            "marker absent from " + path, hits == 0, {"files_containing_marker": hits}
        )
elif mode == "restore":
    a = json.loads((D / "outage.json").read_text())
    ds = {i["dst"] for i in a}
    control("resume")
    wait(
        lambda: (
            sum(
                statuses_v in ("ESME_ROK", "revoked")
                for k, statuses_v in statuses().items()
                if k in ds
            )
            == 1000
        ),
        100,
    )
    got = [i["dst"] for i in events() if i.get("dst") in ds]
    blocked = a[1]["dst"]
    check(
        "recovery after broker restart",
        len(got) == 999 and set(got) == ds - {blocked},
        dict(unique=len(set(got)), total=len(got)),
    )
    check(
        "blocked destination after restore",
        blocked not in got and statuses().get(blocked) == "revoked",
        statuses().get(blocked),
    )
