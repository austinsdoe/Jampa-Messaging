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
    if name == "owner":
        p.screenshot(path="/tmp/portal-login.png")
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
    p = sign(b, "owner")
    p.screenshot(path="/tmp/portal-dash.png")
    assert "94.74%" in p.locator("body").inner_text()
    print("PASS overview")
    p.set_viewport_size({"width": 360, "height": 800})
    p.screenshot(path="/tmp/portal-mobile.png")
    print("PASS 360px summary")
    p.click("#menu")
    p.click('nav a[href="/contacts"]')
    assert "4 contacts" in p.locator("body").inner_text()
    print("PASS mobile navigation")
    p.set_viewport_size({"width": 1400, "height": 960})
    p.goto(base + "/campaigns")
    p.fill("[name=title]", "Staff briefing")
    p.fill("#body", "Hello {name}, briefing at noon.")
    p.locator("[name=phone]").first.check()
    p.get_by_text("Preview campaign").click()
    p.get_by_text("Request approval").click()
    assert "Pending" in p.locator("body").inner_text()
    print("PASS campaign preview and submission")
    a = sign(b, "approver")
    assert a.goto(base + "/approvals").ok
    a.get_by_role("button", name="Approve", exact=True).focus()
    a.keyboard.press("Enter")
    a.wait_for_selector(".tag.approved")
    print("PASS keyboard approval")
    p.reload()
    p.get_by_text("Simulate send").click()
    p.wait_for_selector(".tag.completed")
    print("PASS approved dispatch")
    p.goto(base + "/messages")
    p.locator("tbody a").first.click()
    assert "Event history" in p.locator("body").inner_text()
    other = sign(b, "atlantic")
    assert "N/A" in other.locator("body").inner_text()
    assert other.goto(p.url).status == 404
    print("PASS empty tenant and cross-tenant denial")
    p.goto(base + "/support")
    p.fill("[name=subject]", "Service question")
    p.fill("[name=notes]", "Please review delivery.")
    p.get_by_text("Open case", exact=True).click()
    adm = sign(b, "admin")
    adm.screenshot(path="/tmp/portal-admin.png")
    adm.goto(base + "/support")
    adm.fill("[name=response]", "Reviewed.")
    adm.select_option("[name=status]", "resolved")
    adm.click('button:text("Update case")')
    p.reload()
    assert "Reviewed." in p.locator("body").inner_text()
    print("PASS customer to support resolution")
    adm.goto(base + "/organizations")
    adm.locator("[name=reason]").first.fill("Test stop")
    adm.get_by_text("Stop sending", exact=True).click()
    assert "Waiting for another" in adm.locator("body").inner_text()
    p.goto(base + "/overview")
    assert "Sending suspended" in p.locator("body").inner_text()
    r = sign(b, "reviewer")
    r.goto(base + "/controls")
    r.get_by_text("Authorize resume").click()
    p.reload()
    assert "Sending suspended" not in p.locator("body").inner_text()
    print("PASS independent restart")
    for page in (p, adm):
        for w in (360, 700, 1400):
            page.set_viewport_size({"width": w, "height": 900})
            for href in page.locator("nav a").evaluate_all("(a)=>a.map(x=>x.href)"):
                assert page.goto(href).ok, href
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth"
                ), (w, href)
        print(
            "PASS all navigation and width checks",
            page.locator(".account b").inner_text().splitlines()[0],
        )
    b.close()
server.shutdown()
