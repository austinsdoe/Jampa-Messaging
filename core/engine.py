"""Internal SMS service. DB login defines tenant. All traffic is synthetic."""

import hashlib
import json
import os
import re
import secrets
import uuid
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class Denied(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Denied(reason)


BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
EXT = set("^{}\\[~]|€\f")


def plan(text):
    need(isinstance(text, str) and 0 < len(text) <= 459, "invalid_length")
    gsm = all(x in BASIC | EXT for x in text)
    if not gsm:
        for i, x in enumerate(text):
            need(
                0 < ord(x) <= 65535 and not 0xD800 <= ord(x) <= 0xDFFF,
                f"unsupported_character_{i}",
            )
    sizes = [2 if gsm and x in EXT else 1 for x in text]
    cap = 160 if gsm else 70
    parts = [0]
    if sum(sizes) > cap:
        cap = 153 if gsm else 67
    for n in sizes:
        if parts[-1] + n > cap:
            parts.append(0)
        parts[-1] += n
    need(len(parts) <= 3, "too_many_parts")
    return ("GSM7" if gsm else "UCS2"), parts


def first(c, sql, *args):
    return c.execute(sql, args).fetchone()


def audit(c, job, event, **values):
    c.execute(
        "insert into history(job,event,details) values(%s,%s,%s)",
        (job, event, Jsonb(values)),
    )


def review(c, job, reason):
    c.execute(
        "insert into review(job,reason) values(%s,%s) on conflict do nothing",
        (job, reason),
    )
    audit(c, job, "review", reason=reason)


def lab(tenant):
    need(tenant in ("school", "overseas"), "unprovisioned")
    password, key = json.loads((Path(os.environ["LABPG"]) / tenant).read_text())
    return Core(
        dict(
            host="127.0.0.1",
            port=15437,
            user=tenant,
            password=password,
            dbname="postgres",
        ),
        key,
    )


class Core:
    def __init__(self, params, key):
        self.params = params
        self.box = Fernet(key)

    @contextmanager
    def tx(self):
        with psycopg.connect(
            **self.params,
            row_factory=dict_row,
            options="-csearch_path=jampa,pg_catalog -clock_timeout=5s",
        ) as c:
            row = first(
                c,
                "select session_user as id,rolsuper,rolbypassrls from pg_roles where rolname=session_user",
            )
            need(
                row["id"] == self.params["user"]
                and not row["rolsuper"]
                and not row["rolbypassrls"],
                "unsafe_login",
            )
            c.execute(
                "select pg_advisory_xact_lock(hashtextextended(session_user::text,0))"
            )
            schema = first(
                c,
                "select to_regclass('jampa.protection') safety,to_regclass('jampa.billing_queue') billing,to_regclass('jampa.api_keys') api",
            )
            need(not schema["api"] or schema["safety"], "Security migration required")
            failure = None
            if schema["safety"]:
                from portal import risk

                c.safety = []
            try:
                with c.transaction():
                    yield c
                    if schema["billing"]:
                        from portal.money import flush

                        flush(c)
            except Denied as exc:
                failure = exc
            if schema["safety"]:
                risk.persist(c)
        if failure is not None:
            raise failure

    def choose(self, c, destination, sender, purpose, template, parts, adapter, limit):
        t = first(c, "select * from tenants")
        need(t and t["enabled"], "suspended")
        p = first(
            c,
            """select * from permissions where destination=%s and sender=%s and purpose=%s and template=%s
           and not suppressed and valid_until>clock_timestamp()+interval '1 second'""",
            destination,
            sender,
            purpose,
            template,
        )
        need(p and p["network"] not in ("", "unknown"), "no_permission")
        traffic = {("LR", "LR"): "domestic"}.get((t["origin"], p["country"]))
        if not traffic:
            traffic = (
                "inbound"
                if p["country"] == "LR"
                else "outbound"
                if t["origin"] == "LR"
                else None
            )
        need(traffic, "unsupported_corridor")
        excluded = {}
        choices = []
        for r in c.execute(
            "select *,valid_from<=clock_timestamp() and valid_until>clock_timestamp()+interval '1 second' as valid from routes order by code,version"
        ):
            reasons = []
            for field, expected in dict(
                origin=t["origin"],
                country=p["country"],
                network=p["network"],
                traffic=traffic,
                sender=sender,
                purpose=purpose,
                currency=t["currency"],
                adapter=adapter,
            ).items():
                if r[field] != expected:
                    reasons.append(field)
            if not r["approved"] or not r["valid"]:
                reasons.append("authority")
            if not r["healthy"]:
                reasons.append("health")
            if r["max_parts"] < parts:
                reasons.append("parts")
            if r["buy"] > r["sell"] * Decimal(".8") or r["sell"] * parts > limit:
                reasons.append("price")
            if reasons:
                excluded[r["code"] + ":" + str(r["version"])] = reasons
            else:
                choices.append(r)
        need(choices, "no_eligible_route")
        r = min(choices, key=lambda x: (x["priority"], x["buy"], x["code"]))
        snapshot = {
            k: str(r[k])
            for k in (
                "code",
                "version",
                "adapter",
                "account",
                "traffic",
                "origin",
                "country",
                "network",
                "sender",
                "purpose",
                "contract",
                "currency",
                "buy",
                "sell",
                "priority",
                "max_parts",
                "valid_from",
                "valid_until",
            )
        }
        snapshot["wire"] = p["wire"]
        return t, snapshot, excluded, r["sell"] * parts

    def submit(
        self,
        key,
        destination,
        text,
        *,
        family="internal",
        sender="JAMPA",
        purpose="service",
        template="notice",
        adapter="sim",
        max_cost="1",
        ttl=600,
    ):
        need(
            isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", key),
            "bad_key",
        )
        need(
            family in ("internal", "batch") and adapter in ("sim", "jasmin_lab"),
            "bad_scope",
        )
        need(type(ttl) is int and 1 < ttl <= 86400, "bad_expiry")
        need(
            isinstance(max_cost, str)
            and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,8})?", max_cost),
            "bad_ceiling",
        )
        encoding, parts = plan(text)
        if adapter == "jasmin_lab":
            need(
                len(parts) == 1 and text.isascii() and encoding == "GSM7",
                "unsupported_wire_profile",
            )
        fp = hashlib.sha256(
            json.dumps(
                [destination, text, sender, purpose, template, adapter, max_cost, ttl]
            ).encode()
        ).digest()
        with self.tx() as c:
            old = first(
                c,
                "select id,fingerprint from messages where family=%s and request_key=%s",
                family,
                key,
            )
            if old:
                need(old["fingerprint"] == fp, "idempotency_conflict")
                return old["id"]
            t, route, excluded, cost = self.choose(
                c,
                destination,
                sender,
                purpose,
                template,
                len(parts),
                adapter,
                Decimal(max_cost),
            )
            if hasattr(c, "safety"):
                from portal import risk

                risk.check(c, destination, route, cost, template)
            used = first(
                c,
                """select coalesce(sum(amount),0) as spent,coalesce(sum(parts) filter(where created>=date_trunc('day',now() at time zone 'UTC') at time zone 'UTC'),0) as volume
            from exposure e join messages m on m.id=e.job and m.tenant=e.tenant where status!='released'""",
            )
            need(
                used["spent"] + cost <= t["cap"]
                and used["volume"] + len(parts) <= t["daily_parts"],
                "limit",
            )
            job = uuid.uuid4()
            token = self.box.encrypt(job.bytes + text.encode())
            c.execute(
                """insert into messages(id,family,request_key,fingerprint,destination,sender,purpose,template,payload,encoding,parts,revision,route,version,snapshot,currency,ceiling,expires,state)
              values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+%s*interval '1 second','queued')""",
                (
                    job,
                    family,
                    key,
                    fp,
                    destination,
                    sender,
                    purpose,
                    template,
                    token,
                    encoding,
                    len(parts),
                    t["revision"],
                    route["code"],
                    int(route["version"]),
                    Jsonb(route),
                    t["currency"],
                    cost,
                    ttl,
                ),
            )
            for i, n in enumerate(parts, 1):
                c.execute(
                    "insert into parts(job,part,units) values(%s,%s,%s)", (job, i, n)
                )
            c.execute(
                "insert into exposure(job,amount,status) values(%s,%s,'reserved')",
                (job, cost),
            )
            c.execute("insert into outbox(job) values(%s)", (job,))
            audit(
                c,
                job,
                "queued",
                excluded=excluded,
                route=route["code"],
                price=str(cost),
            )
            return job

    def get(self, job):
        with self.tx() as c:
            return first(
                c,
                "select id,state,route,version,parts,currency,ceiling,expires from messages where id=%s",
                job,
            )

    def cancel(self, job):
        with self.tx() as c:
            m = first(c, "select state from messages where id=%s", job)
            need(m, "unmatched")
            if m["state"] == "cancelled":
                return
            need(m["state"] in ("queued", "leased"), "handoff_started")
            close(c, job, "cancelled")

    def claim(self, lease=30):
        need(type(lease) is int and 1 <= lease <= 300, "lease")
        with self.tx() as c:
            row = first(
                c,
                """select job from outbox where (due<=clock_timestamp() or exists (select 1 from messages m where m.id=outbox.job and m.expires<=clock_timestamp())) and (owner is null or lease_until<=clock_timestamp())
              order by due,job limit 1 for update skip locked""",
            )
            if not row:
                return
            job = row["job"]
            token = first(
                c,
                """update outbox set generation=generation+1,owner=gen_random_uuid(),lease_until=clock_timestamp()+%s*interval '1 second'
              where job=%s returning job,owner,generation""",
                lease,
                job,
            )
            c.execute("update messages set state='leased' where id=%s", (job,))
            audit(c, job, "leased", generation=token["generation"])
            return token

    def permitted(self, c, m):
        if not m["fresh"]:
            return "expired"
        try:
            t, r, _, cost = self.choose(
                c,
                m["destination"],
                m["sender"],
                m["purpose"],
                m["template"],
                m["parts"],
                m["snapshot"]["adapter"],
                m["ceiling"],
            )
            if hasattr(c, "safety"):
                from portal import risk

                risk.check(c, m["destination"], r, cost, m["template"], m["id"])
        except Denied:
            return "held"
        if r != m["snapshot"] or t["revision"] != m["revision"] or cost != m["ceiling"]:
            return "held"
        budget = first(
            c,
            """select coalesce(sum(amount),0) as n, bool_or(job=%s and status='reserved') as reserved from exposure where status!='released'""",
            m["id"],
        )
        if not budget["reserved"] or budget["n"] > t["cap"]:
            return "held"
        return None

    def begin(self, token):
        with self.tx() as c:
            m = first(
                c,
                """select m.*,m.expires>clock_timestamp()+interval '1 second' as fresh,t.tps from outbox o join messages m on m.id=o.job and o.tenant=m.tenant join tenants t on m.tenant=t.tenant
               where o.job=%s and o.owner=%s and o.generation=%s and lease_until>clock_timestamp() and state='leased' for update of o""",
                token["job"],
                token["owner"],
                token["generation"],
            )
            need(m, "stale_lease")
            job = m["id"]
            blocked = self.permitted(c, m)
            if blocked:
                close(c, job, blocked)
                return
            account = m["snapshot"]["account"]
            cap = first(
                c,
                "select *, greatest(0,extract(epoch from resume_at-clock_timestamp())) as pause from capacity left join backoff using(tenant,account) where account=%s",
                account,
            )
            recent = first(
                c,
                """select coalesce(sum(parts),0) as total,coalesce(sum(parts) filter(where a.account=%s),0) as provider,
                coalesce(sum(parts) filter(where m.destination=%s),0) as recipient
                from attempts a join messages m on m.id=a.job and m.tenant=a.tenant where started>clock_timestamp()-interval '1 second'""",
                account,
                m["destination"],
            )
            if m["parts"] > min(
                m["tps"], cap["per_second"], cap["destination_per_second"]
            ):
                close(c, job, "held")
                return
            if cap["pause"] or any(
                recent[k] + m["parts"] > v
                for k, v in [
                    ("total", m["tps"]),
                    ("provider", cap["per_second"]),
                    ("recipient", cap["destination_per_second"]),
                ]
            ):
                defer_job(c, job, max(1, int(cap["pause"]) + 1))
                return
            try:
                raw = self.box.decrypt(bytes(m["payload"]))
                if raw[:16] != job.bytes:
                    raise InvalidToken
            except InvalidToken:
                close(c, job, "held")
                review(c, job, "invalid_envelope")
                return
            attempt = uuid.uuid4()
            ordinal = first(
                c, "select count(*)+1 as n from attempts where job=%s", job
            )["n"]
            c.execute(
                "insert into attempts(job,attempt,ordinal,generation,account) values(%s,%s,%s,%s,%s)",
                (job, attempt, ordinal, token["generation"], m["snapshot"]["account"]),
            )
            c.execute("delete from outbox where job=%s", (job,))
            c.execute("update messages set state='submitting' where id=%s", (job,))
            audit(c, job, "submitting", attempt=str(attempt))
            return dict(
                job=job,
                attempt=attempt,
                adapter=m["snapshot"]["adapter"],
                wire=m["snapshot"]["wire"],
                body=raw[16:].decode(),
            )

    def finish(self, attempt, outcome, ref=None, backoff=0):
        need(
            outcome
            in ("accepted", "rejected", "temporary", "gateway_queued", "unknown"),
            "bad_outcome",
        )
        if outcome in ("accepted", "gateway_queued"):
            need(isinstance(ref, str) and 0 < len(ref) <= 128, "bad_ref")
        with self.tx() as c:
            a = first(c, "select * from attempts where attempt=%s", attempt)
            need(a, "unmatched")
            job = a["job"]
            if a["outcome"] == outcome:
                if outcome in ("accepted", "gateway_queued"):
                    need(
                        ref
                        == a["carrier_id" if outcome == "accepted" else "gateway_id"],
                        "conflicting_ref",
                    )
                return
            need(a["outcome"] in ("submitting", "unknown", "gateway_queued"), "closed")
            if outcome == "temporary":
                need(a["outcome"] == "submitting", "possible_acceptance")
            if outcome in ("accepted", "gateway_queued"):
                field = "carrier_id" if outcome == "accepted" else "gateway_id"
                other = first(
                    c,
                    f"select job from attempts where account=%s and {field}=%s and attempt<>%s",
                    a["account"],
                    ref,
                    attempt,
                )
                if other:
                    for target in (other["job"], job):
                        review(c, target, "duplicate_provider_id")
                    c.execute(
                        "update attempts set outcome='unknown' where attempt=%s",
                        (attempt,),
                    )
                    c.execute("update messages set state='unknown' where id=%s", (job,))
                    return
            c.execute(
                """update attempts set outcome=%s,carrier_id=coalesce(%s,carrier_id),gateway_id=coalesce(%s,gateway_id) where attempt=%s""",
                (
                    outcome,
                    ref if outcome == "accepted" else None,
                    ref if outcome == "gateway_queued" else None,
                    attempt,
                ),
            )
            audit(c, job, outcome, attempt=str(attempt))
            if outcome == "temporary":
                need(type(backoff) is int and 0 <= backoff <= 86400, "bad_backoff")
                if backoff:
                    c.execute(
                        """insert into backoff(account,resume_at) values(%s,clock_timestamp()+%s*interval '1 second')
                      on conflict(tenant,account) do update set resume_at=greatest(backoff.resume_at,excluded.resume_at)""",
                        (a["account"], backoff),
                    )
                n = a["ordinal"]
                delay = max(
                    backoff, [10, 60, 300, 300][min(n - 1, 3)] + secrets.randbelow(4)
                )
                if n < 4 and first(
                    c,
                    "select 1 from messages where id=%s and expires>clock_timestamp()+%s*interval '1 second'",
                    job,
                    delay + 1,
                ):
                    defer_job(c, job, delay)
                else:
                    close(c, job, "rejected")
                    review(c, job, "retry_exhausted")
            elif outcome == "rejected":
                close(c, job, "rejected")
                c.execute(
                    "update review set closed=clock_timestamp() where job=%s and reason='uncertain'",
                    (job,),
                )
            else:
                c.execute("update messages set state=%s where id=%s", (outcome, job))
                if outcome == "unknown":
                    review(c, job, "uncertain")
                if outcome == "accepted":
                    c.execute(
                        "update exposure set status='committed' where job=%s", (job,)
                    )
                    c.execute(
                        "update review set closed=clock_timestamp() where job=%s and reason='uncertain'",
                        (job,),
                    )
                    reconcile(c, a["account"], ref)

    def recover(self, seconds=60):
        need(type(seconds) is int and seconds >= 0, "bad_interval")
        with self.tx() as c:
            rows = c.execute(
                """update attempts set outcome='unknown' where outcome in ('submitting','gateway_queued')
             and started<clock_timestamp()-%s*interval '1 second' returning job""",
                (seconds,),
            ).fetchall()
            for r in rows:
                c.execute(
                    "update messages set state='unknown' where id=%s", (r["job"],)
                )
                review(c, r["job"], "uncertain")
            return len(rows)

    def receipt(self, account, event, ref, part, result):
        need(
            result in ("delivered", "failed") and type(part) is int and part > 0,
            "bad_receipt",
        )
        with self.tx() as c:
            old = first(
                c,
                "select * from receipts where account=%s and event_id=%s",
                account,
                event,
            )
            if old:
                need(
                    (old["carrier_id"], old["part"], old["result"])
                    == (ref, part, result),
                    "event_conflict",
                )
                return old["disposition"]
            c.execute(
                "insert into receipts(account,event_id,carrier_id,part,result) values(%s,%s,%s,%s,%s)",
                (account, event, ref, part, result),
            )
            reconcile(c, account, ref)
            return first(
                c,
                "select disposition from receipts where account=%s and event_id=%s",
                account,
                event,
            )["disposition"]


