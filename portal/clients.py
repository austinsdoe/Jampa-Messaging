"""Execute every integration example twice against one private HTTP server."""

import json, logging, os, shutil, subprocess, tempfile, threading
from pathlib import Path
from werkzeug.serving import make_server
from .app import app
from . import developer as d
from core.engine import lab, first

logging.getLogger("werkzeug").setLevel(logging.ERROR)
core = lab("school")
with core.tx() as c:
    token, _ = d.issue(
        c, "clients", ["messages:read", "messages:write"], "127.0.0.1/32"
    )
server = make_server("127.0.0.1", 5086, app, threaded=True)
threading.Thread(target=server.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as tmp:
    exe = tmp + "/Send.exe"
    mono = shutil.which("mono") or "mono-sgen"
    compiler = (
        ["mcs"]
        if shutil.which("mcs") and shutil.which("mono")
        else [mono, str(Path(os.environ["MONO_PATH"]) / "mcs.exe")]
    )
    subprocess.run(
        compiler
        + ["-r:System.Runtime.Serialization", "-out:" + exe, "examples/Send.cs"],
        check=True,
    )
    for language, cmd in {
        "Python": ["python", "examples/send.py"],
        "Node": ["node", "examples/send.mjs"],
        "PHP": [shutil.which("php") or "php8.4", "examples/send.php"],
        "CSharp": [mono, exe],
    }.items():
        env = dict(os.environ, JAMPA_KEY=token, JAMPA_REQUEST=language)
        a, b = [
            json.loads(subprocess.check_output(cmd, env=env, timeout=20))
            for _ in range(2)
        ]
        assert a["id"] == b["id"] and a["status"] == "queued"
        print("PASS", language, "quote, send, lookup and retry", flush=True)
    with core.tx() as c:
        d.tick(c, core)
        assert (
            first(
                c,
                "select count(*) n from api_jobs join messages on id=job where state='delivered'",
            )["n"]
            == 4
        )
        assert (
            first(c, "select count(*) n from finance_events where kind='invoice'")["n"]
            == 4
        )
    print("PASS four deliveries and four invoices")
server.shutdown()
