import concurrent.futures, json, os, re, statistics, sys, time
from pathlib import Path
import pyotp, requests
from .status import gateway, health, snapshot
from portal.store import ROOT, identity, lab
from portal.money import book

base = "https://127.0.0.1:8443"
tls = Path(os.environ["JAMPA_TLS"])
restore = len(sys.argv) > 1
assert health() == dict(database=True, scheduler=True)
state = Path(os.environ["GATEWAY_STATUS"])
if restore:
    state.unlink(missing_ok=True)
assert not any(gateway().values())


def sample(ts):
    state.write_text(
        json.dumps(
            dict(
                timestamp=ts,
                delivery=ts,
                jasmin=True,
                rabbitmq=True,
                redis=True,
                simulator=True,
            )
        )
    )


sample(time.time() - 800)
assert not any(gateway().values())
sample(time.time())
assert all(gateway().values())
assert not snapshot()["backup"]
assert (
    requests.get(
        base + "/operations", verify=tls / "server.crt", allow_redirects=False
    ).status_code
    == 302
)
with identity() as c:
    assert not c.execute("select * from sessions").fetchone()
with lab("school").tx() as c:
    values = [
        str(book(c, "USD")["wallet"]),
        str(
            c.execute("select id from messages order by created limit 1").fetchone()[
                "id"
            ]
        ),
    ]
    if restore:
        assert values == json.loads((tls / "baseline").read_text())
    else:
        (tls / "baseline").write_text(json.dumps(values))


def sign(name):
    s = requests.Session()
    s.verify = str(tls / "server.crt")
    s.trust_env = False
    r = s.get(base + "/login?check=SyntheticPrivateQuery", timeout=10)
    token = re.search(r'name="csrf" value="([^"]+)"', r.text)[1]
    password, seed, _ = json.loads((ROOT / "accounts.json").read_text())[name]
    if 30 - time.time() % 30 < 2:
        time.sleep(2)
    r = s.post(
        base + "/login",
        data=dict(
            login=name, password=password, otp=pyotp.TOTP(seed).now(), csrf=token
        ),
        timeout=15,
    )
    assert r.url.endswith("/overview"), r.status_code
    cookie = r.headers.get("Set-Cookie", "") + r.history[0].headers.get(
        "Set-Cookie", ""
    )
    assert all(
        x in cookie for x in ("Secure", "HttpOnly", "SameSite=Strict", "__Host-jampa")
    )
    return s


if restore:
    with identity() as c:
        if c.execute("select last_step from members where login='admin'").fetchone()[
            "last_step"
        ] >= int(time.time() // 30):
            time.sleep(30 - time.time() % 30 + 0.1)
admin = sign("admin")
r = admin.get(base + "/operations")
assert r.status_code == 200 and "Infrastructure" in r.text
if not restore:
    assert sign("owner").get(base + "/operations").status_code == 403
    print(
        "PASS stale gateway detection, admin-only infrastructure and secure session cookie"
    )

    def measure(_):
        start = time.monotonic()
        check = requests.get(base + "/ready", timeout=10, verify=tls / "server.crt")
        assert check.json() == {"ready": True}
        return (time.monotonic() - start) * 1000

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        durations = list(pool.map(measure, range(80)))
    print(
        "PASS 80 HTTPS readiness requests, 8 clients, p95 %.1f ms"
        % statistics.quantiles(durations, n=100)[94]
    )
