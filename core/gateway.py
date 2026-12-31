"""End-to-end test through a patched isolated Jasmin gateway."""

import time

from suite import check, control, events, guard, wait

from .engine import lab
from .fixture import admin
from .worker import cycle, run_once

core = lab("school")


def send_job(k, d):
    j = core.submit(k, "+23100000000" + d, "Jampa phase five", adapter="jasmin_lab")
    a = run_once(core)
    check("gateway accepted " + k, a and core.get(j)["state"] == "gateway_queued")
    return j, a


def sync(j, a, status):
    def done():
        cycle([core])
        return core.get(j)["state"] == status

    return wait(done, 15)


guard.grant(["99900071", "99900072", "99950074"])
j, a = send_job("first", "1")
check("Jasmin receipt reconciled", sync(j, a, "delivered"))
check(
    "same key returns original resource",
    core.submit("first", "+231000000001", "Jampa phase five", adapter="jasmin_lab") == j
    and not core.claim(),
)
j2, a2 = send_job("late", "3")
assert wait(lambda: any(x.get("dst") == "99950074" for x in events()))
control("pause")
time.sleep(0.6)
j3, a3 = send_job("blocked", "2")
with admin() as db:
    db.execute(
        "update tenants set enabled=false,revision=revision+1 where tenant='school'"
    )
control("resume")
check("suspension enforced after Jasmin enqueue", sync(j3, a3, "rejected"))
check("prior receipts settle while suspended", sync(j2, a2, "delivered"))
check(
    "only eligible wires observed",
    sorted(x["dst"] for x in events() if x["kind"] == "submit")
    == ["99900071", "99950074"],
)
with core.tx() as db:
    check(
        "two commitments and one release",
        dict(
            (x["status"], x["n"])
            for x in db.execute(
                "select status,count(*) as n from exposure group by status"
            )
        )
        == {"committed": 2, "released": 1},
    )

other = lab("overseas")


def international(service, key, destination, route):
    job = service.submit(
        key, destination, "International fixture", adapter="jasmin_lab"
    )
    check("verified " + route, service.get(job)["route"] == route)
    run_once(service)

    def done():
        cycle([service])
        return service.get(job)["state"] == "delivered"

    check("receipt " + route, wait(done, 15))
    return job


inbound = international(other, "first", "+231000000001", "gateway-in")
check("other tenant isolated while school suspended", core.get(inbound) is None)
with admin() as db:
    db.execute("update tenants set enabled=true where tenant='school'")
guard.grant(["99900073"])
international(core, "outbound", "+12025550123", "gateway-out")
check(
    "four total eligible transmissions",
    len([e for e in events() if e["kind"] == "submit"]) == 4,
)
