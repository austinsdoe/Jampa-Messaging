"""Install synthetic, non-routable fixtures into the disposable Phase 5 cluster."""

import json
import os
import secrets
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet
from psycopg import sql


def admin():
    if (
        not os.environ.get("LABPG", "").startswith("/tmp/jampapg.")
        or os.environ.get("PGPASSFILE") != os.environ["LABPG"] + "/pass"
    ):
        raise RuntimeError("run core/lab.sh only")
    return psycopg.connect(
        host="127.0.0.1",
        port=15437,
        dbname="postgres",
        options="-csearch_path=jampa,pg_catalog",
    )


def setup():
    with admin() as db:
        for tenant, origin in [("school", "LR"), ("overseas", "US")]:
            password = secrets.token_urlsafe(32)
            (Path(os.environ["LABPG"]) / tenant).write_text(
                json.dumps([password, Fernet.generate_key().decode()])
            )
            db.execute(
                sql.SQL(
                    "create role {} login password {} in role jampa_runtime"
                ).format(sql.Identifier(tenant), sql.Literal(password))
            )
            db.execute(
                "insert into tenants values(%s,%s,true,1,'USD',100,20000,5000)",
                (tenant, origin),
            )
            for number, country, wire in [
                ("+231000000001", "LR", "99900071"),
                ("+231000000002", "LR", "99900072"),
                ("+12025550123", "US", "99900073"),
                ("+231000000003", "LR", "99950074"),
            ]:
                db.execute(
                    """insert into permissions values(%s,%s,%s,'fixture','JAMPA','service','notice',now()+interval '1 day',false,%s)""",
                    (tenant, number, country, wire),
                )
            for code, src, country, traffic, buy, sell, adapter in [
                ("local", "LR", "LR", "domestic", ".01", ".02", "sim"),
                ("backup", "LR", "LR", "domestic", ".015", ".03", "sim"),
                ("in", "US", "LR", "inbound", ".045", ".06", "sim"),
                ("out", "LR", "US", "outbound", ".04", ".07", "sim"),
                ("gateway-in", "US", "LR", "inbound", ".04", ".07", "jasmin_lab"),
                ("gateway-out", "LR", "US", "outbound", ".04", ".07", "jasmin_lab"),
                ("gateway", "LR", "LR", "domestic", ".02", ".04", "jasmin_lab"),
            ]:
                db.execute(
                    "insert into capacity values(%s,%s,1000,500)",
                    (tenant, tenant + "-" + code),
                )
                db.execute(
                    """insert into routes values(%s,%s,1,%s,%s,'fixture',%s,'JAMPA','service',%s,%s,
                    'LAB-ONLY',true,true,now()-interval '1 day',now()+interval '1 day','USD',%s,%s,3,1)""",
                    (
                        tenant,
                        code,
                        src,
                        country,
                        traffic,
                        tenant + "-" + code,
                        adapter,
                        buy,
                        sell,
                    ),
                )


if __name__ == "__main__":
    setup()
