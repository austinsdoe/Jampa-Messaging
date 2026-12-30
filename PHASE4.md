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

## Executed results

The [Phase 4 evidence folder](evidence/phase4/) includes sanitized test records. The lab used Python 3.12, Jasmin 0.11.1 with the four local patches, RabbitMQ 4.0.5 and Redis 8.0.2 on Linux. Tests used virtual environments and isolated loopback services. The optional Docker build was not exercised. The test harness ran multiple workloads concurrently in isolated environments. Timing is specific to this lab.

| Record | Result | What was observed |
| --- | --- | --- |
| unit.txt | 36/36 | Local models, control boundaries and recovery logic |
| regression.json | 76/76 | 100 lost replies reconciled without a second submission, 16 identical keyed HTTP calls mapped to one job, callbacks handled during Redis downtime, a 1,000-job gateway restart and a 1,000-job broker restore |
| boundary.json | 4/4 | A before-send crash used a new ticket for the original job. An after-send crash recovered the carrier ID. Each job appeared once. |
| repeated.json | 8/8 | Three forced exits during one 1,000-job backlog. All 1,000 submissions recorded once. |
| outage.json | 8/8 | Redis stopped before submission. A deliberate disconnect interrupted delayed receipts. All 200 callbacks for 100 jobs arrived in order per job, including 75 delivered and 25 undeliverable statuses. |
| partner.json | 4/4 | Partner bind cap, throttling, rejected submissions and inbound STOP |
| capacity.json | 5/5 | 600 two-part messages, 1,200 segments, peak four per rolling second |

### Tests that exposed limitations

- **prior-receipts.json** records a pre-fix run with 197 of 200 expected notifications. Three delayed receipts disappeared when the simulator disconnected. The current simulator stores each promised receipt through acknowledgment. The outage run above forced that case again.
- **prior-broker.json** records 980 of 999 eligible submissions at the 100-second checkpoint under load. The last eligible job arrived 101.073 seconds after the first. The final regression met the unchanged deadline with a first-to-last span of 80.758 seconds. It held the one revoked job. Capacity varies under contention. The elapsed times exclude broker boot and are not a service guarantee.
- **negative-pacing.json** demonstrates why average-only pacing is disabled by default. The earlier trial reached eight segments in a rolling second against a five-segment limit. This is a deliberate negative control. A client-side pacer does not impose an aggregate limit on independent producers.

Run `python audit_phase4.py state` on a stopped, private lab directory. The report includes event counts, a hash of the synthetic event file, disposition summaries and per-workload comparisons. The handoff flag covers dispatch and pending local work. Consult the individual checks for callback completeness, deadlines and rate limits. The audit exits nonzero on any failed check even when later observations show that the queue drained. Use only test fixtures with synthetic evidence. Never publish raw state or the queue key.

### Sustained load

Two separate offline 30-minute runs used single-part HTTP submissions paced at ten requests per second. The final build processed 18,000 unique queue IDs with 18,000 matching simulator observations, zero duplicate submissions and no outstanding attempts. Two submissions required automatic recovery from the peer journal. HTTP acceptance latency at the 95th percentile was 53.79 ms. See [soak.json](evidence/phase4/soak.json).

The [earlier Phase 4 run](evidence/phase4/intermediate-load.json) also reconciled 18,000 of 18,000, with HTTP p95 of 58.93 ms. It preceded the simulator receipt retention change. Neither load run requested terminal receipts. Receipt behavior is covered separately in outage.json and regression.json. These results measure lab submission, with no prediction of handset delivery, commercial capacity or real carrier performance.
