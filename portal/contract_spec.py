"""Run via start.sh contract with the optional OpenAPI verification dependencies."""

import unittest, json, secrets
from pathlib import Path
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate
from core.engine import lab
from . import developer as d, hooks
from .app import app
from .api_spec import NOTICE, OTP


class Contract(unittest.TestCase):
    def test_wire_schemas(self):
        spec = json.loads(Path("portal/static/openapi.json").read_text())
        validate(spec)
        client = app.test_client()
        core = lab("school")
        with core.tx() as c:
            token, _ = d.issue(c, "schema", d.SCOPES, "127.0.0.1/32")
        tested = set()

        def send(op, values=None, ref=""):
            _, method, path, _ = next(r for r in d.ROUTES if r[0] == op)
            route = spec["paths"]["/v1" + path.replace("<ref>", "{id}")][method.lower()]
            self.assertEqual(route["operationId"], op)
            if values is not None:
                body = route["requestBody"]["content"]["application/json"]
                for x in (body["example"], values):
                    Draft202012Validator(body["schema"]).validate(x)
            r = client.open(
                "/v1" + path.replace("<ref>", ref),
                method=method,
                json=values,
                headers={
                    "Authorization": "Bearer " + token,
                    "Idempotency-Key": secrets.token_hex(16),
                },
            )
            self.assertIn("X-Request-ID", r.headers)
            self.assertIn(str(r.status_code), route["responses"], r.json)
            reply = route["responses"][str(r.status_code)]["content"][
                "application/json"
            ]
            Draft202012Validator(reply["schema"]).validate(r.json)
            tested.add(op)
            return r.json

        sub = send("subscriptions", dict(url=hooks.URL))
        send("list_hooks")
        q = send("quotes", NOTICE)
        msg = send("messages", dict(quote_id=q["id"]))
        send("bulk", dict(quote_ids=[send("quotes", NOTICE)["id"]]))
        send("lookup", ref=msg["id"])
        otp = send("verifications", OTP)
        send(
            "checks",
            dict(
                to=OTP["to"],
                session=OTP["session"],
                purpose=OTP["purpose"],
                code=d.INBOX["school", otp["id"]][1],
            ),
            otp["id"],
        )
        with core.tx() as c:
            d.tick(c, core)
            rows = c.execute("select body from inbound").fetchall()
            self.assertEqual(len(rows), 9)
            for x in rows:
                Draft202012Validator(
                    spec["webhooks"]["messageStatus"]["post"]["requestBody"]["content"][
                        "application/json"
                    ]["schema"]
                ).validate(x["body"])
        send("usage")
        send("balance")
        send("unsubscribe", ref=sub["id"])
        self.assertEqual(len(tested), 11)
