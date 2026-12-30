"""Extra probes, using synthetic inputs. Test only the isolated final profile."""

from suite import check, events, statuses, wait, guard, send, control
import time

ds = ["99992000", "99992001", "99992002", "99992003", "99992004"]
guard.grant(ds)
check("HTTP unapproved recipient", send.send("99992999")["code"] == 400)
check(
    "HTTP callback allowlist",
    send.send(ds[0], dlr=True, **{"dlr-url": "http://127.0.0.1:9080/other"})["code"]
    == 400,
)
check(
    "HTTP ambiguous payload", send.send(ds[1], **{"hex-content": "41"})["code"] == 400
)
guard.block("*", "stopped")
check("HTTP active global stop", send.send(ds[2])["code"] == 400)
guard.block("*", None)
guard.grant([ds[3]], -1)
check("HTTP expired grant", send.send(ds[3])["code"] == 400)
check("rejected work absent", not any(e.get("dst") in ds[:4] for e in events()))
control("pause")
r = send.send(ds[4])
guard.block("*", "stopped")
time.sleep(1.5)
control("resume")
check(
    "held batch suppressed on reconnect",
    wait(lambda: statuses().get(ds[4]) == "stopped")
    and not any(e.get("dst") == ds[4] for e in events()),
)
guard.block("*", None)
# Redis duplicate receipt journal check does not depend on native callback ordering.
with guard.db() as db:
    row = db.execute("select id from attempts where dst=?", ("99940003",)).fetchone()
if row:
    check("duplicate terminal receipt journal", guard.resolve(row[0]) == "DELIVRD")

# Only verify an actual prepared lab envelope round-trip; do not export the key.
raw = b"SYNTHETIC_ZERO_REAL_CONSUMERS"
sealed = guard.seal("job", "trial", raw)
check(
    "envelope roundtrip",
    raw not in sealed and guard.unseal("job", "trial", sealed) == raw,
)
