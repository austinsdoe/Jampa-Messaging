"""Web boundary for offline billing."""

import csv
import io
import re
import secrets
import textwrap
from flask import abort, g, render_template, request, Response
from reportlab.pdfgen.canvas import Canvas
from . import money as m
from .store import ORGS, ROOT
from core.engine import need


def action(c, op, val):
    actor = g.user
    if op not in ("fund", "exchange", "dispute") and g.role != "admin":
        abort(403)
    if op in ("fund", "exchange", "dispute") and g.staff:
        abort(403)
    if op == "upload":
        f = request.files.get("file")
        need(f, "Select the supplier file.")
        m.ingest(c, f.read(1000001), actor)
        return "Supplier detail checked."
    if op == "check":
        m.reconcile(c)
        return "Reconciliation complete."
    ref = val("id")
    need(re.fullmatch("[a-z0-9]{32}", ref), "Invalid reference.")
    if op == "fund":
        m.pending(
            c,
            ref,
            actor,
            val("source"),
            val("currency"),
            val("amount"),
            val("payer", 80),
        )
        return "Pending simulation by an administrator."
    if op == "simulate":
        row = m.get(c, "pending", ref)
        need(row, "Payment unavailable.")
        key = (ROOT / "payment.key").read_bytes()
        evidence, sig = m.simulate(row, val("result"), key)
        m.verify(c, row, evidence, sig, key, actor)
        return "Simulated notification processed."
    if op == "exchange":
        m.exchange(c, ref, actor, val("currency"), val("amount"), val("version"))
        return "Conversion recorded."
    if op == "dispute":
        need(m.get(c, "confirmed", ref), "Unknown payment.")
        m.dispute(c, ref, actor, val("reason"))
        return "Payment held for review."
    if op == "decide":
        m.decide(c, ref, actor, val("decision"))
        return "Decision recorded."
    if op == "propose":
        kind = val("kind")
        x = (
            {k: val(k) for k in m.terms(c) if k not in ("expires", "version")}
            if kind == "terms"
            else {k: val(k, 128, True) for k in ("link", "label", "currency", "amount")}
        )
        m.propose(c, ref, actor, kind, x, val("reason"))
        return "Submitted for independent review."
    abort(403)


def report(name, lines):
    out = io.BytesIO()
    pdf = Canvas(out, pagesize=(595, 842))
    for i in range(0, len(lines), 43):
        pdf.setFillColorRGB(0.04, 0.19, 0.24)
        pdf.rect(0, 761, 595, 81, fill=1, stroke=0)
        pdf.setFillColorRGB(1, 1, 1)
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawString(38, 800, "Jampa Messaging    /    " + name)
        pdf.setFont("Helvetica", 10)
        pdf.drawString(
            38, 780, "Jampa Technologies   |   Monrovia, Liberia   |   SIMULATION ONLY"
        )
        pdf.setFillColorRGB(0.04, 0.19, 0.24)
        pdf.setFont("Courier", 9)
        for j, line in enumerate(lines[i : i + 43]):
            pdf.drawString(38, 733 - j * 16, line)
        pdf.drawString(38, 24, f"{ORGS[g.org]}   /   UTC   /   {i // 43 + 1}")
        pdf.showPage()
    pdf.save()
    return Response(
        out.getvalue(),
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
    )


def download(name, fields, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(fields)
    for row in rows:
        w.writerow(
            [
                ("'" if str(row[k]).lstrip().startswith(("=", "+", "-", "@")) else "")
                + str(row[k])
                for k in fields
            ]
        )
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


def dashboard(c, data):
    admin = g.role == "admin"
    t = m.terms(c)
    books = {cc: m.book(c, cc) for cc in m.CC}
    docs = m.documents(c)
    payments = m.feed(c, "pending")
    for p in payments:
        p["state"] = m.payment_state(c, p["ref"])
    ledger = c.execute("select * from journal order by seq desc").fetchall()
    if not admin:
        ledger = [
            x
            for x in ledger
            if {x["debit"], x["credit"]}
            & {"wallet", "reserved", "disputed", "clearing"}
        ]
    mode = request.args.get("export")
    ref = request.args.get("ref")
    if mode == "supplier":
        if not admin:
            abort(403)
        return download("expected", m.FIELDS, m.supplier(c))
    if mode == "csv":
        return download(
            "journal",
            "seq posted ref currency debit credit amount actor".split(),
            ledger,
        )
    if mode in ("invoice", "receipt", "statement"):
        lines = ["Customer   " + ORGS[g.org], "Workspace  " + g.org, ""]
        if mode == "statement":
            lines.append("All activity through " + str(m.now()))
            for cc, b in books.items():
                lines.append(
                    cc
                    + "   "
                    + "   ".join(
                        k + " " + str(b[k]) for k in ("wallet", "reserved", "disputed")
                    )
                )
                if admin:
                    lines.extend(
                        f"{cc} {k} {b[k]}"
                        for k in (
                            "service",
                            "sales",
                            "tax",
                            "adjustment",
                            "supplier",
                            "variable",
                            "commission",
                            "partner",
                            "margin",
                        )
                    )
            lines.extend(
                f"{x['posted'].date()} {x['currency']} {x['amount']} {x['debit']} > {x['credit']} #{x['seq']}"
                for x in ledger
            )
        else:
            row = next(
                (
                    x
                    for x in (docs if mode == "invoice" else payments)
                    if x["ref"] == ref
                ),
                None,
            )
            if not row:
                abort(404)
            if mode == "receipt":
                paid = m.get(c, "confirmed", ref)
                if not paid:
                    abort(404)
                lines.append("Current state   " + row["state"])
                row = paid
            else:
                lines.extend(
                    [
                        "Status   " + row["status"],
                        "Amount due   " + str(row["outstanding"]),
                    ]
                )
            lines += [
                "Document   " + g.org.upper() + "-" + str(row["seq"]),
                "Reference  " + ref,
                "Issued     " + str(row["posted"]),
                "Period     " + str(row["posted"].date()),
                "",
            ]
            for k, v in row["data"].items():
                if v != "":
                    lines.extend(textwrap.wrap(k.title().ljust(16) + str(v), 88))
        return report(mode.title(), lines)
    queue = (
        [x for x in m.feed(c, "request") if not m.get(c, "decision", x["ref"])]
        if admin
        else []
    )
    rates = []
    for route in c.execute(
        "select code,traffic,version,buy,sell from routes where approved and healthy and adapter='sim' and valid_from<=now() and valid_until>now() order by code"
    ):
        try:
            price = m.quote(t, route["buy"], route["sell"], 1)
            rates.append(
                dict(
                    route,
                    **price,
                    route_version=route["version"],
                    contribution=price["net"]
                    - price["cost"]
                    - price["commission"]
                    - price["fee"],
                )
            )
        except m.Denied as e:
            rates.append(dict(route, unavailable=str(e)))
    return render_template(
        "billing.html",
        rates=rates,
        **data,
        admin=admin,
        books=books,
        terms=t,
        docs=docs,
        payments=payments,
        ledger=ledger,
        queue=queue,
        issues=m.outstanding(c) if admin else [],
        events=c.execute(
            "select * from finance_events order by seq desc limit 200"
        ).fetchall()
        if admin
        else [],
        uid=lambda: secrets.token_hex(16),
        sources=m.SOURCES,
        limits={cc: m.limit(t, cc) for cc in m.CC},
    )
