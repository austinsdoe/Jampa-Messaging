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


def act(p, op):
    form = p.locator(f'form[action="/action/security_{op}"]').first
    form.locator('[name="reason"]').fill("Synthetic incident 104")
    form.locator("button").click()
    assert p.url.endswith("/security"), p.locator("main").inner_text()[:120]


with sync_playwright() as pw:
    b = pw.chromium.launch(
        executable_path=os.getenv("CHROMIUM", "/usr/bin/chromium"),
        args=["--no-sandbox"],
    )
    p = sign(b, "owner")
    admin = sign(b, "admin")
    p.get_by_role("link", name="Security center").click()
    p.get_by_text("Report abuse", exact=True).click()
    act(p, "report")
    act(p, "investigating")
    assert "investigating" in p.locator("main").inner_text().lower()
    print("PASS owner reports and investigates abuse")
    p.screenshot(path="/tmp/jampa-security.png")
    act(p, "freeze")
    assert p.locator(".metrics").get_by_text("Frozen").is_visible()
    print("PASS emergency freeze")
    p.get_by_text("Propose policy or restore sending").click()
    p.select_option("[name=mode]", "enabled")
    p.fill("[name=daily]", "12.00")
    act(p, "propose")
    assert p.locator('form[action="/action/security_approve"]').count() == 0
    admin.goto(base + "/security")
    act(admin, "approve")
    assert "12.00 limit" in admin.locator(".metrics").inner_text()
    print("PASS independent admin restores sending and updates ceiling")
    p.reload()
    act(p, "contained")
    admin.reload()
    act(admin, "resolved")
    assert "Resolved" in admin.locator("main").inner_text()
    print("PASS review, containment and closure")
    for page in [p, admin]:
        for width in (360, 740, 1400):
            page.set_viewport_size({"width": width, "height": 920})
            page.locator("main details").evaluate_all(
                "(xs)=>xs.forEach(x=>x.open=true)"
            )
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                width
            )
    print("PASS owner and administrator responsive security views")
    b.close()
server.shutdown()