def defer_job(c, job, seconds):
    c.execute(
        """insert into outbox(job,due) values(%s,clock_timestamp()+%s*interval '1 second')
       on conflict(tenant,job) do update set owner=null,lease_until=null,due=excluded.due""",
        (job, seconds),
    )
    c.execute("update messages set state='queued' where id=%s", (job,))
    audit(c, job, "deferred", seconds=seconds)


def close(c, job, state):
    c.execute("delete from outbox where job=%s", (job,))
    c.execute("update messages set state=%s where id=%s", (state, job))
    c.execute(
        "update exposure set status='released' where job=%s and status='reserved'",
        (job,),
    )
    audit(c, job, state)
    if state == "held":
        review(c, job, "policy_changed")


def reconcile(c, account, ref):
    a = first(
        c,
        "select job from attempts where account=%s and carrier_id=%s and outcome='accepted'",
        account,
        ref,
    )
    if not a:
        return
    job = a["job"]
    if first(
        c,
        "select 1 from review where job=%s and reason='duplicate_provider_id' and closed is null",
        job,
    ):
        c.execute(
            "update receipts set disposition='review' where account=%s and carrier_id=%s and disposition='unmatched'",
            (account, ref),
        )
        return
    for e in c.execute(
        """select * from receipts where account=%s and carrier_id=%s and disposition='unmatched' order by arrived,event_id""",
        (account, ref),
    ).fetchall():
        p = first(
            c, "select status from parts where job=%s and part=%s", job, e["part"]
        )
        if not p or p["status"] not in ("pending", e["result"]):
            review(c, job, "receipt_conflict")
            status = "review"
        else:
            c.execute(
                "update parts set status=%s where job=%s and part=%s",
                (e["result"], job, e["part"]),
            )
            states = {
                r["status"]
                for r in c.execute("select status from parts where job=%s", (job,))
            }
            status = "applied"
            state = next(iter(states)) if len(states) == 1 else "partial"
            c.execute("update messages set state=%s where id=%s", (state, job))
            audit(c, job, state, part=e["part"])
        c.execute(
            "update receipts set disposition=%s where account=%s and event_id=%s",
            (status, account, e["event_id"]),
        )
