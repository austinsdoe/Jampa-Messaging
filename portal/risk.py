"""Tenant-local SMS controls. Caller owns the transaction and tenant lock."""

from decimal import Decimal
from core.engine import Denied, first, need

WEIGHTS = {
    "Emergency freeze": 100,
    "OTP pumping": 45,
    "Prefix burst": 35,
    "Recipient burst": 25,
    "Spend limit": 40,
    "Destination blocked": 30,
    "Revoked key": 30,
    "API network": 25,
    "API scope": 10,
    "API rate": 15,
    "OTP limit": 20,
    "Verification failures": 25,
    "Spend warning": 10,
    "Account locked": 35,
    "Session changed": 35,
    "Account recovery": 15,
    "New sign-in source": 10,
    "Abuse report": 20,
    "Unverified OTP surge": 45,
}


def record(c, actor, kind, subject, note=""):
    c.execute(
        "insert into safety_log(actor,kind,subject,note) values(%s,%s,%s,%s)",
        (actor, kind, str(subject), note),
    )


def signal(c, rule):
    c.safety.append(rule)


def persist(c):
    # Signals survive rollback of the business operation, including a batch savepoint.
    for rule in c.safety:
        case = first(
            c,
            """insert into safety_cases(rule,severity) values(%s,%s)
        on conflict(tenant,rule) where status!='resolved' do update set
        hits=safety_cases.hits+1,touched=clock_timestamp(),status=case when safety_cases.status='contained' then 'investigating' else safety_cases.status end
        returning id""",
            rule,
            WEIGHTS[rule],
        )
        record(c, "monitor", rule, case["id"])


def usage(c, phone):
    return first(
        c,
        """select coalesce(sum(m.ceiling) filter(where e.status!='released'),0) usd,
    count(*) filter(where m.destination=%s and m.created>clock_timestamp()-interval '60 seconds') recipient,
    count(*) filter(where left(m.destination,7)=left(%s,7) and m.created>clock_timestamp()-interval '60 seconds') prefix,
    count(*) filter(where m.template='verification' and left(m.destination,7)=left(%s,7) and m.created>clock_timestamp()-interval '10 minutes') otp
    from messages m join exposure e on m.id=e.job and m.tenant=e.tenant
    where m.created>clock_timestamp()-interval '24 hours' or e.status='reserved'""",
        phone,
        phone,
        phone,
    )


def check(c, phone, route, cost, template, job=None):
    p = first(c, "select * from protection")
    need(p and route["currency"] == "USD", "Security policy unavailable")

    def deny(rule):
        if rule != "Emergency freeze" or not first(
            c, "select 1 from safety_cases where rule=%s and status!='resolved'", rule
        ):
            signal(c, rule)
        raise Denied("Security hold · " + rule)

    if p["frozen"]:
        deny("Emergency freeze")
    if route["country"] not in p["countries"] or any(
        phone.startswith(x) for x in p["blocked"]
    ):
        deny("Destination blocked")
    if job and first(
        c,
        """select 1 from api_jobs j where job=%s and not exists
        (select from api_keys k where k.family=j.family and active)""",
        job,
    ):
        deny("Revoked key")
    used = usage(c, phone)
    add = 0 if job else 1
    if used["usd"] + cost * add > p["daily"]:
        deny("Spend limit")
    if used["recipient"] + add > p["per_number"]:
        deny("Recipient burst")
    if used["prefix"] + add > p["per_prefix"]:
        deny("Prefix burst")
    if template == "verification":
        if used["otp"] + add > p["otp"]:
            deny("OTP pumping")
        if (
            not job
            and first(
                c,
                """select count(*)>=10 and count(*) filter(where consumed)*10<count(*) surge
        from challenges where created between clock_timestamp()-interval '30 minutes' and clock_timestamp()-interval '5 minutes'""",
            )["surge"]
        ):
            deny("Unverified OTP surge")
    if not job and used["usd"] < p["daily"] * Decimal(".8") <= used["usd"] + cost:
        signal(c, "Spend warning")
