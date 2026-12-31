"""Online physical backup, authenticated decryption and isolated restore checks."""

import hashlib, json, os, shutil, subprocess, sys, tarfile, tempfile, time
from pathlib import Path

FILES = "accounts.json admin api.key desk.key desk.pass inbound.key overseas pass payment.key portal-6 school session.key".split()


def keys(root):
    return {f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in FILES}


def verify(root):
    if json.loads((root / "keys.json").read_text()) != keys(root):
        raise ValueError("Key inventory mismatch")
    subprocess.run(["pg_verifybackup", root / "db"], check=True, stdout=sys.stderr)


def backup(root, recipient):
    # No private decryption key on the service. The caller must discard partial output.
    with tempfile.TemporaryDirectory(dir=root.parent) as work:
        dest = Path(work) / "portal"
        dest.mkdir(mode=0o700)
        manifest = keys(root)
        for f in FILES:
            shutil.copy2(root / f, dest / f)
        (dest / "keys.json").write_text(json.dumps(manifest))
        password = Path(work) / "replication"
        password.write_text(
            (root / "pass").read_text().replace(":postgres:", ":replication:", 1)
        )
        password.chmod(0o600)
        subprocess.run(
            [
                "pg_basebackup",
                "-h",
                "127.0.0.1",
                "-p",
                "15437",
                "-D",
                dest / "db",
                "-X",
                "stream",
                "--checkpoint=fast",
                "--manifest-checksums=SHA256",
                "-w",
            ],
            env=dict(os.environ, PGPASSFILE=str(password)),
            check=True,
        )
        if keys(root) != manifest:
            raise RuntimeError("Key rotation during backup")
        verify(dest)
        with subprocess.Popen(
            ["age", "-r", recipient], stdin=subprocess.PIPE
        ) as encrypt:
            with (
                encrypt.stdin,
                tarfile.open(fileobj=encrypt.stdin, mode="w|") as archive,
            ):
                archive.add(dest, arcname="portal")
            if encrypt.wait():
                raise RuntimeError("Encryption failed")


def unpack(work, stream):
    # Only accept trusted archives from this deployment, pinned by an independent digest.
    dest = work / "portal"
    if dest.exists():
        raise FileExistsError(dest)
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        seen = set()
        for entry in archive:
            path = Path(entry.name)
            if (
                not path.parts
                or path.parts[0] != "portal"
                or ".." in path.parts
                or path in seen
                or not (entry.isdir() or entry.isfile())
            ):
                raise ValueError("Invalid archive member")
            if (
                len(path.parts) > 1
                and path.parts[1] != "db"
                and (len(path.parts) != 2 or path.name not in FILES + ["keys.json"])
            ):
                raise ValueError("Unexpected file")
            seen.add(path)
            entry.mode = 0o700 if entry.isdir() else 0o600
            archive.extract(entry, work, filter="data")
    while stream.read(65536):
        pass
    verify(dest)


def inspect(root):
    # Run on an isolated new candidate only, with no scheduler or proxy.
    os.environ["LABPG"] = str(root)
    from portal.store import identity, vault, lab, ORGS
    from portal.money import book

    subprocess.run(
        ["pg_ctl", "-D", root / "db", "-l", root / "log", "-w", "start"], check=True
    )
    try:
        with identity() as c:
            users = c.execute(
                "select seed from members where seed is not null"
            ).fetchall()
            if not users:
                raise ValueError("No enrolled users")
            for user in users:
                vault().decrypt(user["seed"].encode())
            c.execute("delete from sessions")
        for name in ORGS:
            core = lab(name)
            with core.tx() as c:
                if not c.execute("select 1 from protection").fetchone():
                    raise ValueError("Missing policy")
                for row in c.execute(
                    "select id,payload from messages where payload is not null"
                ):
                    if not core.box.decrypt(bytes(row["payload"])).startswith(
                        row["id"].bytes
                    ):
                        raise ValueError("Message key mismatch")
                book(c, "USD")
                book(c, "LRD")
        print(
            "PASS restored identities, encrypted messages, tenant policies and account reads"
        )
    finally:
        subprocess.run(
            ["pg_ctl", "-D", root / "db", "-w", "-m", "fast", "stop"], check=True
        )


def main():
    os.umask(0o077)
    base = Path(os.environ["XDG_STATE_HOME"]) / "jampa"
    cmd = sys.argv[1]
    if cmd == "backup":
        backup(base / "portal", sys.argv[2])
    elif cmd == "stamp":
        tmp = base / "backup.tmp"
        tmp.write_text(json.dumps({"time": time.time()}))
        tmp.replace(base / "backup.json")
    elif cmd == "restore":
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (base / "portal").exists():
            raise FileExistsError("Destination occupied")
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            unpack(Path(tmp), sys.stdin.buffer)
            candidate = Path(tmp) / "portal"
            inspect(candidate)
            candidate.rename(base / "portal")
    else:
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    main()
