import socket
import struct
import guard
from suite import check, events, wait, statuses
from carrier import frame


def receive(s):
    data = s.recv(16, socket.MSG_WAITALL)
    length, cmd, status, seq = struct.unpack("!IIII", data)
    return (
        cmd,
        status,
        seq,
        s.recv(length - 16, socket.MSG_WAITALL) if length > 16 else b"",
    )


def bind(s, password=b"test123"):
    s.sendall(frame(9, 1, b"lab\0" + password + b"\0\0\x34\0\0\0"))
    return receive(s)


with socket.create_connection(("127.0.0.1", 2775), 3) as s:
    check("invalid SMPP password blocked", bind(s, b"bad")[1] != 0)
with socket.create_connection(("127.0.0.1", 2775), 3) as s:
    check("transceiver", bind(s)[1] == 0)
    s.sendall(frame(21, 2))
    check("enquire link", receive(s)[:3] == (0x80000015, 0, 2))
    for seq, d in enumerate(["99999001", "99999002"], 3):
        if seq == 3:
            guard.grant([d])
        msg = b"LAB"
        body = (
            b"\0\5\0JAMPA\0\1\1"
            + d.encode()
            + b"\0"
            + b"\0" * 9
            + bytes([len(msg)])
            + msg
        )
        s.sendall(frame(4, seq, body))
        result = receive(s)
        wait(lambda: d in statuses() or result[1] != 0, 4)
        check(
            "SMPP " + d,
            (
                (statuses().get(d) == "ESME_ROK" and result[1] == 0)
                if seq == 3
                else (result[1] != 0 and d not in statuses())
            )
            and sum(e.get("dst") == d for e in events()) == int(seq == 3),
            dict(submit_response=result[1], guard=statuses().get(d)),
        )
    s.sendall(frame(6, 6))
    check("unbind", receive(s)[0] == 0x80000006)
