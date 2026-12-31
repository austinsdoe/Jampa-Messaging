"""Real PostgreSQL campaign volume run, disposable synthetic fixtures only."""

import time
from . import audience, broadcast as b, studio, money
from .store import identity, lab, first
from .spec import session_for, post, query
from core.fixture import admin


def main():
    start = time.monotonic()
    core = lab("school")
    raw = (
        "phone,name,county,company\n"
        + "".join(
            f"+2310000{i:05d},Example {i},Bong,Test\n" for i in range(10000, 20000)
        )
    ).encode()
    query("truncate contacts")
    with core.tx() as c:
        key = audience.preview(c, raw, "volume.csv", "phone", "name", "owner")
        added = audience.commit(c, str(key), "owner", "Bulk", "Synthetic lab")
        assert added == 10000, added
    print("PASS imported 10000 unique synthetic contacts", flush=True)
    with admin() as db:
        db.execute(
            """insert into permissions select tenant,phone,'LR','fixture','JAMPA','service','notice',now()+interval '1 day',false,'99900071' from contacts where tenant='school' order by phone limit 1000"""
        )
        db.execute(
            "update journal set amount=30 where ref='demo-opening' and tenant='school'"
        )
    user, reviewer = session_for("owner"), session_for("approver")
    assert (
        post(
            user, "studio_template", title="Bulk", body="Hello {name} in {county}"
        ).status_code
        == 302
    )
    version = str(query("select id from content_versions"))
    assert post(reviewer, "studio_accept", id=version).status_code == 302
    res = post(
        user,
        "studio_create",
        title="Qualification",
        version=version,
        repeat="once",
        zone="Africa/Monrovia",
        start="0",
        stop="24",
        daily="3",
        budget="25",
        category="Bulk",
    )
    assert res.status_code == 302, res.data[:200]
    ref = res.location.split("=")[1]
    assert post(user, "studio_submit", id=ref).status_code == 302
    assert post(reviewer, "studio_approve", id=ref).status_code == 302
    print(
        "PASS preview and approval in",
        round(time.monotonic() - start, 2),
        "seconds since start",
        flush=True,
    )
    for n in range(25):
        with identity() as a, core.tx() as c:
            b.tick(c, a, core)
            w = b.load(c, ref)
            assert w["state"] in ("running", "completed"), w["note"]
        if n % 5 == 4:
            print("Committed batches", n + 1, flush=True)
    with core.tx() as c:
        b.tick(c, None, core)
        r = studio.report(c)[0]
        assert (
            r["sent"],
            r["delivered"],
            r["excluded"],
            r["charged"],
            r["margin"],
        ) == (1000, 1000, 9000, 20, 9), r
        assert money.book(c, "USD")["wallet"] == 10
        assert (
            first(c, "select count(*) n from finance_events where kind='invoice'")["n"]
            == 1000
        )
    print(
        "PASS 1000 simulated deliveries, 9000 exclusions, 1000 invoices, USD 20 charged, USD 9 contribution"
    )
    print(
        "End-to-end seconds excluding setup and scheduler sleeps",
        round(time.monotonic() - start, 2),
    )


if __name__ == "__main__":
    main()
