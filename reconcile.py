"""Review-only lab reconciliation against a synthetic, independently observed carrier file.
Does not transmit, replay, post charges or infer delivery from a submission."""

from suite import statuses, events, D, check
import json
import collections


def reconcile_jobs(prefix):
    inputs = json.loads((D / (prefix + ".json")).read_text())
    rows = collections.Counter(
        e.get("dst") for e in events() if e.get("kind") == "submit"
    )
    states = statuses()
    out = []
    for record in inputs:
        d = record["dst"]
        state = states.get(d, "unknown")
        resolution = "review"
        if rows[d] == 1 and state == "ESME_ROK":
            resolution = "accepted"
        if rows[d] == 1 and state in ("uncertain", "inflight"):
            resolution = "observed_no_resend"
        out.append(
            dict(
                dst=d,
                job=record["id"],
                observed=rows[d],
                local=state,
                resolution=resolution,
            )
        )
    (D / (prefix + ".reconciliation.json")).write_text(json.dumps(out))
    counts = collections.Counter(e["resolution"] for e in out)
    check(
        prefix + " external accounting",
        len(out) == len({e["dst"] for e in out}) == 1000 and not counts["review"],
        dict(counts),
    )


if __name__ == "__main__":
    reconcile_jobs("99994")
