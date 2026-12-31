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
    p, adm, r = [sign(b, user) for user in ("owner", "admin", "reviewer")]

    def visit(page):
        assert page.goto(base + "/billing").ok

    def send(page, label):
        page.get_by_role("button", name=label, exact=True).click()
        assert page.url.endswith("/billing"), page.locator("body").inner_text()[:500]

    visit(p)
    p.fill("[name=payer]", "Synthetic payer")
    p.locator("[name=amount]").first.fill("25")
    send(p, "Request payment")
    assert "Pending" in p.locator("body").inner_text()
    print("PASS customer payment request")
    visit(adm)
    send(adm, "Simulate success")
    p.reload()
    assert "USD 35.00" in p.locator("body").inner_text()
    with p.expect_download() as dl:
        p.get_by_text("Receipt PDF").click()
    assert dl.value.path().read_bytes().startswith(b"%PDF")
    print("PASS admin confirmation and receipt PDF")
    p.locator("[name=amount]").last.fill("2")
    send(p, "Convert to other wallet")
    assert "LRD 380.00" in p.locator("body").inner_text()
    print("PASS USD to LRD exchange")
    adm.get_by_text("Fees, corrections, settlements and close").click()
    adm.fill("[name=amount]", "5")
    adm.get_by_label("Reason and evidence").fill("Test setup contract")
    send(adm, "Request approval")
    visit(r)
    send(r, "Approve")
    p.reload()
    assert "USD 28.00" in p.locator("body").inner_text()
    with p.expect_download() as doc:
        p.get_by_text("Setup PDF", exact=False).click()
    assert doc.value.path().read_bytes().startswith(b"%PDF")
    print("PASS independent service approval and invoice PDF")
    adm.get_by_text("Commercial terms and reseller pricing").click()
    adm.fill("[name=rate]", "192.5")
    adm.get_by_label("Reason for new terms").fill("New fixture rate")
    send(adm, "Submit terms for review")
    r.reload()
    send(r, "Approve")
    p.reload()
    assert "192.5 LRD" in p.locator("body").inner_text()
    print("PASS independently versioned terms")
    p.get_by_text("Dispute payment").click()
    p.get_by_label("Explain the issue").fill("Test inquiry")
    send(p, "Open dispute")
    assert "USD 3.00" in p.locator("body").inner_text()
    print("PASS disputed balance")
    for name, page in [("customer", p), ("admin", adm)]:
        visit(page)
        page.screenshot(path="/tmp/finance-" + name + ".png")
        for w in (360, 700, 1400):
            page.set_viewport_size({"width": w, "height": 850})
            page.locator("main details").evaluate_all(
                "(xs)=>xs.forEach(x=>x.open=true)"
            )
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                name,
                w,
            )
    print("PASS populated customer and admin responsive views")
    b.close()
server.shutdown()
