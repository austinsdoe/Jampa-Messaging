import os
from flask import g, render_template, abort
from werkzeug.middleware.proxy_fix import ProxyFix
from portal.app import app, pages, titles
from .status import health, snapshot

if os.environ.get("JAMPA_PILOT") != "1":
    raise RuntimeError("Use the isolated pilot launcher")
app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_NAME="__Host-jampa")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
pages["admin"] += " operations"
titles["operations"] = "Infrastructure"


@app.get("/ready")
def ready():
    ok = all(health().values())
    return {"ready": ok}, 200 if ok else 503


@app.get("/operations")
def operations():
    if g.role != "admin":
        abort(403)
    with g.core.tx() as c:
        counts = c.execute("""select (select count(*) from outbox) pending,
        (select count(*) from messages where state='unknown') uncertain,
        (select count(*) from safety_cases where status!='resolved') incidents,
        (select count(*) from routes where approved and valid_until>now() and healthy) routes""").fetchone()
    return render_template(
        "operations.html",
        page="operations",
        title="Infrastructure",
        checks=snapshot(),
        counts=counts,
    )
