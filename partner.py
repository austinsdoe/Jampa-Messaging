import socket
import struct
import time
from carrier import frame
from suite import guard, check, control, events, wait
from configure import run


def receive(s):
    size, cmd, status, seq = struct.unpack("!IIII", s.recv(16, socket.MSG_WAITALL))
    if size > 16:
        s.recv(size - 16, socket.MSG_WAITALL)
    return cmd, status, seq


run(
    [
        "user -u lab",
        "smpps_cred quota max_bindings 2",
        "mt_messaging_cred quota smpps_throughput 5",
        "ok",
        "httpccm -a",
        "cid inbox",
        "url http://127.0.0.1:9080/inbox",
        "method POST",
        "ok",
        "morouter -a",
        "type DefaultRoute",
        "connector http(inbox)",
        "ok",
    ]
)
peers = []
codes = []
for i in range(3):
    s = socket.create_connection(("127.0.0.1", 2775), 4)
    s.sendall(frame(9, 1, b"lab\0test123\0\0\x34\0\0\0"))
    codes.append(receive(s)[1])
    peers.append(s)
check("two-session cap", codes[:2] == [0, 0] and codes[2] != 0, codes)
ds = ["99989%03d" % i for i in range(12)]
guard.grant(ds)
out = []
for i, d in enumerate(ds):
    body = b"\0\5\0JAMPA\0\1\1" + d.encode() + b"\0" + b"\0" * 9 + b"\3LAB"
    peers[i % 2].sendall(frame(4, 2 + i, body))
    out.append(receive(peers[i % 2])[1])
check("peer aggregate rate", 0 < out.count(0) <= 5 and 88 in out, out)
time.sleep(2)
check(
    "rejected submits stay local",
    sum(e.get("dst") in ds for e in events()) == out.count(0),
)
for s in peers:
    s.close()
control("inject")
check(
    "MO STOP via gateway",
    wait(
        lambda: any(
            e.get("kind") == "inbound_received" and e.get("stop") and e.get("sender")
            for e in events()
        ),
        5,
    ),
)
