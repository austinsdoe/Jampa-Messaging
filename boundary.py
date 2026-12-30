"""Use a complete test oracle for the two known simulator fixtures only."""

import os
import sys
import json
import time
from suite import D, guard, send, events, control, check, wait, statuses

op = sys.argv[1]
stage = os.getenv("JAMPA_TEST_EXIT", op)
d = {"before": "99993001", "after": "99993002"}[stage]
case = D / (stage + ".json")
if op == "prepare":
    guard.grant([d])
    job = send.send(d)
    assert job["id"]
    case.write_text(json.dumps(job))
elif op == "seal":
    assert wait(lambda: control("") == "0")
    job = json.loads(case.read_text())
    assert statuses()[d] == "inflight"
    # The old process is dead and the test receiver has closed its only session.
    # This oracle relies on the synchronous simulator journal and explicit crash point.
    observed = sum(e.get("dst") == d for e in events())
    assert observed == int(stage == "after")
    case.write_text(json.dumps(dict(job=job, observed=observed, fixture=stage)))
else:
    time.sleep(2)
    record = json.loads(case.read_text())
    assert record["fixture"] == stage and record["job"]["dst"] == d
    n = lambda: sum(e.get("dst") == d for e in events())
    original = record["job"]["id"]
    with guard.db() as c:
        decision = c.execute(
            "select decision from repairs where job=?", (original,)
        ).fetchone()
        state = c.execute(
            "select status from attempts where id=?", (original,)
        ).fetchone()
    check(
        stage + " correct recovery decision",
        decision == ("retryable" if stage == "before" else "ESME_ROK",),
        decision,
    )
    check(
        stage + " original job accepted once", state == ("ESME_ROK",) and n() == 1, n()
    )
