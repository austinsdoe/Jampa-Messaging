"""Deterministic, lab-only failure injection for two synthetic fixtures."""

import os
import guard


def enable():
    stage = os.environ.get("JAMPA_TEST_EXIT")
    if stage == "before":
        claim = guard.claim

        def before(job, dst):
            ok = claim(job, dst)
            if ok and guard.norm(dst) == "99993001":
                os._exit(71)
            return ok

        guard.claim = before
    elif stage == "after":
        link = guard.link

        def after(peer, carrier, job):
            with guard.db() as c:
                row = c.execute(
                    "select dst from attempts where id=?", (job,)
                ).fetchone()
            if row and row[0] == "99993002":
                os._exit(72)
            link(peer, carrier, job)

        guard.link = after
