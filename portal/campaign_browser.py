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
    import io
    import openpyxl
    from .app import schedule

    def click(page, name):
        page.get_by_role("button", name=name, exact=True).click()
        assert "/action/" not in page.url, page.locator("body").inner_text()[:300]

    p = sign(b, "owner")
    a = sign(b, "approver")
    p.goto(base + "/contacts")
    p.locator("summary").filter(has_text="Import CSV").click()
    wb = openpyxl.Workbook()
    wb.active.append(["phone", "name", "tag", "county", "birthday"])
    wb.active.append(["+12025550155", "Fictional member", "gold", "Bong", "2000-03-01"])
    buf = io.BytesIO()
    wb.save(buf)
    p.set_input_files(
        "input[type=file]",
        dict(
            name="upload.xlsx",
            mimeType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            buffer=buf.getvalue(),
        ),
    )
    click(p, "Preview import")
    assert "Ready" in p.locator("body").inner_text()
    p.locator('form[action="/action/import"] [name=category]').fill("Members")
    p.locator('form[action="/action/import"] [name=evidence]').fill("Fictional")
    click(p, "Import ready rows")
    assert "5 contacts" in p.locator("body").inner_text()
    print("PASS Excel upload, preview and confirmation")
    p.goto(base + "/studio")
    p.get_by_text("Submit a template").click()
    p.locator('form[action="/action/studio_template"] [name=title]').fill(
        "Meeting reminder"
    )
    p.locator("[name=body]").fill("Hello {name}, the team meets on Friday.")
    click(p, "Submit template")
    a.goto(base + "/studio")
    click(a, "Approve template")
    print("PASS independent template approval")
    p.reload()
    p.locator("#compose-run [name=title]").fill("Staff briefing")
    p.locator("#compose-run [name=version]").select_option(index=1)
    p.get_by_text("Recurrence and delivery limits").click()
    p.fill("[name=start]", "0")
    p.fill("[name=stop]", "24")
    p.fill("[name=budget]", "2.00")
    click(p, "Preview audience")
    assert "Hello Aminata" in p.locator("body").inner_text()
    click(p, "Request run approval")
    a.reload()
    click(a, "Approve run")
    print("PASS personalized preview and independent campaign approval")
    p.goto(base + "/inbox")
    p.get_by_text("Simulate inbound SMS").click()
    p.fill("[name=event]", "lab-stop-1")
    p.fill("[name=phone]", "+231000000001")
    p.fill("[name=text]", " Stop ")
    click(p, "Receive message")
    assert "Closed" in p.locator("body").inner_text()
    p.screenshot(path="/tmp/phase9-inbox.png")
    print("PASS STOP before scheduled handoff")
    p.goto(base + "/studio")
    with p.expect_response(lambda res: "live=1" in res.url, timeout=12000):
        schedule()
    p.wait_for_function(
        'document.querySelector(\'[data-total="delivered"]\').textContent==="3"'
    )
    p.reload()
    assert "2 excluded" in p.locator("body").inner_text()
    p.screenshot(path="/tmp/phase9-studio.png")
    p.get_by_text("Campaign activity", exact=True).evaluate("e=>e.scrollIntoView()")
    p.screenshot(path="/tmp/phase9-report.png")
    print("PASS polling and simulated delivery counts")
    with p.expect_download() as export:
        p.get_by_text("Export CSV", exact=True).click()
    assert "margin" in export.value.path().read_text()
    print("PASS campaign financial export")
    for path in ("inbox", "studio", "contacts"):
        p.goto(base + "/" + path)
        for w in [360, 700, 1400]:
            p.set_viewport_size({"width": w, "height": 900})
            p.locator("main details").evaluate_all("(xs)=>xs.forEach(x=>x.open=true)")
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                path,
                w,
            )
    print("PASS responsive contact, inbox and studio screens")
    b.close()
server.shutdown()
