# Evidence register | 30 December 2026 UTC

These top-level files document the historical v0.1 baseline. See [Phase 4](../PHASE4.md) for current results. The repeated checks below exercise different versions and workloads. Do not add their counts together as a pass rate.

| Evidence | Role |
| --- | --- |
| unit.txt | 20 local harness and model tests including replay, split receipts, accounting and control boundaries |
| stock.json | Unmodified Jasmin 0.11.1. Two observed submissions for one destination and the request/response attribute exception. The timeout baseline was stopped after reproducing the duplicate. |
| lab.json | First guarded build. Two early restart snapshots failed because the queue had not drained. Final reconciliation succeeded. Separate 18,000-request pacing run. |
| repeat.json | Another guarded run. One in-flight job was observed by the peer but its local status did not finish. |
| fault.json | Volatile cache and non-durable queue failure baseline. An empty queue is not a privacy success. |
| durable.json | Persistent queue and receipt journal. Obsolete bind timeout interrupted the drain. |
| repair.json | Durable queue, protected outbound body, reconnect after simulated link restoration and independent inbox recovery. |
| private.json | Intermediate reconnect profile. Timing-dependent receipt race, in-flight snapshot and stale bind behavior. Failed throughput follow-on is not an accepted benchmark. |
| finaltest.json | Bind-cleanup patch. Forced kill left one record uncertain and absent from the simulator. Do not claim exactly-once behavior. |
| regression.json | Additional grant, callback and traffic-stop probes. Native receipt failure retained. |
| clean.json | Clean source build from the packaged three patches. 61 of 62 checks passed. The native callback was absent in the controlled volatile cache interruption. The journal and inbox recovery passed separately. |
| capacity.json and strict.json | 600 two-part messages in each run. Nominal and conservative test-client pacing, respectively. |
| boundary.json | Intentional crash on each side of the handoff. Synthetic proof before replacement only. |
| partner.json | Session cap, throttling, denied-traffic isolation and inbound STOP. |
| soak.json | Protected durable profile, before the later bind cleanup change. Separate sustained workload. |
| lab-timing.csv and soak-timing.csv | One row per synthetic request. Wire count is the receiver's observation. Queue latency measures HTTP response, not handset delivery. |

Prefix 99912 means timeout, 99994 forced restart, 99995 steady load, and 99998 multipart throughput. Evidence hashes for complete receiver logs identify the original local test runs. Those logs are not distributed. SHA256SUMS covers the shipped source and sanitized evidence. A successful audit does not guarantee production privacy, approval or reliability.
