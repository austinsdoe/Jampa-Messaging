"""Destructive tests against ONLY an isolated lab with no operator accounts."""

import collections
import json
import pathlib
import time
import sys
import socket
import struct
import statistics
import guard
import send
import requests
from carrier import frame

D = pathlib.Path("state")


def events():
    return [
        json.loads(x)
        for x in (D / "events.jsonl").read_text().splitlines()
        if x.endswith("}")
    ]


def statuses():
    with guard.db() as c:
        return dict(c.execute("select dst,status from attempts"))


def wait(f, limit=12):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if f():
            return True
        time.sleep(0.1)
    return False


def check(name, condition, evidence=None):
    print("PASS" if condition else "FAIL", name, evidence or "", flush=True)
    with (D / "tests.jsonl").open("a") as f:
        f.write(
            json.dumps(dict(case=name, passed=bool(condition), evidence=evidence))
            + "\n"
        )


def control(path):
    with requests.Session() as s:
        s.trust_env = False
        return s.get("http://127.0.0.1:9080/" + path, timeout=3).text


def loss():
    ds = ["99912%05d" % i for i in range(100)]
    guard.grant(ds)
    a = send.batch("99912", 100)
    (D / "99912.json").write_text(json.dumps(a))


def verify_loss():
    a = json.loads((D / "99912.json").read_text())
    ds = {v["dst"] for v in a}
    wait(
        lambda: sum(k in ds and v == "ESME_ROK" for k, v in statuses().items()) == 100,
        240,
    )
    time.sleep(3)
    e = collections.Counter(x.get("dst") for x in events() if x.get("dst") in ds)
    check("timeout queue IDs", len({v["id"] for v in a if v["id"]}) == 100)
    check(
        "timeout carrier submissions",
        len(e) == 100 and max(e.values()) == 1,
        sum(e.values()),
    )
    with guard.db() as db:
        n = db.execute(
            "select count(*) from repairs r join attempts a on r.job=a.id where a.dst like '99912%' and decision='ESME_ROK'"
        ).fetchone()[0]
    check("100 independent peer confirmations after timeout", n == 100, n)
    check(
        "100 confirmed lost responses reconciled",
        all(statuses().get(d) == "ESME_ROK" for d in ds),
    )
    check(
        "no replay after resolution", sum(x.get("dst") in ds for x in events()) == 100
    )


def scenarios():
    ds = ["999%d0003" % i for i in (0, 2, 3, 4, 5, 6, 8)]
    guard.grant(ds)
    a = [send.send(d, dlr=True) for d in ds]
    exp = [
        ["ESME_ROK", "DELIVRD"],
        ["ESME_RINVDSTADR"],
        ["ESME_ROK", "UNDELIV"],
        ["ESME_ROK", "DELIVRD"],
        ["ESME_ROK", "DELIVRD"],
        ["ESME_RTHROTTLED"],
        ["ESME_ROK"],
    ]
    time.sleep(4)
    for x, want in zip(a, exp):
        got = [i["message_status"] for i in events() if i.get("id") == x["id"]]
        check("receipts " + x["dst"], got == want, got)
    check(
        "wrong HTTP password",
        send.send("99900004", password="invalid")["code"] in (400, 401, 403),
    )
    for mode, txt, n in [
        ("gsm160", "a" * 160, 1),
        ("gsm161", "a" * 161, 2),
        ("esc80", "^" * 80, 1),
        ("esc81", "^" * 81, 2),
        ("unicode70", "漢" * 70, 1),
        ("unicode71", "漢" * 71, 2),
    ]:
        d = "99990" + str(len(txt)).zfill(4)
        guard.grant([d])
        u = mode.startswith("unicode")
        r = send.send(d, txt.encode("utf-16-be") if u else txt, coding=8 if u else 0)
        assert r["id"] is not None
        wait(lambda: d in statuses() and statuses()[d] != "inflight", 4)
        packets = [e for e in events() if e.get("dst") == d]
        check(
            mode,
            len(packets) == n and all(e["dcs"] == (8 if u else 0) for e in packets),
            [e["size"] for e in packets],
        )
        if n == 2:
            check(
                mode + " UDH",
                len(packets) == 2
                and {e["udh"][-4:] for e in packets} == {"0201", "0202"},
            )
    d = "99970003"
    guard.grant([d])
    send.send(d)
    wait(lambda: statuses().get(d) == "ESME_ROK", 5)
    check(
        "disconnect after submit",
        statuses().get(d) == "ESME_ROK"
        and sum(e.get("dst") == d for e in events()) == 1,
        statuses().get(d),
    )
    control("pause")
    time.sleep(0.5)
    ds = ["99991" + str(i) for i in range(4)]
    guard.grant(ds)
    guard.grant([ds[2]], 0.6)
    replies = [send.send(d) for d in ds]
    assert all(r["id"] for r in replies)
    guard.block(ds[1], "revoked")
    time.sleep(0.7)
    control("resume")
    wait(lambda: statuses().get(ds[-1]) == "ESME_ROK")
    actual = [statuses().get(d) for d in ds]
    check(
        "offline queue then permission change",
        actual == ["ESME_ROK", "revoked", "denied", "ESME_ROK"],
        actual,
    )
    check(
        "no revoked or expired sends",
        not any(e.get("dst") in ds[1:3] for e in events()),
    )
    guard.block("*", "paused")
    d = "999919"
    guard.grant([d])
    resp = send.send(d)
    wait(lambda: d in statuses() or resp["code"] == 400)
    check(
        "global stop",
        resp["code"] == 400
        and d not in statuses()
        and not any(e.get("dst") == d for e in events()),
    )
    guard.block("*", None)
    for cmd in [1, 2, 9]:
        with socket.create_connection(("127.0.0.1", 2775), 3) as s:
            s.sendall(frame(cmd, 1, b"lab\0test123\0\0\x34\0\0\0"))
            reply = struct.unpack("!IIII", s.recv(16, socket.MSG_WAITALL))
            check(
                "Jasmin SMPP bind " + str(cmd),
                reply[1] == cmd + 2**31 and reply[2] == 0,
                reply[2],
            )


def load(prefix, n, rate):
    ds = [prefix + str(i).zfill(5) for i in range(n)]
    guard.grant(ds)
    start = time.monotonic()
    a = send.batch(prefix, n, rate)
    duration = time.monotonic() - start
    (D / (prefix + ".json")).write_text(json.dumps(a))
    check(
        prefix + " HTTP IDs",
        len({x["id"] for x in a if x["id"]}) == n,
        dict(
            n=n,
            seconds=round(duration, 2),
            p95_ms=statistics.quantiles([e["ms"] for e in a], n=100)[94],
        ),
    )


def reconcile(prefix):
    a = json.loads((D / (prefix + ".json")).read_text())
    ds = {x["dst"] for x in a}
    e = collections.Counter(x.get("dst") for x in events() if x.get("dst") in ds)
    check(
        prefix + " observed once",
        set(e) == ds and max(e.values()) == 1,
        dict(distinct=len(e), total=sum(e.values())),
    )
    s = statuses()
    check(
        prefix + " responses",
        all(s.get(d) == "ESME_ROK" for d in ds),
        dict(collections.Counter(s.get(d) for d in ds)),
    )


if __name__ == "__main__":
    if sys.argv[1] == "load":
        load(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif sys.argv[1] == "verify":
        reconcile(sys.argv[2])
    else:
        dict(loss=loss, check=verify_loss, scenarios=scenarios)[sys.argv[1]]()
