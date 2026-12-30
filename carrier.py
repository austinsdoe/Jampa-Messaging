"""Loopback-only SMPP 3.4 test SMSC. No external delivery or forwarding."""

import asyncio
import struct
import time
import json
import pathlib
import datetime
from urllib.parse import parse_qs, urlsplit

HOST = "127.0.0.1"


def frame(cmd, seq, body=b"", status=0):
    return struct.pack("!IIII", 16 + len(body), cmd, status, seq) + body


def fields(data):
    def cstr():
        nonlocal data
        x, data = data.split(b"\0", 1)
        return x

    cstr()
    data = data[2:]
    src = cstr()
    data = data[2:]
    dst = cstr()
    esm = data[0]
    data = data[3:]
    cstr()
    cstr()
    reg, _, coding, _, size = data[:5]
    if len(data) < 5 + size:
        raise ValueError("truncated")
    return src, dst, esm, reg, coding, data[5 : 5 + size]


def receipt(src, dst, mid, state):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%y%m%d%H%M")
    ok = state == "DELIVRD"
    text = (
        f"id:{mid} sub:001 dlvrd:{int(ok):03} submit date:{now} done date:{now} "
        f"stat:{state} err:{0 if ok else 1:03} text:lab"
    ).encode()
    return (
        b"\0\1\1"
        + dst
        + b"\0\5\0"
        + src
        + b"\0\4\0\0\0\0\0\0\0\0"
        + bytes([len(text)])
        + text
    )


class Carrier:
    def __init__(self):
        self.n = 0
        self.seen = {}
        self.pause = False
        self.peers = set()
        self.sequence = 10000
        self.dir = pathlib.Path("state")
        self.dir.mkdir(exist_ok=True)
        self.path = self.dir / "events.jsonl"
        if self.path.exists():
            for l in self.path.open():
                e = json.loads(l)
                if e["kind"] == "submit":
                    self.n = max(self.n, int(e["mid"]))
                    self.seen[e["dst"]] = e["count"]

    def event(self, kind, **fields):
        with self.path.open("a") as f:
            f.write(json.dumps(dict(kind=kind, ts=time.time(), **fields)) + "\n")

    async def respond(self, w, src, dst, mid, mode):
        await asyncio.sleep(0.3 if mode != "delay" else 2)
        for i in range(2 if mode == "duplicate" else 1):
            if w.is_closing():
                return
            self.sequence += 1
            state = "UNDELIV" if mode == "undeliv" else "DELIVRD"
            w.write(frame(5, self.sequence, receipt(src, dst, mid, state)))
            self.event("receipt", mid=mid, state=state)
            await asyncio.sleep(0.05)

    async def serve(self, r, w):
        bound = False
        try:
            while True:
                size, cmd, _, seq = struct.unpack("!IIII", await r.readexactly(16))
                if not 16 <= size <= 65536:
                    return
                body = await r.readexactly(size - 16)
                reply = lambda data=b"", status=0: w.write(
                    frame(cmd | 0x80000000, seq, data, status)
                )
                if cmd in (1, 2, 9):
                    if self.pause:
                        return
                    if body.split(b"\0")[:2] != [b"demo", b"carrier"]:
                        reply(status=14)
                        return
                    bound = True
                    self.peers.add(w)
                    self.event("bind")
                    reply(b"JAMPA\0")
                elif not bound:
                    reply(status=4)
                elif cmd == 21:
                    reply()
                elif cmd == 6:
                    reply()
                    return
                elif cmd == 0x80000005:
                    self.event("ack", seq=seq)
                elif cmd == 4:
                    src, dst, esm, reg, dcs, msg = fields(body)
                    if not dst.isdigit() or not dst.startswith(b"999"):
                        reply(status=11)
                        continue
                    key = dst.decode()
                    self.n += 1
                    mid = str(self.n)
                    count = self.seen[key] = self.seen.get(key, 0) + 1
                    mode = {
                        "1": "lost",
                        "2": "reject",
                        "3": "undeliv",
                        "4": "duplicate",
                        "5": "delay",
                        "6": "throttle",
                        "7": "disconnect",
                        "8": "silent",
                    }.get(key[3:4], "ok")
                    self.event(
                        "submit",
                        dst=key,
                        mid=mid,
                        mode=mode,
                        count=count,
                        dcs=dcs,
                        size=len(msg),
                        udh=msg[:6].hex() if esm & 64 else "",
                        registered=reg,
                    )
                    if mode == "lost" and count == 1:
                        continue
                    if mode == "disconnect" and count == 1:
                        return
                    if mode == "reject":
                        reply(status=11)
                        continue
                    if mode == "throttle" and count == 1:
                        reply(status=88)
                        continue
                    reply(mid.encode() + b"\0")
                    if reg and mode != "silent":
                        asyncio.create_task(self.respond(w, src, dst, mid, mode))
                else:
                    w.write(frame(0x80000000, seq, status=3))
                await w.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError, IndexError):
            pass
        finally:
            self.peers.discard(w)
            w.close()

    async def http(self, r, w):
        try:
            header = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 4)
            target = urlsplit(header.split()[1].decode())
            headers = {
                k.lower(): v.strip()
                for k, v in (
                    l.split(b":", 1) for l in header.split(b"\r\n")[1:] if b":" in l
                )
            }
            size = int(headers.get(b"content-length", 0))
            if not 0 <= size <= 8192:
                return
            data = parse_qs(target.query or (await r.readexactly(size)).decode())
            out = b"ACK/Jasmin"
            if target.path == "/inject":
                if len(self.peers) != 1:
                    raise RuntimeError("expected one test connector")
                self.sequence += 1
                body = b"\0\1\1" + b"9990999\0\5\0JAMPA\0" + b"\0" * 9 + b"\4STOP"
                next(iter(self.peers)).write(frame(5, self.sequence, body))
                self.event("inbound_sent", seq=self.sequence)
            elif target.path == "/inbox":
                self.event(
                    "inbound_received",
                    stop=data.get("content") == ["STOP"],
                    sender=data.get("from") == ["9990999"],
                )
            elif target.path == "/dlr":
                self.event(
                    "callback",
                    **{
                        k: v[0]
                        for k, v in data.items()
                        if k in ("id", "message_status", "level", "id_smsc", "err")
                    },
                )
            elif target.path in ("/pause", "/resume"):
                self.pause = target.path == "/pause"
                if self.pause:
                    for p in list(self.peers):
                        p.close()
                self.event(target.path[1:])
            else:
                out = str(len(self.peers)).encode()
            w.write(
                b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                % len(out)
                + out
            )
            await w.drain()
        finally:
            w.close()


async def main():
    c = Carrier()
    async with (
        await asyncio.start_server(c.serve, HOST, 2776) as smpp,
        await asyncio.start_server(c.http, HOST, 9080) as http,
    ):
        await asyncio.gather(smpp.serve_forever(), http.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
