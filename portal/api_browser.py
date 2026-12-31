import json
import logging
import os
import threading
import time

import pyotp
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from .app import app
from .store import ROOT

logging.getLogger("werkzeug").setLevel(logging.ERROR)
server = make_server("127.0.0.1", 5086, app, threaded=True)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:5086"
creds = json.loads((ROOT / "accounts.json").read_text())


def sign(browser, name, w=1400):
    p = browser.new_page(viewport={"width": w, "height": 960})
    p.set_default_timeout(5000)
    p.goto(base + "/login")
    pw, seed, _ = creds[name]
    p.fill("[name=login]", name)
    p.fill("[name=password]", pw)
    remaining = 30 - time.time() % 30
    if remaining < 3:
        time.sleep(remaining + 0.05)
    p.fill("[name=otp]", pyotp.TOTP(seed).now())
    p.click("button[type=submit],.signin button")
    assert p.url.endswith("overview"), p.locator("body").inner_text()[:300]
    return p


with sync_playwright() as pw:
    b = pw.chromium.launch(
        executable_path=os.getenv("CHROMIUM", "/usr/bin/chromium"),
        args=["--no-sandbox"],
    )
    p = sign(b, "developer")
    p.goto(base + "/integrations")
    p.wait_for_selector("#operation option", state="attached")
    assert p.locator("#operation option").count() == 11
    p.screenshot(path="/tmp/api-console.png")
    p.get_by_text("Create sandbox key").click()
    p.fill("[name=label]", "Orders")
    for scope in (
        "messages:read",
        "messages:write",
        "usage:read",
        "hooks:manage",
        "otp:write",
    ):
        p.locator(f'input[value="{scope}"]').check()
    p.get_by_text("Issue key").click()
    token = p.locator("#issued").inner_text()
    assert token.startswith("jmp_test_")
    p.goto(base + "/integrations")
    assert token not in p.content()
    print("PASS scoped key creation and masking")
    p.fill("#bearer", token)

    def call(i, expected, ref=None):
        p.select_option("#operation", str(i))
        if ref:
            p.fill("#resource", ref)
        with p.expect_response(lambda r: "/v1/" in r.url) as info:
            p.click("#execute")
        r = info.value
        assert r.status == expected, (r.status, r.text()[:130])
        return r.json()

    call(8, 201)
    assert call(9, 200)["items"]
    print("PASS subscription management")
    q = call(0, 201)
    assert q["total"] == "0.02"
    msg = call(1, 202)
    assert call(3, 200, msg["id"])["status"] == "queued"
    assert len(call(4, 200)["items"]) == 1
    print("PASS explorer quote, queue, status and usage")
    call(5, 403)
    print("PASS restricted wallet access")
    otp = call(6, 202)
    p.fill('form[action="/action/api_inbox"] [name=id]', otp["id"])
    p.get_by_text("Read test code").click()
    code = p.locator("#issued").inner_text()
    assert len(code) == 6
    p.fill("#bearer", token)
    p.select_option("#operation", "7")
    p.fill("#resource", otp["id"])
    payload = json.loads(p.input_value("#payload"))
    p.fill("#payload", json.dumps(dict(payload, code=code)))
    with p.expect_response(lambda r: "/checks" in r.url) as info:
        p.click("#execute")
    assert info.value.json()["verified"]
    print("PASS verification via simulated inbox")
    p.goto(base + "/integrations")
    p.get_by_text("Rotate", exact=True).click()
    assert p.locator("#issued").inner_text() != token
    p.get_by_text("Revoke", exact=True).click()
    assert p.locator("#issued").count() == 0
    print("PASS rotation and revocation")
    for width in [360, 700, 1400]:
        p.set_viewport_size({"width": width, "height": 900})
        p.locator("main details").evaluate_all("(xs)=>xs.forEach(x=>x.open=true)")
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth"), width
    print("PASS responsive explorer and delivery history")
    b.close()
server.shutdown()
