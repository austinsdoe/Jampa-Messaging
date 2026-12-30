"""Lab 3. Apply once after patch_lab and patch_durable."""

from pathlib import Path
import jasmin
import hashlib
import sys

assert sys.prefix != sys.base_prefix


def edit(name, sha, old, new):
    p = Path(jasmin.__file__).parent / name
    if hashlib.sha256(p.read_bytes()).hexdigest() != sha:
        raise ValueError(name)
    s = p.read_text()
    if s.count(old) != 1:
        raise ValueError(name)
    s = s.replace(old, new)
    compile(s, str(p), "exec")
    p.write_text(s)


edit(
    "protocols/http/endpoints/send.py",
    "e02ffd880cfd1d7ee8f6b48762db93c11b0fa4c7973e13935da1fc17f7527f7f",
    "            # Update CnxStatus",
    """            import guard
            if not guard.permitted(updated_request.args[b'to'][0]):
                raise UrlArgsValidationError("No lab grant")
            if b'dlr-url' in updated_request.args and updated_request.args[b'dlr-url'][0]!=b'http://127.0.0.1:9080/dlr':
                raise UrlArgsValidationError("Callback outside lab")
            # Update CnxStatus""",
)
edit(
    "protocols/smpp/factory.py",
    "dacefa0131d1fc218cd2a147051d3c4060b913b65c59393f3e98c4fd329578a4",
    "        # Make Credential validation",
    """        import guard
        if not guard.permitted(SubmitSmPDU.params['destination_addr']):
            raise SubmitSmRouteNotFoundError()
        # Make Credential validation""",
)
edit(
    "managers/clients.py",
    "1060da08a7c0253b5e7f746bc5929a65babce8bc954d02a2fe70213747f79288",
    "        yield self.amqpBroker.publish(exchange='messaging', routing_key=pubQueueName, content=c)",
    """        import guard
        c.body=guard.seal(c.properties['message-id'],cid,c.body)
        yield self.amqpBroker.publish(exchange='messaging', routing_key=pubQueueName, content=c)""",
)
edit(
    "managers/listeners.py",
    "aa429d2e6f31aee8c3ef38b9f0a692cb40a2efe98f5afdfef067a4ee1f73859f",
    "            SubmitSmPDU = pickle.loads(message.content.body)",
    """            import guard
            SubmitSmPDU = pickle.loads(guard.unseal(msgid, self.SMPPClientFactory.config.id, message.content.body))""",
)
# End abandoned bind transactions immediately, before a later session starts.
edit(
    "protocols/smpp/protocol.py",
    "1516931cee55a30e67d68c9a658be9f9988219f0a9cfead2aab5c47bb452f055",
    "        twistedSMPPClientProtocol.connectionLost(self, reason)",
    """        for tx in list(self.outTxns.values()):
            if tx.request.commandId.name.startswith("bind_"):
                self.endOutboundTransactionErr(tx.request, ConnectionError("lab bind interrupted"))
        twistedSMPPClientProtocol.connectionLost(self, reason)""",
)
