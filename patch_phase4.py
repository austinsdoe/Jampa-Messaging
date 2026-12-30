"""Jampa changes for pinned 0.11.1 after patch_private.py, isolated lab only."""

import hashlib
import sys
from pathlib import Path

import jasmin


def edit(name, digest, edits):
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("isolated venv required")
    p = Path(jasmin.__file__).parent / name
    if hashlib.sha256(p.read_bytes()).hexdigest() != digest:
        raise RuntimeError(name)
    s = p.read_text()
    for old, new in edits:
        if s.count(old) != 1:
            raise ValueError(old)
        s = s.replace(old, new)
    compile(s, str(p), "exec")
    p.write_text(s)


edit(
    "managers/listeners.py",
    "3ce8cdc906b33682d759447794504f4a57edf8de2694db023d4b6855c3511f41",
    [
        (
            "                # Send DLR to DLRLookup",
            """                import recovery
                if recovery.http_receipt(self.SMPPClientFactory.config.id,routable.pdu.dlr['id']):
                    return
                # Send DLR to DLRLookup""",
        ),
        (
            "            d = self.SMPPClientFactory.smpp.sendDataRequest(SubmitSmPDU)",
            """            import recovery
            recovery.ticket(msgid,SubmitSmPDU)
            d = self.SMPPClientFactory.smpp.sendDataRequest(SubmitSmPDU)""",
        ),
    ],
)
edit(
    "managers/clients.py",
    "e11281c668dbcd05e918b17fc0116f413121eb1de51f78ad79609f12c3bd7f66",
    [
        (
            "        c.body=guard.seal",
            """        if source_connector == 'httpapi' and dlr_url is not None:
            import recovery
            recovery.subscribe(c.properties['message-id'],dlr_level,dlr_method)
            dlr_url=None  # only the Jampa durable worker emits HTTP receipts
        c.body=guard.seal""",
        )
    ],
)
edit(
    "protocols/http/endpoints/send.py",
    "ca41f468b9e9cea23f390172ebf5632e093e5027be8a822a2575c1345ef8ce96",
    [
        (
            "            # Get number of PDUs",
            """            import recovery
            key=updated_request.getHeader(b'idempotency-key')
            prior=recovery.reserve(user.uid,key,updated_request.args)
            if prior is not None:
                response={'return':prior or 'Conflicting or pending request','status':200 if prior else 409}
                return
            # Get number of PDUs""",
        ),
        (
            "                self.stats.inc('success_count')",
            """                recovery.finish(user.uid,key,c.result)
                self.stats.inc('success_count')""",
        ),
    ],
)
