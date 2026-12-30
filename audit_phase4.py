"""Offline, read-only audit of a stopped Phase 4 lab. Emit aggregate JSON only."""

import argparse
import collections
import hashlib
import json
from pathlib import Path
import sqlite3


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(state):
    raw = state / "events.jsonl"
    wire = [json.loads(line) for line in raw.read_text().splitlines()]
    checks = [
        json.loads(line) for line in (state / "tests.jsonl").read_text().splitlines()
    ]
    data = {
        "checks": checks,
        "events_sha256": digest(raw),
        "events": dict(collections.Counter(e["kind"] for e in wire)),
    }
    conn = sqlite3.connect(
        (state / "guard.db").resolve().as_uri() + "?mode=ro", uri=True
    )
    try:
        for label, sql in {
            "attempts": "select status,count(*) from attempts group by status",
            "decisions": "select decision,count(*) from repairs group by decision",
            "outbox": "select state,count(*) from outbox group by state",
            "receiver": "select status,count(*) from consumed group by status",
        }.items():
            data[label] = dict(conn.execute(sql))
        data["database_integrity"] = (
            conn.execute("pragma integrity_check").fetchone()[0] == "ok"
        )
        data["pending_keys"] = conn.execute(
            "select count(*) from requests where job is null"
        ).fetchone()[0]
        if conn.execute(
            "select 1 from sqlite_master where name='peer_pending'"
        ).fetchone():
            data["pending_peer_receipts"] = conn.execute(
                "select count(*) from peer_pending"
            ).fetchone()[0]
        binds = [e for e in wire if e["kind"] == "bind"]
        submits = [e for e in wire if e["kind"] == "submit"]
        data["binds"] = len(binds)
        for fixture in ("99912", "99994", "99995", "outage"):
            p = state / (fixture + ".json")
            if not p.exists():
                continue
            requests = json.loads(p.read_text())
            expected = {req["dst"]: req["id"] for req in requests}
            blocked = set()
            if fixture == "outage":
                blocked.add(requests[1]["dst"])
            hits = [e for e in submits if e["dst"] in expected]
            total = collections.Counter(e["dst"] for e in hits)
            local = dict(conn.execute("select id,status from attempts"))
            ok = sum(
                local.get(mid) == "ESME_ROK"
                for d, mid in expected.items()
                if d not in blocked
            )
            data[fixture] = {
                "queued": len(requests),
                "unique_ids": len(set(expected.values()) - {None}),
                "eligible": len(expected) - len(blocked),
                "blocked_on_wire": sum(total[d] for d in blocked),
                "blocked_revoked": sum(
                    local.get(expected[d]) == "revoked" for d in blocked
                ),
                "eligible_accepted": ok,
                "eligible_observed_once": sum(
                    total[d] == 1 for d in expected if d not in blocked
                ),
                "duplicate_submissions": sum(max(0, n - 1) for n in total.values()),
                "observed_span_s": round(hits[-1]["ts"] - hits[0]["ts"], 3)
                if hits
                else None,
            }
    finally:
        conn.close()
    data["handoffs_reconciled"] = (
        not data["pending_keys"]
        and not data.get("pending_peer_receipts", 0)
        and not set(data["attempts"]).intersection(
            {"review", "inflight", "uncertain", "retryable"}
        )
        and not set(data["outbox"]).difference({"acked"})
    )
    for name in ("99912", "99994", "99995", "outage"):
        if name in data:
            x = data[name]
            data["handoffs_reconciled"] &= (
                x["unique_ids"] == x["queued"] == x["eligible"] + x["blocked_revoked"]
                and x["eligible_accepted"]
                == x["eligible_observed_once"]
                == x["eligible"]
                and x["blocked_on_wire"] == x["duplicate_submissions"] == 0
            )
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path, nargs="?", default=Path("state"))
    args = parser.parse_args()
    result = audit(args.state)
    print(json.dumps(result, indent=2, sort_keys=True))
    if (
        not result["checks"]
        or not all(c["passed"] for c in result["checks"])
        or not result["database_integrity"]
        or not result["handoffs_reconciled"]
    ):
        raise SystemExit(1)
