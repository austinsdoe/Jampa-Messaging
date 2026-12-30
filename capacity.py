"""600 two-part messages. Reject a short window; reserve TWO slots for each send."""

import time
import os
from suite import guard, send, events, wait, statuses, check
from model import duration

n = 600
rate = 5
budget = duration(n, 2, rate)
check("reject 180 second deadline", budget == 240 and budget > 180, float(budget))
ds = ["99998%05d" % i for i in range(n)]
guard.grant(ds)
t = time.monotonic()
replies = []
last = []
for i, d in enumerate(ds):
    if os.getenv("STRICT", "1") == "1":
        if i >= 2:
            assert wait(lambda: statuses().get(ds[i - 2]) == "ESME_ROK", 15)
            time.sleep(max(0, last[i - 2] + 1.05 - time.monotonic()))
    else:
        time.sleep(max(0, t + (i + 1) * 2 / rate - time.monotonic()))
    replies.append(send.send(d, "X" * 161))
    if os.getenv("STRICT", "1") == "1":
        assert wait(lambda: statuses().get(d) == "ESME_ROK", 15)
        last.append(time.monotonic())
wait(lambda: sum(k.startswith("99998") for k in statuses()) == n, 45)
time.sleep(1)
packets = [e for e in events() if e.get("dst", "").startswith("99998")]
check("multipart acceptance", len({x["id"] for x in replies if x["id"]}) == 600)
parts = {d: [] for d in ds}
for e in packets:
    parts[e["dst"]].append(e["udh"][-4:])
check(
    "multipart wire count",
    len(packets) == 1200 and all(sorted(v) == ["0201", "0202"] for v in parts.values()),
    len(packets),
)
seconds = time.monotonic() - t
check("aggregate segment budget", seconds >= 240, round(seconds, 3))
timestamps = [e["ts"] for e in packets]
peak = max(
    (
        sum(0 <= b - a < 1 for b in timestamps[i : i + 20])
        for i, a in enumerate(timestamps)
    ),
    default=0,
)
check("strict sliding second segment cap", peak <= 5, peak)
