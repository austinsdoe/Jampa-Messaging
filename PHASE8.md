# Phase 8 • Developer API and integrations

[OpenAPI 3.1 contract](portal/static/openapi.json) · [Console preview](evidence/phase8/api-console.png) · [Offline tests](evidence/phase8/results.txt)

The API uses the Phase 5 tenant login and routing checks, Phase 6 portal and Phase 7 wallet. The web server binds to 127.0.0.1 on port 5086. Production credentials, external webhook destinations and carrier traffic are disabled. Use synthetic data exclusively.

## Send a first message

1. Follow the [Linux prerequisites](PHASE6.md) for Python 3.12, PostgreSQL 17, flock and the portal virtual environment. Stop the old lab and back up the private state directory before upgrading. The launcher applies [migration 005](portal/005.sql) once on startup. It adds explicit verification grants only for seeded synthetic fixtures. Keep the private state and its keys together.
2. From the repository root run the commands below. Use an unused private XDG_STATE_HOME in both terminals if existing fixture routes have expired.

```bash
source .venv/bin/activate
export PATH="/usr/lib/postgresql/17/bin:$PATH"
bash portal/start.sh check
bash portal/start.sh serve
```

3. In a second terminal run the commands below. Open [local sign-in](http://127.0.0.1:5086/login) as developer or owner. The credentials stay on the lab machine.

```bash
source .venv/bin/activate
python -m portal.codes "${XDG_STATE_HOME:-$HOME/.local/state}/jampa/portal" developer
```

4. Open **Integrations**. Create a sandbox key for the Orders application with messages:write and messages:read. Select usage:read for reports and hooks:manage for webhook exercises. Use the default loopback network. Copy the value once. A rotation immediately invalidates the old key and preserves its family, grants and retry history. Revocation also disables the family's subscriptions. Work already accepted stays queued.
5. Paste the key into the explorer. Optionally create a subscription before sending. Choose **POST /v1/quotes** and run the included example. Switch to **POST /v1/messages**. The explorer fills in the last successful quote ID. Click once and save the returned message ID. Clicking again with the same key returns the original result. Use **New request key** for a different logical request.
6. Select **GET /v1/messages/{id}**, paste the message ID and run. The local scheduler processes up to 30 queued API messages per workspace every ten seconds while the server is running. Refresh status and check **Billing & wallets** as owner. The first domestic single-segment notice normally consumes USD 0.02 under initial fixture terms. USD and LRD amounts are decimal strings.
7. Test verification with an otp:write key. Use the verification ID from POST /v1/verifications to read the one-time simulated handset value in Test inbox. Re-enter the bearer key after the page reload. Use the same ID, session, purpose and destination with the six-digit code in POST /v1/verifications/{id}/checks. The sandbox process holds the preview in memory for up to five minutes. Only a keyed verifier, short-lived challenge metadata and an inert placeholder message enter persistent storage. The preview disappears on restart. Never use this test mechanism for a real account.
8. Stop with Ctrl+C. To restore a prior release, use its matching pre-upgrade copy of private state. Preserve the newer ledger separately.

## API reference

Use the Authorization header with Bearer followed by the sandbox key. All POST bodies use application/json and a maximum of 32 KiB. Every mutation, including DELETE, requires an Idempotency-Key of 1–96 letters, digits, dots, underscores or hyphens. Use opaque request identifiers and references. Do not include phone numbers, secrets or customer details in references. The [contract](portal/static/openapi.json) includes request examples, field constraints, success schemas, event format and errors.

| Method and path | Permission | Behavior |
|---|---|---|
| POST /v1/quotes | messages:write | Price a JAMPA service notice, valid for five minutes. The text must fit three segments. Links and unexpanded placeholders are denied. |
| POST /v1/messages | messages:write | Redeem one quote and return 202, Location and the durable ID. |
| POST /v1/messages/bulk | messages:write | Redeem 1–100 distinct quotes. The batch succeeds or rolls back together. Each item includes its lookup path. |
| GET /v1/messages/{id} | messages:read | Retrieve state for a job in this credential family. |
| GET /v1/usage | usage:read | List by ascending sequence. Default 50, maximum 200. Supply limit and the opaque cursor returned as next_cursor. |
| GET /v1/balance | billing:read | Read workspace net, reserved, disputed and available balances. Only owners can grant this scope. |
| POST /v1/verifications | otp:write | Create a five-minute login or order verification with a dedicated synthetic grant. |
| POST /v1/verifications/{id}/checks | otp:write | Verify a challenge once. Five failed attempts lock it. Repeat checks use a new request key. |
| POST /v1/subscriptions | hooks:manage | Register the built-in event receiver. |
| GET /v1/subscriptions | hooks:manage | List family subscriptions and signing key identifiers. |
| DELETE /v1/subscriptions/{id} | hooks:manage | Remove the subscription and prevent further delivery. |

### Retry and abuse controls

- Request IDs appear in X-Request-ID. For ambiguous failures reuse the original idempotency key, method, path and JSON. A tenant transaction serializes concurrent retries. A canonical fingerprint binds the payload. The key family survives rotation. The lab retains successful results indefinitely, including negative verification responses. A retry returns the recorded response even if the resource has since changed. Use GET for its current state.
- Authorization failures return 401 or 403. Cross-family lookups return 404. Invalid JSON or missing keys return 400. Insufficient credit returns 402. Reused quotes, changed prices or conflicting retries return 409. Size and media errors return 413 and 415. Policy denials return 422. For 429 and 503 honor Retry-After. Use a fresh quote if the old quote is stale.
- Rates are 60 calls per family and 240 per workspace per rolling minute. The peer IP must match the configured loopback CIDR. Forwarded addresses are ignored. OTP limits are one minute between sends and three sends per number in ten minutes. Default rolling ten-minute caps are 60 per workspace, 6 per device, 30 per peer, 40 per country and USD 3 equivalent. [CAPS](portal/developer.py) holds the lab values. Replacement invalidates the previous challenge for that family, purpose and destination. OTP throttles create review entries.
- The sandbox accepts only eligible test contacts. The seeded school workspace supports +231000000001 and +12025550123. Role and workspace boundaries are checked on the server. Usage and message reads are family-specific. Balance is tenant-wide for authorized keys. Planned breaking changes should have at least 90 days of notice and migration instructions.

## Example clients

[Python](examples/send.py) · [Node.js](examples/send.mjs) · [PHP](examples/send.php) · [C#](examples/Send.cs)

With the local server running, choose one example. The following Bash session reads a key without placing it in command history. Supply a new JAMPA_REQUEST for a new logical notice. Keep it fixed for retries, including after rotation.

```bash
read -rs -p 'Sandbox key ' JAMPA_KEY
export JAMPA_KEY
export JAMPA_REQUEST=order-1
python examples/send.py
# Alternatives for the same request
node examples/send.mjs
php examples/send.php
mcs -r:System.Runtime.Serialization -out:/tmp/JampaSend.exe examples/Send.cs
mono /tmp/JampaSend.exe
unset JAMPA_KEY JAMPA_REQUEST
```

## Delivery events

The built-in https://receiver.jampa.test/events target is handled inside the tenant transaction without DNS. The HTTPS adapter has an empty approval registry. No caller can supply an arbitrary live URL. An approved partner would need an exact workspace-specific destination, proof of endpoint control by echoing the challenge in X-Jampa-Challenge, and secure signing-key exchange. The adapter validates DNS addresses at connection time, connects to a checked numeric address, authenticates the original hostname with TLS and never follows redirects. The integration suite uses a disposable local TLS certificate and a test-only socket redirection to loopback.

For partner testing, rotate the subscription signing secret in the console to reveal a new value once. Match X-Jampa-Key-ID, reject timestamps outside 300 seconds and verify X-Jampa-Signature with HMAC-SHA-256 in lowercase hexadecimal over the ASCII timestamp, a period and exact request bytes. Use a constant-time comparison. The [reference receiver](portal/hooks.py) persists the normalized event before acknowledgment. Deduplicate by event ID. Use sequence to account for late or repeated delivery.

Any 2xx acknowledges delivery. Transport errors, 408, 429 and 5xx retry after 1, 5, 30, 120 and 720 minutes plus jitter, respecting longer Retry-After delays up to 30 days. Each attempt is signed again. Permanent failures and exhausted retries enter the review queue. Three consecutive failed events pause the subscription. Resume before replaying a dead event. Replay keeps the event ID, records history and never resends or rebills the SMS.

## Offline verification

Install optional test dependencies before disconnecting. Use a non-root Linux environment with OpenSSL, Node.js with fetch, PHP 8.4, Mono including mcs and System.Runtime.Serialization, Chromium and the prerequisites above. Stop the running portal. Browser tests use sandbox-disabled Chromium with local pages only. Run sequentially from the repository root.

```bash
set -e
python -m pip install playwright==1.51.0 openapi-spec-validator==0.9.0 jsonschema==4.26.0
export CHROMIUM=/usr/bin/chromium
for suite in api contract apiweb clients finance moneyweb test browser
do
    bash portal/start.sh "$suite"
done
bash core/lab.sh
python -m unittest discover -q
sha256sum --quiet -c SHA256SUMS
```

To exercise the upgrade with the previous release checked out separately, run `bash portal/upgrade_test.sh /path/to/phase7`. It uses a temporary state directory. Never run test fixtures directly against persistent state.

## Release boundary

This is a single-host offline implementation. The Flask server, scheduler and signing keys are local. External merchant accounts, live operator delivery through Jasmin, real handset OTPs and partner acceptance are outside this run. Before commercial use, provision separate production credentials, a hardened HTTPS ingress, managed secrets, approved destinations, independently operated workers, data retention rules, monitoring and provider-specific qualification. The simulated inbox must remain disabled outside the lab. The current synchronous webhook transport and tenant transaction locks suit lab tests. Production throughput has not been established.
