import os, json, time, pyotp, hashlib, subprocess
from playwright.sync_api import sync_playwright
from ops.status import snapshot
from portal.store import ROOT

assert all(snapshot().values()), snapshot()
with sync_playwright() as p:
    pub = subprocess.check_output(
        [
            "openssl",
            "x509",
            "-in",
            str(ROOT.parents[2] / "tls/server.crt"),
            "-pubkey",
            "-noout",
        ]
    )
    der = subprocess.check_output(
        ["openssl", "pkey", "-pubin", "-outform", "der"], input=pub
    )
    import base64

    pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
    b = p.chromium.launch(
        executable_path=os.environ["CHROMIUM"],
        args=["--no-sandbox", "--ignore-certificate-errors-spki-list=" + pin],
    )
    page = b.new_page(viewport={"width": 1440, "height": 960})
    url = "https://127.0.0.1:8443"
    page.goto(url + "/login")
    pw, seed, _ = json.loads((ROOT / "accounts.json").read_text())["admin"]
    page.fill("[name=login]", "admin")
    page.fill("[name=password]", pw)
    if time.time() % 30 > 28:
        time.sleep(2.1)
    page.fill("[name=otp]", pyotp.TOTP(seed).now())
    page.click("button[type=submit],.signin button")
    page.goto(url + "/operations")
    assert page.get_by_text("Healthy", exact=True).count() == 9
    print("PASS administrator sees all nine healthy platform indicators", flush=True)
    page.screenshot(path=os.environ["SCREENSHOT"])
    for w in [360, 768, 1440]:
        page.set_viewport_size({"width": w, "height": 920})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    print("PASS desktop tablet mobile infrastructure views", flush=True)
    b.close()
