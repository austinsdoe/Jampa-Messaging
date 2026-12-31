# Offline verification • 31 December 2026

The final rerun used PostgreSQL 17.12, Python 3.12 and Psycopg 3.2.10. Gateway mode used patched Jasmin 0.11.1, Redis, RabbitMQ and a local SMPP simulator. No credentials, raw gateway state or real traffic are included.

| Record | Passed | Coverage |
| --- | --- | --- |
| [postgres.txt](postgres.txt) | 37/37 | Login isolation, rollback, scoped replay, backoff, encoding, spending caps, cancellation, expiry, routing and receipts |
| [regression.txt](regression.txt) | 36/36 | Existing Phase 4 unit and model tests |
| [gateway.jsonl](gateway.jsonl) | 15/15 | PostgreSQL through Jasmin to loopback SMPP and back, including domestic, inbound, outbound and a suspended queued job |
| [recovery.txt](recovery.txt) | 4/4 | Concurrent submissions, immediate cluster shutdown, safe recovery and a restored copy |

The 1,000-job workload split jobs equally between two tenants. The 100 repeated requests returned existing IDs. Two interrupted handoffs stayed unknown with reserved exposure. The other 998 were accepted by the in-process simulator. Restoring into a second database preserved division by tenant, encrypted payloads, reservations, attempts and initial audit entries. This workload is separate from the four eligible SMPP transmissions. No live SMS or real settlement occurred.

An early receipt-collision check found a parameter-binding error in the quarantine update. The corrected test keeps the second handoff uncertain and prevents conflicting evidence from finalizing the first message. Early harness runs also revealed a reused request key, an invalid key character and accidental discovery of database tests during the standalone gateway suite. The final logs cover the corrected harness. The previous Phase 4 long-duration results remain historical.
