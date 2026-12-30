"""No external recipients. Use only in a clean, loopback-only lab."""

import requests
import concurrent.futures
import time
import json
import sys
import pathlib


def send(dst, text="JAMPA_LAB_MARKER", dlr=False, key=None, **options):
    assert dst.startswith("999") and dst.isdigit()
    form = {
        "username": "lab",
        "password": "test123",
        "from": "JAMPA",
        "to": dst,
        "content": text,
    }
    if dlr:
        form.update(
            {
                "dlr": "yes",
                "dlr-level": 3,
                "dlr-url": "http://127.0.0.1:9080/dlr",
                "dlr-method": "POST",
            }
        )
    form.update(options)
    with requests.Session() as s:
        s.trust_env = False
        start = time.monotonic()
        x = s.post(
            "http://127.0.0.1:1401/send",
            data=form,
            headers={"Idempotency-Key": key} if key else {},
            timeout=10,
        )
        return dict(
            dst=dst,
            code=x.status_code,
            id=x.text.split('"')[1] if x.text.startswith('Success "') else None,
            ms=round((time.monotonic() - start) * 1000, 2),
        )


def batch(prefix, n, rate=0):
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        t = time.monotonic()
        jobs = []
        for i in range(n):
            if rate:
                time.sleep(max(0, t + i / rate - time.monotonic()))
            jobs.append(pool.submit(send, prefix + str(i).zfill(5)))
        return [j.result() for j in jobs]


if __name__ == "__main__":
    a = batch(
        sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 0
    )
    pathlib.Path("state/" + sys.argv[1] + ".json").write_text(json.dumps(a))
    print(len(a), sum(bool(i["id"]) for i in a))
