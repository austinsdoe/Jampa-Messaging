from concurrent.futures import ThreadPoolExecutor
import time, secrets, unittest
from unittest.mock import patch
from core.engine import lab, Denied, first
from . import developer as d, hooks
from .app import app
from .spec import session_for, post, query, LR

NOTICE = dict(
    to=LR,
    sender="JAMPA",
    purpose="service",
    template="notice",
    text="Your order is ready.",
    reference="order-1",
)
OTP = dict(to=LR, purpose="login", device="lab", session="local")


class Api(unittest.TestCase):
    def setUp(self):
        query("""truncate optouts,inbox_sms,messages,receipts,backoff,api_keys,api_log,api_retry,api_quotes,subscriptions,inbound cascade;
    delete from finance_events where ref!='initial';delete from journal where ref!='demo-opening';update journal set amount=10;update tenants set enabled=true; update permissions set suppressed=false""")
        self.core = lab("school")
        self.token, self.key = self.issue()
        self.client = session_for("owner")
        d.INBOX.clear()

    def issue(self, org="school", scopes=d.SCOPES):
        with lab(org).tx() as c:
            return d.issue(c, "Example", scopes, "127.0.0.1/32")

    def call(self, path, x=None, status=200, key=None, token=None, method=None, **kw):
        headers = {
            "Authorization": "Bearer " + (token or self.token),
            "Idempotency-Key": key or secrets.token_hex(12),
        }
        r = app.test_client().open(
            "/v1/" + path,
            method=method or ("GET" if x is None else "POST"),
            headers=headers,
            json=x,
            **kw,
        )
        self.assertEqual(r.status_code, status, r.data[:200])
        self.assertIn("X-Request-ID", r.headers)
        return r.json

    def quote(self, **kw):
        return self.call("quotes", dict(NOTICE, **kw), 201)["id"]

    def send(self):
        return self.call("messages", dict(quote_id=self.quote()), 202)

    def tick(self):
        with self.core.tx() as c:
            d.tick(c, self.core)

    def hook(self):
        return self.call("subscriptions", dict(url=hooks.URL), 201)["id"]

    def otp(self):
        return self.call("verifications", OTP, 202)["id"]

    def check(self, ref, code, **kw):
        return self.call(
            "verifications/" + ref + "/checks",
            dict(dict(to=LR, purpose="login", session="local", code=code), **kw),
        )["verified"]

    def test_concurrent(self):
        x = dict(quote_id=self.quote())
        with ThreadPoolExecutor(10) as pool:
            ids = list(
                pool.map(
                    lambda _: self.call("messages", x, 202, "same")["id"], range(10)
                )
            )
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(
            query("select count(*) from journal where credit='reserved'"), 1
        )
        self.assertEqual(
            self.call("messages", dict(quote_id="other"), 409, "same")["error"],
            "idempotency_conflict",
        )
        self.tick()
        self.assertEqual(
            query("select count(*) from finance_events where kind='invoice'"), 1
        )

    def test_lifecycle(self):
        row = self.send()
        self.assertEqual(self.call("balance")["USD"]["reserved"], "0.02000000")
        self.tick()
        self.assertEqual(self.call("messages/" + row["id"])["status"], "delivered")
        self.assertEqual(self.call("usage")["items"][0]["charged"], "0.02")
        self.assertEqual(self.call("balance")["USD"]["net"], "9.98000000")

    def test_atomic_bulk(self):
        a, b = self.quote(), self.quote(text="a" * 161)
        self.call("messages/bulk", dict(quote_ids=[a, "bad"]), 404)
        self.assertEqual(query("select count(*) from messages"), 0)
        self.assertEqual(
            len(self.call("messages/bulk", dict(quote_ids=[a, b]), 202)["items"]), 2
        )
        self.tick()
        self.assertEqual(self.call("balance")["USD"]["net"], "9.94000000")

    def test_bulk_limit(self):
        for ids in ([], ["x", "x"], list(map(str, range(101)))):
            self.call("messages/bulk", dict(quote_ids=ids), 400)

    def test_credit(self):
        query("update journal set amount=0.01")
        self.call("messages", dict(quote_id=self.quote()), 402)
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_expiry(self):
        ref = self.quote()
        query("update api_quotes set expires=now()")
        self.call("messages", dict(quote_id=ref), 409)

    def test_reuse(self):
        x = dict(quote_id=self.quote())
        self.call("messages", x, 202)
        self.call("messages", x, 409)

    def test_permissions(self):
        x = dict(quote_id=self.quote())
        query("update permissions set suppressed=true")
        self.call("messages", x, 422)

    def test_stop_after_enqueue(self):
        from .studio import incoming

        row = self.send()
        core = lab("school")
        with core.tx() as c:
            incoming(c, core, "stop-api", LR, "STOP")
        self.tick()
        self.assertEqual(self.call("messages/" + row["id"])["status"], "held")
        self.assertEqual(self.call("balance")["USD"]["net"], "10.00000000")

    def test_suspension(self):
        row = self.send()
        query("update tenants set enabled=false")
        self.tick()
        self.assertEqual(self.call("messages/" + row["id"])["status"], "held")
        self.assertEqual(self.call("balance")["USD"]["net"], "10.00000000")

    def test_scopes(self):
        token, _ = self.issue(scopes=["usage:read"])
        self.call("balance", status=403, token=token)
        self.call("usage", token=token)
        self.call("balance", status=401, token="invalid")

    def test_ip(self):
        self.call(
            "balance",
            status=403,
            environ_overrides={
                "REMOTE_ADDR": "127.0.0.2",
                "HTTP_X_FORWARDED_FOR": "127.0.0.1",
            },
        )

    def test_tenant(self):
        row = self.send()
        for org in ("overseas", "school"):
            k, _ = self.issue(org)
            self.call("messages/" + row["id"], status=404, token=k)
            self.assertFalse(self.call("usage", token=k)["items"])

    def test_rotate(self):
        x = dict(quote_id=self.quote())
        sent = self.call("messages", x, 202, "retry")
        r = post(self.client, "api_rotate", id=str(self.key["id"]))
        self.assertEqual(r.status_code, 200)
        import re

        new = re.search(rb"jmp_test_school_[\w-]{43}", r.data)[0].decode()
        self.call("usage", status=401)
        self.assertEqual(self.call("messages", x, 202, "retry", new), sent)
        self.assertNotIn(new.encode(), self.client.get("/integrations").data)

    def test_revoke(self):
        self.assertEqual(
            post(self.client, "api_revoke", id=str(self.key["id"])).status_code, 302
        )
        self.call("usage", status=401)

    def test_portal_permissions(self):
        self.assertEqual(
            post(
                session_for("developer"),
                "api_issue",
                scope="billing:read",
                label="key",
                network="127.0.0.1/32",
            ).status_code,
            403,
        )
        self.assertEqual(
            post(
                session_for("operator"), "api_revoke", id=str(self.key["id"])
            ).status_code,
            403,
        )

    def test_cursors(self):
        for _ in range(3):
            self.send()
        a = self.call("usage?limit=2")
        b = self.call("usage?cursor=" + a["next_cursor"])
        self.assertEqual(len(b["items"]), 1)
        self.call("usage?limit=201", status=400)
        self.call("usage?cursor=bad", status=400)

    def test_rate(self):
        with self.core.tx() as c:
            for _ in range(60):
                d.audit(c, self.key["family"], "call:test")
        self.call("balance", status=429)

    def test_validation(self):
        self.call("quotes", dict(NOTICE, tenant="overseas"), 400)
        self.call("quotes", dict(NOTICE, template="other"), 400)
        self.call("quotes", dict(NOTICE, to="123"), 400)
        self.call("quotes", dict(NOTICE, text="https://example.test"), 400)
        self.call("quotes", dict(NOTICE, to="+231000000099"), 422)

    def test_malformed(self):
        for raw in (b"[]", b'{"x":1,"x":2}', b"{", b"NaN"):
            self.call(
                "quotes",
                method="POST",
                data=raw,
                content_type="application/json",
                status=400,
            )
        r = app.test_client().post(
            "/v1/quotes", json=NOTICE, headers={"Authorization": "Bearer " + self.token}
        )
        self.assertEqual(r.json["error"], "idempotency_required")

    def test_otp(self):
        ref = self.otp()
        code = d.INBOX["school", ref][1]
        self.assertFalse(self.check(ref, code, session="wrong"))
        self.assertTrue(self.check(ref, code))
        self.assertFalse(self.check(ref, code))
        self.assertNotIn(("school", ref), d.INBOX)
        with self.core.tx() as c:
            self.assertNotIn(
                code.encode(),
                self.core.box.decrypt(
                    bytes(first(c, "select payload from messages")["payload"])
                )[16:],
            )

    def test_attempts(self):
        ref = self.otp()
        code = d.INBOX["school", ref][1]
        wrong = str((int(code) + 1) % 1000000).zfill(6)
        for _ in range(5):
            self.assertFalse(self.check(ref, wrong))
        self.assertFalse(self.check(ref, code))

    def test_expired_otp(self):
        ref = self.otp()
        query("update challenges set expires=now()")
        self.assertFalse(self.check(ref, d.INBOX["school", ref][1]))

    def test_resend(self):
        ref = self.otp()
        code = d.INBOX["school", ref][1]
        self.call("verifications", OTP, 429)
        for _ in range(2):
            query("update challenges set created=now()-interval '61 seconds'")
            self.otp()
        self.assertFalse(self.check(ref, code))
        query("update challenges set created=now()-interval '61 seconds'")
        self.call("verifications", OTP, 429)

    def test_spend(self):
        with patch.dict(d.CAPS, usd=0):
            self.call("verifications", OTP, 429)
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_subscriptions(self):
        for url in [
            "http://localhost",
            "https://127.0.0.1",
            "https://example.com",
            hooks.URL + "?evil",
        ]:
            self.call("subscriptions", dict(url=url), 422)
        key = self.hook()
        self.assertEqual(self.call("subscriptions")["items"][0]["id"], key)
        self.call("subscriptions/" + key, method="DELETE")
        self.assertFalse(self.call("subscriptions")["items"])

    def test_webhooks(self):
        self.hook()
        self.send()
        self.tick()
        with self.core.tx() as c:
            logs = c.execute("select body from inbound order by received").fetchall()
            self.assertEqual(
                [x["body"]["status"] for x in logs], ["queued", "accepted", "delivered"]
            )
            self.assertNotIn(LR, str(logs))
            self.assertNotIn(NOTICE["text"], str(logs))
            c.execute("update deliveries set state='pending',due=now()")
        self.tick()
        self.assertEqual(query("select count(*) from inbound"), 3)

    def test_signatures(self):
        self.hook()
        self.send()
        with self.core.tx() as c:
            sub = first(c, "select * from subscriptions")
            body = hooks.pack(hooks.payload(first(c, "select * from deliveries")))
            for stamp in (int(time.time()) - 301, int(time.time())):
                sig = hooks.sign(
                    hooks.vault().decrypt(bytes(sub["secret"])), stamp, body
                )
                with self.assertRaises(Denied):
                    hooks.receive(
                        c,
                        sub,
                        str(sub["kid"]),
                        stamp,
                        body if stamp < time.time() - 300 else body + b" ",
                        sig,
                    )

    def test_replay(self):
        self.hook()
        self.send()
        with self.core.tx() as c:
            for _i, delay in enumerate([60, 300, 1800, 7200, 43200, 0]):
                c.execute("update deliveries set due=now()-interval '1 second'")
                hooks.deliver(c, lambda *a: (503, 0))
                row = first(c, "select * from deliveries")
                self.assertTrue(delay <= row["history"][-1]["delay"] <= delay + 10)
            self.assertEqual(row["state"], "dead")
        self.assertEqual(
            post(self.client, "api_replay", id=str(row["id"])).status_code, 302
        )
        self.tick()
        self.assertEqual(query("select count(*) from messages"), 1)
        self.assertEqual(query("select count(*) from inbound"), 3)

    def test_redirect_disable(self):
        self.hook()
        self.send()
        with self.core.tx() as c:
            hooks.deliver(c, lambda *a: (302, 0))
            d.run_job(c, self.core, first(c, "select job from api_jobs")["job"])
            hooks.deliver(c, lambda *a: (400, 0))
            self.assertFalse(first(c, "select active from subscriptions")["active"])

    def test_tls_receiver(self):
        import http.server, json, socket, ssl, tempfile, subprocess, threading
        from . import transport

        url = "https://partner.example/events"
        received = []

        class Receiver(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.loads(raw)
                if "challenge" in body:
                    self.send_response(200)
                    self.send_header("X-Jampa-Challenge", body["challenge"])
                else:
                    received.append((raw, self.headers))
                    self.send_response(204)
                self.end_headers()

        with tempfile.TemporaryDirectory() as tmp:
            cert, key = tmp + "/cert.pem", tmp + "/key.pem"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-subj",
                    "/CN=partner.example",
                    "-addext",
                    "subjectAltName=DNS:partner.example",
                    "-keyout",
                    key,
                    "-out",
                    cert,
                ],
                stderr=subprocess.DEVNULL,
                check=True,
            )
            listener = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.load_cert_chain(cert, key)
            listener.socket = server.wrap_socket(listener.socket, server_side=True)
            trusted = ssl.create_default_context(cafile=cert)
            threading.Thread(target=listener.serve_forever, daemon=True).start()
            connect = socket.create_connection

            # Redirect the numeric connection to the test fixture only. Keep certificate checks on.
            def dial(addr, timeout):
                self.assertEqual(addr, ("8.8.8.8", 443))
                return connect(listener.server_address, timeout)

            try:
                with (
                    patch.dict(transport.APPROVED, {"school": {url}}),
                    patch.object(transport, "resolve", return_value="8.8.8.8"),
                    patch.object(socket, "create_connection", side_effect=dial),
                    patch.object(ssl, "create_default_context", return_value=trusted),
                ):
                    self.call("subscriptions", dict(url=url), 201)
                    self.send()
                    self.tick()
                self.assertEqual(len(received), 3)
                with self.core.tx() as c:
                    sub = first(c, "select * from subscriptions")
                    for raw, headers in received:
                        self.assertEqual(
                            hooks.receive(
                                c,
                                sub,
                                headers["X-Jampa-Key-ID"],
                                int(headers["X-Jampa-Timestamp"]),
                                raw,
                                headers["X-Jampa-Signature"],
                            )[0],
                            204,
                        )
            finally:
                listener.shutdown()
                listener.server_close()

    def test_destination_policy(self):
        from . import transport

        for address in [
            "127.0.0.1",
            "10.0.0.1",
            "::1",
            "169.254.169.254",
            "::ffff:127.0.0.1",
        ]:
            with (
                patch(
                    "socket.getaddrinfo",
                    return_value=[(None, None, None, None, (address, 443))],
                ),
                self.assertRaises(Denied),
            ):
                transport.resolve("fixture.example")
        self.assertEqual(transport.retry_seconds("720"), 720)

    def test_transport_failures(self):
        self.hook()
        self.send()
        with self.core.tx() as c:
            for status in (408, 429, 500, 0):
                c.execute("update deliveries set due=now()-interval '1 second'")

                def fail(*args, status=status):
                    if not status:
                        raise TimeoutError()
                    return status, 950

                hooks.deliver(c, fail)
                drow = first(c, "select * from deliveries")
                self.assertEqual(drow["state"], "pending")
                self.assertGreaterEqual(drow["history"][-1]["delay"], 950)

    def test_otp_only_permission(self):
        query("update permissions set suppressed=true where template='verification'")
        self.call("verifications", OTP, 422)
        self.send()

    def test_otp_race(self):
        ref = self.otp()
        code = d.INBOX["school", ref][1]
        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(
                sum(pool.map(lambda _: self.check(ref, code), range(5))), 1
            )

    def test_reservation_rollback(self):
        query("update journal set amount=0.03")
        self.call("messages/bulk", dict(quote_ids=[self.quote(), self.quote()]), 402)
        self.assertEqual(query("select count(*) from messages"), 0)
        self.assertEqual(query("select count(*) from api_quotes where used"), 0)

    def test_request_size(self):
        self.call("quotes", dict(NOTICE, text="X" * 33000), 413)

    def test_family_webhook_isolation(self):
        sub = self.hook()
        other, _ = self.issue()
        self.assertEqual(self.call("subscriptions", token=other)["items"], [])
        self.call("subscriptions/" + sub, token=other, method="DELETE", status=404)

    def test_family_suspension(self):
        self.hook()
        self.send()
        post(self.client, "api_revoke", id=str(self.key["id"]))
        self.tick()
        self.assertEqual(query("select count(*) from inbound"), 0)
        self.assertEqual(query("select count(*) from subscriptions where active"), 0)

    def test_maximum_batch(self):
        # Exercise 100 distinct permitted destinations under the recipient rate ceiling.
        query("""insert into permissions select 'school','+2310005'||n,'LR','fixture','JAMPA','service','notice',
            now()+interval '1 hour',false,'99900071' from generate_series(10000,10099) n""")
        with self.core.tx() as c:
            ids = [
                str(
                    d.dispatch(
                        c,
                        self.core,
                        self.key["family"],
                        "quotes",
                        dict(NOTICE, to=f"+2310005{10000 + i}", reference=f"item-{i}"),
                        "",
                    )[1]["id"]
                )
                for i in range(100)
            ]
        result = self.call("messages/bulk", dict(quote_ids=ids), 202, "max-batch")
        self.assertEqual(len(result["items"]), 100)
        self.assertEqual(
            self.call("messages/bulk", dict(quote_ids=ids), 202, "max-batch"), result
        )
        for _ in range(4):
            self.tick()
        self.assertEqual(
            query("select count(*) from messages where state='delivered'"), 100
        )
        self.assertEqual(
            query("select count(*) from finance_events where kind='invoice'"), 100
        )
        self.assertEqual(self.call("balance")["USD"]["net"], "8.00000000")

    def test_canonical_request(self):
        a = self.call("quotes", NOTICE, 201, "abc")
        b = self.call("quotes", dict(reversed(list(NOTICE.items()))), 201, "abc")
        self.assertEqual(a, b)
        self.call("quotes", dict(NOTICE, text="changed"), 409, "abc")

    def test_multipart_unicode(self):
        q = self.call("quotes", dict(NOTICE, text="界" * 71), 201)
        self.assertEqual((q["parts"], q["encoding"]), (2, "UCS2"))
        self.call("messages", dict(quote_id=q["id"]), 202)
        self.tick()
        self.assertEqual(self.call("balance")["USD"]["net"], "9.96000000")

    def test_unsubscribe_prevents_delivery(self):
        sub = self.hook()
        self.send()
        self.call("subscriptions/" + sub, method="DELETE")
        self.tick()
        self.assertEqual(query("select count(*) from inbound"), 0)

    def test_rotated_webhook_secret(self):
        sid = self.hook()
        self.send()
        with self.core.tx() as c:
            sub = first(c, "select * from subscriptions")
            raw = hooks.pack(hooks.payload(first(c, "select * from deliveries")))
            stamp = int(time.time())
            sig = hooks.sign(hooks.vault().decrypt(bytes(sub["secret"])), stamp, raw)
        self.assertEqual(post(self.client, "api_rotate_hook", id=sid).status_code, 200)
        with self.core.tx() as c:
            updated = first(c, "select * from subscriptions")
            with self.assertRaises(Denied):
                hooks.receive(c, updated, str(sub["kid"]), stamp, raw, sig)
        self.tick()
        self.assertEqual(query("select count(*) from inbound"), 3)

    def test_international(self):
        row = self.call("quotes", dict(NOTICE, to="+12025550123"), 201)
        self.assertEqual(row["total"], "0.07")
        self.call("messages", dict(quote_id=row["id"]), 202)
        self.tick()
        self.assertEqual(self.call("balance")["USD"]["net"], "9.93000000")
