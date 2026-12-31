"""Keep a single scheduler separate from the WSGI workers. Fail together."""

import os, signal, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

stopping = False


def stop(*args):
    global stopping
    stopping = True


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    tls = Path(os.environ.get("JAMPA_TLS", "/tls")).resolve()
    if any(ch in str(tls) for ch in '\n\r; "#{}$'):
        raise ValueError("Invalid TLS directory")
    root = Path(tempfile.mkdtemp(prefix="edge."))
    conf = root / "nginx.conf"
    bind = "0.0.0.0" if os.getenv("JAMPA_CONTAINER") == "yes" else "127.0.0.1"
    conf.write_text(
        Path("ops/nginx.conf")
        .read_text()
        .replace("@TLS@", str(tls))
        .replace("@BIND@", bind)
    )
    nginx = ["nginx", "-e", "stderr", "-p", str(root) + "/", "-c", str(conf)]
    subprocess.run(nginx + ["-t"], check=True)
    procs = []
    try:
        for cmd in (
            [sys.executable, "-m", "ops.tick"],
            [
                "gunicorn",
                "--bind",
                "127.0.0.1:5086",
                "--threads",
                "4",
                "--workers",
                "2",
                "--timeout",
                "100",
                "ops.web:app",
            ],
            nginx,
        ):
            procs.append(subprocess.Popen(cmd))
        failures = 0
        while not stopping:
            time.sleep(2)
            if any(p.poll() is not None for p in procs):
                raise RuntimeError("required service exited")
            try:
                with urllib.request.urlopen(
                    "http://127.0.0.1:5086/ready", timeout=5
                ) as r:
                    if r.status != 200 or b'"ready":true' not in r.read():
                        raise ValueError()
                failures = 0
            except (OSError, ValueError):
                failures += 1
                if failures >= 12:
                    raise RuntimeError("readiness failed") from None
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    main()
