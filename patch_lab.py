"""Apply only to an isolated 0.11.1 virtual environment."""

import pathlib
import sys
import hashlib

assert sys.prefix != sys.base_prefix
import jasmin

p = pathlib.Path(jasmin.__file__).parent / "managers/listeners.py"
if (
    hashlib.sha256(p.read_bytes()).hexdigest()
    != "7e0bf50f31bd8b5a0fc496f1b12193cfc23deee0faabd21b367845b79b25b0dd"
):
    raise SystemExit("Unexpected listener. Use fresh pinned venv.")
s = p.read_text().replace("_pdu.response", "r.response")
i = s.index("            # Finally: send")
j = s.index("    @defer.inlineCallbacks", i)
s = (
    s[:i]
    + """            import guard
            if not guard.claim(msgid, SubmitSmPDU.params['destination_addr']):
                self.submit_retrials.pop(msgid,None)
                yield self.ackMessage(message)
                return False
            d = self.SMPPClientFactory.smpp.sendDataRequest(SubmitSmPDU)
            d.addCallback(self.submit_sm_resp_event, message)
            yield d
        except Exception as exc:
            # Durable inflight is uncertain even if marking fails. Never blind retry.
            import guard
            self.log.error("Lab holding %s (%s)", msgid, type(exc).__name__)
            guard.mark(msgid,"uncertain")
            self.submit_retrials.pop(msgid,None)
            yield self.ackMessage(message)
            return False

"""
    + s[j:]
)
i = s.index("            # It is a final submit_sm_resp")
s = (
    s[:i]
    + """            import guard
            guard.mark(msgid, r.response.status.name)
            self.submit_retrials.pop(msgid,None)
"""
    + s[i:]
)
i = s.index("                # Message must be retried ?")
j = s.index("                # Do not log text", i)
s = (
    s[:i]
    + """                # Lab records refusal; no automatic retries.
"""
    + s[j:]
)
compile(s, str(p), "exec")
p.write_text(s)
