"""Internal identities and tenant-bound portal operations."""

import hashlib
import json
import os
import re
import secrets
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import phonenumbers
import psycopg
import pyotp
from cryptography.fernet import Fernet
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash

from . import money
from core.engine import Core, Denied, audit, first, lab, need, plan

ROOT = Path(os.environ["LABPG"])
ORGS = {"school": "Monrovia Academy", "overseas": "Atlantic Services"}
ROLES = ["owner", "operator", "approver", "analyst", "finance", "developer"]


def now():
    return datetime.now(timezone.utc)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def vault():
    return Fernet((ROOT / "desk.key").read_bytes())


def identity():
    return psycopg.connect(
        host="127.0.0.1",
        port=15437,
        user="desk_svc",
        dbname="postgres",
        password=(ROOT / "desk.pass").read_text(),
        row_factory=dict_row,
        options="-csearch_path=desk,pg_catalog -clock_timeout=5s",
    )


def log(c, t, u, a, s=""):
    c.execute(
        "insert into events(tenant,actor,action,subject) values(%s,%s,%s,%s)",
        (t, u, a, str(s)[:120]),
    )


def normalize(raw):
    s = raw.strip()
    if re.fullmatch(r"\+23100000000[123]", s):
        return s
    try:
        n = phonenumbers.parse(s, None if s.startswith("+") else "LR")
        if phonenumbers.is_possible_number(n):
            return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    raise Denied("Enter a valid international or Liberian number.")


class Bound(Core):
    """Reuse the existing tenant transaction for the entire approved batch."""

    def __init__(self, core, c):
        self.params, self.box, self.c = core.params, core.box, c

    @contextmanager
    def tx(self):
        yield self.c


def preview(core, c, body, phones):
    need(
        0 < len(body) <= 459 and 0 < len(phones) <= 10000,
        "Select recipients and enter a message.",
    )
    need(
        not re.search(r"https?://|www\.|[{}]", body.replace("{name}", ""), re.I),
        "Use only {name} and omit links.",
    )
    people = {
        r["phone"]: r["label"]
        for r in c.execute(
            "select phone,label from contacts where phone=any(%s)", (phones,)
        )
    }
    contract = money.terms(c)
    rows = []
    for phone in sorted(set(phones)):
        try:
            need(phone in people, "Missing contact")
            text = body.replace("{name}", people[phone])
            enc, parts = plan(text)
            t, r, _, cost = core.choose(
                c,
                phone,
                "JAMPA",
                "service",
                "notice",
                len(parts),
                "sim",
                Decimal("100"),
            )
            rows.append(
                dict(
                    phone=phone,
                    hash=digest(text),
                    revision=t["revision"],
                    route=r["code"],
                    version=r["version"],
                    policy=digest(json.dumps(r, sort_keys=True)),
                    parts=len(parts),
                    encoding=enc,
                    cost=str(cost),
                    charge={
                        k: str(v)
                        for k, v in money.quote(
                            contract, r["buy"], r["sell"], len(parts)
                        ).items()
                        if k in ("total", "version", "currency")
                    },
                )
            )
        except Denied as exc:
            rows.append(dict(phone=phone, reason=str(exc)))
    return rows


