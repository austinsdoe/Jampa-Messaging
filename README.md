# Jampa Messaging | Jasmin carrier lab

Technical evaluation for a self-hosted SMS gateway. This is an isolated engineering lab with simulated accounts and locally generated traffic. Do not deploy it as a messaging service or connect it to a carrier. Do not reuse its credentials.

## Scope

The carrier is a loopback SMPP test double. It receives real SMPP PDUs from Jasmin, generates synthetic submit responses and delivery receipts, and writes independent JSON Lines events. All actual gateway integration tests use the Jasmin Python distribution. The policy and accounting models in model.py are isolated examples, not a commercial billing system. All test numbers begin with 999.

- carrier.py listens on 127.0.0.1 ports 2776 (SMPP) and 9080 (lab control and HTTP receipts).
- configure.py uses the disposable local jCli console on 8990. The Jasmin HTTP and SMPP interfaces use 1401 and 2775.
- run.sh starts a dedicated RabbitMQ and Redis instance. It creates no operator route. Use a disposable network namespace with no external network, no pre-existing services, no mounted secrets and no published ports.
- The lab guard uses one synthetic tenant. Approvals expire after one hour. The simulator audit contains synthetic destinations and lengths only. A test account is deliberately hardcoded for reproducibility.
- No live sender, production database, wallet, financial settlement, end-user portal, business registration or operator agreement is included.

## Local unit tests

Run Python 3.12 in an isolated virtual environment. Install the locked dependencies using the included requirements.txt, then run the following command from this directory.

    python -m unittest discover -v

Unit tests use temporary stores. They do not need a live gateway.

## Repeat the isolated gateway suite

The Dockerfile is an optional packaging recipe. The original evaluation used extracted Debian 13 packages and a Python virtual environment. Use Docker on a test host, not on an existing production or MOH service. Building requires download access. Each test container must start fresh with networking disabled. Never mount an existing RabbitMQ data folder.

    docker build -t jampa-jasmin-lab:0.1 .
    docker run --rm --network none -e COUNT=200 jampa-jasmin-lab:0.1
    docker run --rm --network none jampa-jasmin-lab:0.1 bash run.sh faults
    docker run --rm --network none jampa-jasmin-lab:0.1 bash run.sh capacity
    docker run --rm --network none -e STRICT=1 jampa-jasmin-lab:0.1 bash run.sh capacity
    docker run --rm --network none jampa-jasmin-lab:0.1 bash run.sh soak

The default test includes a forced process kill and a restart. The word “Killed” appears in the shell log by design. A failed check returns a nonzero status after the run. The known native callback failure in the volatile Redis test should remain visible even if journal recovery passes. Inspect each row rather than treating every nonzero run as a harness fault. Setting FAULTS=1 includes these probes in the default test. The soak takes about 30 minutes plus startup. The default COUNT is 18000. To retain fresh evidence, omit --rm and copy /lab/state/tests.jsonl using docker cp. Treat runtime files as private and discard the container after review.

## Patch order and reproducibility

1. Inspect Jasmin 0.11.1 source and verify its SHA-256 against the Dockerfile. The build expects Python 3.12 with setuptools 75.8.0 for pkg_resources and telnetlib availability. The installed Python package list is in requirements.txt.
2. In a clean, isolated virtual environment apply patch_lab.py, patch_durable.py and patch_private.py in this order. They check source fingerprints, then modify the installed lab copy in place. Each step is intended to run once. The first two profiles are diagnostic intermediates. Use all three for a fresh current run.
3. The first modification uses the submission response for DLR mapping and guards a queue job against repeat submissions after uncertainty. Explicit throttling and failures are recorded without automatic retry. A provider decision is still needed for safe retries.
4. The second makes the submission queue and messages durable and records carrier IDs and terminal receipts outside Redis. Existing transient queues are incompatible. No migration of a live broker is supported.
5. The third validates lab destination grants at ingress and dispatch, restricts callback URLs, protects serialized outbound bodies with the cryptography library, and cancels abandoned bind transactions. The test key is local and ephemeral. Production requires independent managed keys, authenticated service identities and a reviewed recovery policy. Metadata, all message classes and internal broker records are not covered by the outbound body envelope.
6. The shell runner assumes Python and the broker tools are in PATH, JASMIN_SRC identifies the verified extracted source, ROOT_PATH points to a new private runtime directory, and the current folder contains no state directory. The lab scripts use Linux process management, loopback networking and a dedicated Erlang node. No repair script targets an existing gateway.

## Simulator scenarios

| Destination prefix | Synthetic behavior |
| --- | --- |
| 9990 or 9999 | Accept and return a delivered receipt if requested |
| 9991 | Record the first submit but omit its response |
| 9992 | Reject invalid destination |
| 9993 | Accept then report UNDELIV |
| 9994 | Emit the delivery receipt twice |
| 9995 | Delay the receipt |
| 9996 | Throttle the first submit |
| 9997 | Disconnect after first submission |
| 9998 | Accept and send no final receipt |

The /pause and /resume endpoints model link interruption and reconnection. The test-only /dlr endpoint accepts local callbacks. These endpoints are not authenticated. Keep them offline. Events use a local test sequence and deliberately do not represent actual carrier billing.

## Interpretation and remaining work

The guard deduplicates a Jasmin queue job. Two independent HTTP calls can still create different jobs. A durable upstream application idempotency key, account-bound consent, accurate billing, real-time shutdown across nodes, production receipt reconciliation, controlled retention, destination verification, backed-up keys, and independent staff review remain necessary. The simulated inbox test uses recover_events.py to verify single insertion even after a late callback. It does not deliver production webhooks. The direct HTTP and SMPP policy parity test is an executable model, not a carrier comparison. This lab is not suitable for real OTPs or personal data.

See evidence/ for the executed test records. Runtime logs, signing material, generated keys, actual queue contents, upstream binary distributions and real customer data are excluded. The Jasmin project is distributed under Apache 2.0. The upstream copyright notice and license accompany these patch instructions. No additional open-source license is granted here for original Jampa code.

## Additional isolated probes

    docker run --rm --network none jampa-jasmin-lab:0.1 bash run.sh partner
    docker run --rm --network none jampa-jasmin-lab:0.1 bash run.sh boundary

The partner probe uses three test binds, a burst across two sessions and one synthetic inbound STOP. This verifies routing to a local inbox only. There is no real subscriber suppression service. The boundary probe deliberately terminates the local daemon at two defined execution points. It uses definitive evidence from a closed simulator and controlled process exits for the single pre-submit replacement. Never infer a safe retry from a missing delivery receipt in production.

The nominal capacity mode deliberately tests average pacing against a stricter rolling window. Expect the burst check to fail in the nominal mode. STRICT=1 waits for acknowledgments before reusing capacity. This is test-side pacing on an isolated connector, not a shared production rate limiter. Use the raw per-test checks to distinguish failure cases and recovery. A nonzero result in the forced-restart suite can also occur if the killed worker had a submission in flight. Use reconcile.py for read-only accounting against the synthetic event ledger. It never replays messages.
