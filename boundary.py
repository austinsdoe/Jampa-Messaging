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
    check(stage + " no blind replay", n() == record["observed"])
    if stage == "before":
        # Exclusive, synthetic evidence of no handoff. One reviewed replacement, no live logic.
        assert record["observed"] == 0 and n() == 0 and guard.permitted(d)
        with guard.db() as db:
            ok = db.execute(
                "update attempts set status='fixture_no_handoff' where id=? and dst=? and status='inflight'",
                (record["job"]["id"], d),
            ).rowcount
            assert ok == 1
        replacement = send.send(d)
        assert replacement["id"] != record["job"]["id"]

        def accepted():
            with guard.db() as db:
                return db.execute(
                    "select status from attempts where id=?", (replacement["id"],)
                ).fetchone() == ("ESME_ROK",)

        check("verified pre-submit replacement", wait(accepted) and n() == 1, n())
    else:
        check("observed handoff held", n() == 1 and statuses()[d] == "inflight", n())