def dispatch(c, core, d, auth):
    # Only the local simulator can be selected. Roll back the batch if a check fails.
    need(
        d["status"] == "approved" and d["reviewer"] != d["author"],
        "Independent approval required.",
    )
    need(d["due"] <= now() < d["expires"], "Outside the approved window.")
    for who, roles in [
        (d["reviewer"], ("approver", "owner")),
        (d["author"], ("operator", "owner")),
    ]:
        account = first(
            auth,
            "select * from members where login=%s and tenant=%s and active for share",
            who,
            core.params["user"],
        )
        need(
            account
            and account["role"] in roles
            and account["version"] == d["snapshot"]["versions"][who],
            "Team access changed. Create a new review.",
        )
    body = core.box.decrypt(bytes(d["body"])).decode()
    approved = [x for x in d["snapshot"]["rows"] if "reason" not in x]
    current = preview(core, c, body, [x["phone"] for x in approved])
    need(
        approved == current,
        "Contact, permission or price changed. Create a new review.",
    )
    bound = Bound(core, c)
    for index, row in enumerate(current):
        label = first(c, "select label from contacts where phone=%s", row["phone"])[
            "label"
        ]
        job = bound.submit(
            f"{d['id'].hex}-{index}",
            row["phone"],
            body.replace("{name}", label),
            family="batch",
            max_cost=row["cost"],
        )
        money.flush(c)
        # Complete only this campaign's own work. Do not consume unrelated queue entries.
        lease = first(
            c,
            """update outbox set owner=gen_random_uuid(),generation=generation+1,lease_until=now()+interval '1 minute'
          where job=%s and owner is null returning job,owner,generation""",
            job,
        )
        need(lease, "Queue entry unavailable.")
        c.execute("update messages set state='leased' where id=%s", (job,))
        a = bound.begin(lease)
        need(
            a and a["adapter"] == "sim",
            "Capacity unavailable. Retry the approved batch later.",
        )
        ref = uuid.uuid4().hex
        bound.finish(a["attempt"], "accepted", ref)
        for part in range(1, row["parts"] + 1):
            bound.receipt(
                f"{core.params['user']}-{row['route']}",
                ref + str(part),
                ref,
                part,
                "delivered",
            )
        money.flush(c)
        audit(c, job, "campaign", campaign=str(d["id"]))
    c.execute("update drafts set status='completed' where id=%s", (d["id"],))
    return len(current)


def setup():
    from psycopg import sql

    from core.fixture import admin

    secret = secrets.token_urlsafe(32)
    (ROOT / "desk.pass").write_text(secret)
    (ROOT / "desk.key").write_bytes(Fernet.generate_key())
    (ROOT / "session.key").write_bytes(secrets.token_bytes(32))
    with admin() as c:
        c.execute(
            sql.SQL("create role desk_svc login password {}").format(
                sql.Literal(secret)
            )
        )
        c.execute(Path("portal/003.sql").read_text())
    credentials = {}
    with identity() as c:
        for login, tenant, role in [(r, "school", r) for r in ROLES] + [
            ("atlantic", "overseas", "owner"),
            ("admin", "platform", "admin"),
            ("reviewer", "platform", "admin"),
            ("support", "platform", "support"),
        ]:
            pw = secrets.token_urlsafe(16)
            seed = pyotp.random_base32()
            rescue = secrets.token_urlsafe(20)
            credentials[login] = [pw, seed, rescue]
            c.execute(
                "insert into members(login,tenant,role,password,seed,recovery) values(%s,%s,%s,%s,%s,%s)",
                (
                    login,
                    tenant,
                    role,
                    generate_password_hash(pw),
                    vault().encrypt(seed.encode()).decode(),
                    digest(rescue),
                ),
            )
    (ROOT / "accounts.json").write_text(json.dumps(credentials))
    for tenant in ORGS:
        core = lab(tenant)
        with core.tx() as c:
            for phone, name in [
                ("+231000000001", "Aminata"),
                ("+231000000002", "Joseph"),
                ("+231000000003", "Martha"),
                ("+12025550123", "Sandra"),
            ]:
                c.execute(
                    "insert into contacts(phone,label,category,evidence) values(%s,%s,'Staff','Synthetic fixture')",
                    (phone, name),
                )
            if tenant != "school":
                continue
            b = Bound(core, c)
            for i in range(100):
                b.submit(
                    f"demo-{i}", "+23100000000" + str(1 + i % 3), "Practice notice"
                )
                a = b.begin(b.claim())
                ref = "test-" + str(i)
                if i % 20 == 19:
                    b.finish(a["attempt"], "rejected")
                else:
                    b.finish(a["attempt"], "accepted", ref)
                    if i % 20 != 18:
                        b.receipt("school-local", ref, ref, 1, "delivered")
    with admin() as c:
        c.execute("""update messages set created=created-interval '1 day'*(case when n<9 then 6 when n<24 then 5 when n<36 then 4 when n<56 then 3 when n<68 then 2 when n<85 then 1 else 0 end)
            from (select id as key,row_number() over(order by created)-1 n from messages) x where id=x.key""")
        c.execute(
            "update history h set stamp=m.created from messages m where m.id=h.job"
        )
        c.execute(
            "update attempts a set started=m.created from messages m where m.id=a.job"
        )


if __name__ == "__main__":
    setup()
