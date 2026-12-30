"""Second isolated lab profile after patch_lab.py. Use an empty broker only."""

from pathlib import Path
import jasmin
import hashlib
import sys

assert sys.prefix != sys.base_prefix
d = Path(jasmin.__file__).parent / "managers"


def change(name, sha, edits):
    p = d / (name + ".py")
    if hashlib.sha256(p.read_bytes()).hexdigest() != sha:
        raise RuntimeError(str(p))
    s = p.read_text()
    for old, new in edits:
        assert s.count(old) == 1, old
        s = s.replace(old, new)
    compile(s, str(p), "exec")
    p.write_text(s)


change(
    "clients",
    "10542aeede1ef96e0c4d318a7f1d0b8650fd8e3dc424e0c52d964c2c65a7f07e",
    [
        (
            "named_queue_declare(queue=submit_sm_queue)",
            "named_queue_declare(queue=submit_sm_queue, durable=True)",
        )
    ],
)
change(
    "content",
    "b59c0c6f4a8113338104f850a213e7beeb56a3c2663a0db9b8eb0097e8669a31",
    [
        (
            "props['reply-to'] = replyto",
            "props['delivery-mode'] = 2\n        props['reply-to'] = replyto",
        )
    ],
)
change(
    "listeners",
    "51c3ed5771726109027b331741863dfbc51406027f50546d3da8772f6dc9c7d1",
    [
        (
            "            guard.mark(msgid, r.response.status.name)",
            """            if r.response.status == CommandStatus.ESME_ROK:
                guard.link(self.SMPPClientFactory.config.id, r.response.params['message_id'], msgid)
            guard.mark(msgid, r.response.status.name)""",
        ),
        (
            "                # This is a DLR !",
            """                # Journal receipt evidence independently of the transient cache.
                import guard
                guard.receipt(self.SMPPClientFactory.config.id, routable.pdu.dlr['id'], routable.pdu.dlr['stat'])""",
        ),
    ],
)
