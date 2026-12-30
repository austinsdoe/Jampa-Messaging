# Phase 4 | Jasmin 0.11.1 recovery lab

The release target is a reproducible offline experiment for Jampa Messaging. Commercial traffic remains disabled. Use a new private workspace for each run. Keep the simulator, worker and gateway together in one network namespace. The lab assumes one active gateway, one callback worker, a trusted simulator and an intact local SQLite store.

## What the gateway does

**Request retries.** Set the HTTP header `Idempotency-Key` to an opaque reference of 1–96 ASCII letters, digits, dots, underscores or hyphens. For example, use `invoice-428-reminder-1` for retries of the same reminder. The authenticated user and key identify a reservation. A fingerprint covers the validated arguments excluding the password. An identical completed request returns the original queue ID. A conflicting or unresolved reservation returns HTTP 409. A failed or interrupted request can leave a pending reservation. Inspect it before any action. Retain the reservation throughout the retry window. The lab keeps it for the life of its database. Independent calls without a key have independent identities. SMPP clients remain responsible for upstream request identity.

**Gateway handoff.** A dispatch transaction checks grants, expiry and stop controls and assigns a unique ticket to a queue job. The lab reserves the five-character SMPP service_type field for its single-part ticket. The simulator commits its acceptance or refusal before replying. A missing reply first becomes uncertain. A worker reconciles that state against the peer's committed outcome. Acceptance establishes carrier submission only. The user may still receive a negative terminal receipt.

**Crash recovery.** The runner reaps the old process before starting recovery. Startup seals the old ticket before allowing RabbitMQ redelivery. Sealing competes atomically with simulated carrier acceptance. The original ID follows the job and eligibility is checked again. A denied or expired grant prevents submission. Never run startup reconciliation alongside a surviving gateway.

| Evidence available | Action |
| --- | --- |
| Accepted with a carrier ID | Restore the mapping and record ESME_ROK. Suppress replay. |
| Confirmed rejection or throttling | Preserve the rejection. No automatic resend. |
| Interrupted in flight with an unused ticket that the simulator can permanently fence | Close the old ticket. Only redelivery of the original queued job may obtain a fresh ticket. |
| Unknown timeout, missing ticket or ambiguous multipart handoff | Hold for review. An absent receipt cannot establish non-delivery. |
| Conflicting terminal statuses or ambiguous carrier ID | Hold the terminal callback for review. A late conflict cannot recall an already delivered notification. |

The shared ticket table is a simulator capability. Live routes need written operator semantics for query, idempotency or cancellation. Disable automatic replacement for any route without equivalent evidence. The lab has a 99,999-ticket limit per fresh database. It does not coordinate multiple sites or restore lost broker data.

**Delivery callbacks.** The patched HTTP route persists subscriptions before broker publication. It uses a separate HTTP worker instead of depending on volatile Redis mappings. The worker reads committed responses and terminal receipts, preserves level order and requires HTTP 200 with the exact ACK/Jasmin body. Failure backs off from 250 ms to 30 seconds and routes the eighth failed attempt to review. A network interruption can repeat a callback. The receiver deduplicates by job and level and rejects contradictory data. The worker has a fixed local target, disables redirects and ignores proxy environment variables. Its compact callback fields and synthetic error values are lab fixtures. A real receiver needs authenticated requests, operator error mappings and a persistent idempotent inbox. Native downstream SMPP delivery and upstream Jasmin's Redis lookup remain separate paths.

## How to verify

Build the isolated image with the README instructions or use the pinned Linux virtual environment. Each command needs a fresh state directory. All profiles use synthetic numbers. Shell options below apply to the direct runner.

| Command | Evidence required |
| --- | --- |
| `python -m unittest discover -v` | Claims, access control, data protection, receipt conflict, retry budget, restart and race checks |
| `FAULTS=1 COUNT=1000 bash run.sh` | Lost replies, duplicate events, worker and gateway crashes, Redis loss, cold broker restart and final traffic |
| `bash run.sh boundary` | Forced exits immediately before send and after response, one submission for each original ID |
| `bash run.sh repeated` | Three forced exits during one 1,000-job backlog |
| `bash run.sh outage` | 100 jobs on four reused destinations with Redis stopped before sending |
| `bash run.sh partner` | Partner binds, aggregate throttling, blocked traffic and inbound STOP |
| `STRICT=1 bash run.sh capacity` | 600 two-part messages within a rolling five-segment budget |
| `STRICT=0 bash run.sh capacity` | Negative control for average pacing. A burst above five is a failed rate check. |
| `bash run.sh soak` | 18,000 single-part requests over 30 minutes at 10 requests per second |

Inspect state/tests.jsonl and the worker log before disposing of the lab. To investigate without modifying data, open state/guard.db in read-only mode and run the following queries.

```sql
SELECT status, count(*) FROM attempts GROUP BY status;
SELECT decision, count(*) FROM repairs GROUP BY decision;
SELECT level, state, count(*) FROM outbox GROUP BY level, state;
SELECT count(*) FROM requests WHERE job IS NULL;
SELECT count(*) FROM attempts WHERE status IN ('inflight','uncertain','retryable','review');
```

If pending records remain, freeze dispatch and preserve the database, its WAL, broker volume and queue key together. Check the original job, ticket, mapping and peer evidence. Restore an interrupted worker with the same environment and database after confirming the old worker exited. Never clear a claim to force a resend. Escalate missing proof, expired permissions, ambiguous segment results and inconsistent backups. Do not export live state into GitHub.

## Simulator receipt recovery

The carrier simulator stores promised receipts with its acceptance decision. Each receipt copy stays pending until an SMPP deliver_sm_resp succeeds on its session. The simulator redelivers unacknowledged copies after reconnect or timeout. The receiver may therefore see the same event more than once. The outage batch deliberately closes the link with a delayed receipt pending and reopens it while Redis stays offline. A real carrier that never sends a receipt cannot be forced to report delivery by this software. Silent jobs remain unconfirmed.

Multipart segmentation and pacing have separate tests. The lab withholds terminal success on ambiguous multipart evidence. It does not implement commercial per-segment billing or provide end-to-end multi-part delivery proof. The system has no live authentication material, commercial routes or approved sender identities.
