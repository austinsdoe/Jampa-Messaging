# Jampa Messaging | Phase 5

**Scope** • Internal messaging core and offline integration with the Phase 4 Jasmin lab. This build contains no live carrier route. Operators, regulatory authorization, credentials and real money remain outside the lab.

## Components

| Path | Responsibility |
| --- | --- |
| [core/001.sql](core/001.sql) | Tenant roles and policies, sender and destination grants, route records, logical messages, parts, outbox, exposure, audit, attempts, review and receipts |
| [core/002.sql](core/002.sql) | Policy serialization, tenant revisions, provider and destination limits, dedicated account ownership, durable backoff |
| [core/engine.py](core/engine.py) | Tenant-bound service, segmentation, routing, reservation, cancellation, lease and result processing |
| [core/worker.py](core/worker.py) | Fair polling, stale-attempt recovery, local simulator and guarded Jasmin integration |
| [core/lab.sh](core/lab.sh) | Disposable cluster setup, test selection, shutdown and cleanup |
| [evidence/phase5](evidence/phase5/) | Sanitized test evidence |

## Transaction and routing rules

1. A trusted host selects a dedicated database login and encryption key per tenant. PostgreSQL uses session_user for row isolation. A user-supplied tenant parameter cannot change the login. The service rejects superuser and bypass-RLS sessions. Login roles are internal service identities. Do not issue SQL credentials to customers.
2. Submit one destination at a time with a stable key and credential family. Matching retries return the same UUID. A changed payload under the same key is rejected. The service encrypts the body with the tenant key and binds it to the job UUID. Synthetic recipient identifiers remain visible to authorized database readers.
3. Classify origin from the verified tenant and destination from the permission record. The lab stores explicit network and country data. An unknown network, missing sender, wrong purpose, suppressed destination or unsupported corridor stops routing. Eligibility precedes priority, buy price and the stable route-code tie breaker. An approved backup is eligible only on a new submission. A queued job cannot switch routes silently.
4. A rate, currency, policy revision, alias, account and route version are captured with the job. An internal quote uses eight-decimal prices per part and a maximum spend. The fixture requires at least 20 percent gross margin. The same commit writes an exposure reservation, part records, queue entry and audit history. A database error rolls all of them back. The engine supports one currency per tenant and has no conversion service. USD fixtures and the LR and US corridors are illustrative. These reservations implement risk limits only. Wallet postings and customer payments belong to Phase 7.
5. A worker claims a short lease. Its UUID and generation must both match at dispatch. A transaction-level advisory lock serializes changes within one tenant. A poll gives each configured tenant one turn. Recheck eligibility, expiry, account and destination capacity, budget and policy before creating an attempt. Admission limits count planned parts across workers sharing the same tenant database identity. They do not guarantee a particular wire rate after gateway buffering.
6. The handoff transaction removes the queue entry before an external operation. If the worker dies, an expired unstarted lease can be claimed again. A possibly transmitted attempt becomes unknown and keeps its reservation. Late evidence can settle it. Only proven temporary refusal at the core boundary enables a bounded retry, with 10, 60 and 300 second delays plus jitter and account backoff. Permanent refusal releases the reservation. In the Jasmin test adapter a throttle is treated as final to avoid competing retry owners.
7. A gateway ID does not imply carrier acceptance. The Jasmin lab uses the opaque attempt UUID as the request key. The listener checks the PostgreSQL authorization again before it creates a carrier ticket. Pending work is denied when authorization changes. The final check and the socket write are distinct operations. No distributed atomic stop guarantee is made.
8. The worker reads the private Phase 4 journal. It associates a carrier reference with an account and distinct attempt. Unknown receipt keys stay unmatched. Early receipts reconcile on acceptance. Only all confirmed parts produce delivered status. Conflicts and identifier reuse go to review. The receipt method is a trusted internal boundary and cannot authenticate public callbacks.

## Running the checks

Use a disposable Linux environment as a non-root user. Python 3.12 and the PostgreSQL 17 server and client commands must be on PATH. Install core/requirements.txt into an isolated virtual environment before disconnecting the test host from external networks. The gateway test also requires the Jasmin environment, Redis, RabbitMQ, Erlang and the four fingerprinted patches described in the [lab README](README.md). The existing Dockerfile is for the older standalone gateway lab.

Run each of the following from the repository root. The first two commands require only the core dependencies and PostgreSQL.

```bash
bash core/lab.sh
bash core/lab.sh stress
```

The scripts start fresh clusters on 127.0.0.1 port 15437 with generated SCRAM passwords. Run them sequentially on a single host. The stress mode issues an immediate stop only against the cluster it created. It restarts the cluster, processes safe work, backs up to a custom-format dump and restores to a second database under the same cluster roles and temporary keys. The trap removes the temporary directory and keys at exit. This is a database restore exercise. Cross-host key recovery and high availability still need separate qualification.

For gateway integration use a fresh lab copy without a state directory. Set JASMIN_SRC to the verified extracted 0.11.1 directory and ROOT_PATH to an unused private runtime directory. Use a network namespace with loopback only. Run the gateway mode once per fresh workspace.

```bash
bash core/lab.sh gateway
```

This mode keeps the Phase 4 gateway-only unit suite separate from the integrated checks. It uses two synthetic tenants, a single local connector and 999-prefixed wire aliases. All external destinations and provider credentials are excluded. Keep raw state, test logs, database files and keys private.

## Internal interface

Inside the initialized disposable lab, a trusted host can call the core directly.

```python
from core.engine import lab
from core.worker import cycle

school = lab("school")
job = school.submit("notice-1", "+231000000001", "School opens Monday", max_cost="0.05")
cycle([school])
print(school.get(job))
```

The default in-process simulator records acceptance only. The separate Jasmin adapter accepts single-part ASCII GSM-7 text under the fixture sender. Unicode and multipart planning are tested in the core. The Phase 4 harness tests transport segmentation separately. The lab uses named template grants without a full template rendering service. External HTTP endpoints, public credential management, production secrets, campaign approvals, multi-node fencing, mobile money and live carrier certification are outside this release.
