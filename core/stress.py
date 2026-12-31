"""Real concurrent commits, database interruption and restored-copy verification."""

import sys
from concurrent.futures import ThreadPoolExecutor

from .engine import first, lab
from .worker import run_once


def ident(i):
    return lab("school" if i % 2 == 0 else "overseas")


def submit(i):
    return ident(i).submit("work-" + str(i // 2), "+231000000001", "Synthetic workload")


def prepare():
    with ThreadPoolExecutor(10) as pool:
        jobs = list(pool.map(submit, range(1000)))
        repeats = list(pool.map(submit, range(100)))
    assert len(set(jobs)) == 1000 and repeats == jobs[:100]
    for tenant in ("school", "overseas"):
        core = lab(tenant)
        assert core.begin(core.claim())
        assert core.claim(1)
    print("PASS 1000 durable jobs and 100 idempotent replays", flush=True)


def restore():
    for tenant in ("school", "overseas"):
        core = lab(tenant)
        assert core.recover(0) == 1
        with core.tx() as c:
            assert first(c, "select count(*) n from outbox")["n"] == 499
            assert (
                first(c, "select count(*) n from messages where state='unknown'")["n"]
                == 1
            )
    print(
        "PASS crash recovery held two possible handoffs and retained 998 pending jobs"
    )
    with ThreadPoolExecutor(10) as pool:
        ids = list(pool.map(lambda i: run_once(ident(i)), range(998)))
    assert None not in ids and len(set(ids)) == 998
    print("PASS concurrent simulation accepted all 998 pending jobs once")


def verify():
    for tenant in ("school", "overseas"):
        core = lab(tenant)
        core.params["dbname"] = "restored"
        with core.tx() as c:
            for table, n in [
                ("messages", 500),
                ("attempts", 500),
                ("outbox", 0),
                ("exposure", 500),
                ("parts", 500),
                ("review", 1),
            ]:
                assert first(c, "select count(*) n from " + table)["n"] == n
            assert (
                first(c, "select count(*) n from messages where state='accepted'")["n"]
                == 499
            )
            assert (
                first(c, "select count(*) n from exposure where status='committed'")[
                    "n"
                ]
                == 499
            )
            assert (
                first(c, "select count(*) n from history where event='queued'")["n"]
                == 500
            )
            for row in c.execute("select id,payload from messages"):
                assert (
                    core.box.decrypt(bytes(row["payload"]))
                    == row["id"].bytes + b"Synthetic workload"
                )
    print(
        "PASS restored tenant isolation, 1000 encrypted payloads, balances and audit history"
    )


if __name__ == "__main__":
    {"prepare": prepare, "restore": restore, "verify": verify}[sys.argv[1]]()
