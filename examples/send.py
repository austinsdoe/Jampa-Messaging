"""Run with JAMPA_KEY and a stable JAMPA_REQUEST for one logical message."""

import os, json
from urllib.request import Request, build_opener, ProxyHandler

base = "http://127.0.0.1:5086/v1/"


def call(path, data=None):
    headers = {
        "Authorization": "Bearer " + os.environ["JAMPA_KEY"],
        "Content-Type": "application/json",
        "Idempotency-Key": os.environ["JAMPA_REQUEST"] + "." + path.split("/")[0],
    }
    req = Request(base + path, json.dumps(data).encode() if data else None, headers)
    with build_opener(ProxyHandler({})).open(req, timeout=10) as res:
        return json.load(res)


quote = call(
    "quotes",
    dict(
        to="+231000000001",
        sender="JAMPA",
        purpose="service",
        template="notice",
        text="Your order is ready.",
        reference="order-1",
    ),
)
message = call("messages", dict(quote_id=quote["id"]))
print(json.dumps(call("messages/" + message["id"])))
