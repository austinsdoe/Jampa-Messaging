# Phase 11 • Jampa Messaging private infrastructure pilot

[Dashboard](evidence/phase11/infrastructure.png) · [Installer](ops/install.sh) · [Compose](ops/compose.yaml) · [Service controller](ops/control.sh) · [Local qualification](evidence/phase11/results.txt) · [Docker qualification](evidence/phase11/docker.txt)

This is a single-host engineering pilot for synthetic traffic. Keep customer onboarding, public ingress, live payments and carrier connections disabled. Use a dedicated Ubuntu VM. Do not install alongside another project or on a server holding real records.

## What runs

| Service | Boundary | Restart and persistence |
|---|---|---|
| Web | Nginx TLS on host loopback 8443, Gunicorn on internal loopback 5086, scheduler and PostgreSQL 17 on internal loopback 15437 | The supervisor exits on a child failure or persistent readiness failure. Docker restarts the service. The PostgreSQL cluster and application keys stay together under the data mount. |
| Gateway | Separate network namespace with no external interface, patched Jasmin 0.11.1, RabbitMQ, Redis, synthetic carrier, recovery process and separate fixture core | Disposable on restart. Three fixed probes exercise domestic, outbound and inbound routes every ten minutes. Only aggregate health crosses a shared status directory. |
| Host | systemd monitoring, local system log, scheduled encrypted backups and release controller | Private state in /var/lib/jampa-pilot, backups in /var/backups/jampa-pilot and releases in /opt/jampa-pilot. |

The portal uses the Phase 10 simulator. It never forwards customer jobs or credentials to the gateway probe. This separation allows real SMPP and receipt testing without enabling delivery to subscribers. The gateway test window is bounded by fixture dates, balances and grants. Never extend customer permissions to keep a test green.

## Install on a dedicated VirtualBox guest

1. Create **jampa-msg-srv01** with Ubuntu Server 24.04 LTS x86-64, 4 virtual CPUs, 8 GB RAM and a 100 GB disk. Use NAT plus a host-only adapter or an isolated bridged lab network. Enable OpenSSH for administration. Reserve port 8443 on the guest. The station needs package and registry access during installation.
2. Clone [the repository](https://github.com/austinsdoe/Jampa-Messaging) and review the revision. Use an unmodified checkout. The installer runs as root and installs missing packages, enables Docker, creates dedicated directories and registers timers. It does not open firewall ports.

```bash
sudo apt-get update
sudo apt-get install -y git
git clone https://github.com/austinsdoe/Jampa-Messaging.git
cd Jampa-Messaging
git log -1 --oneline
sha256sum --quiet -c SHA256SUMS
sudo bash ops/install.sh
sudo jampa-pilot status
sudo systemctl list-timers 'jampa-*'
```

3. Prefer an age recipient held by a separate recovery operator. To use that option on first installation, supply the path to a file with one age public recipient as the installer argument. Without that argument the host generates /opt/jampa-pilot/identity. Store the private recovery key securely off the machine and test it. Never put it in Git, a ticket or chat.
4. Forward local port 8443 over SSH. With PuTTY, use Connection → SSH → Tunnels, source 8443, destination 127.0.0.1:8443, Local, Add. Connect to the guest and leave PuTTY running. Alternatively use the following command from the workstation, substituting the user and VM address.

```bash
ssh -N -L 8443:127.0.0.1:8443 austin@jampa-msg-srv01
```

5. Verify the pilot certificate fingerprint over the trusted SSH connection. Transfer only the public certificate to the test workstation via the authenticated SSH channel. Configure trust for a dedicated test profile. Never accept an unexplained certificate change. Visit [local pilot](https://localhost:8443/login). Obtain the synthetic owner and administrator logins privately. The command also displays a recovery code. Do not share the terminal output.

```bash
sudo openssl x509 -in /var/lib/jampa-pilot/tls/server.crt -noout -fingerprint -sha256
sudo jampa-pilot login owner
sudo jampa-pilot login admin
```

6. Use separate browser profiles. Confirm the owner can use Campaign studio and the administrator can open Infrastructure. Review alerts, routes, queue depth, uncertain submissions and incidents. TLS credentials are valid for 90 days by default. Monitor alerts within seven days of expiry. Replace the certificate and matching private key together in the TLS directory, retaining UID 10001 ownership and private permissions, then restart the web service and verify trust.

## Operations and monitoring

```bash
sudo jampa-pilot status
sudo jampa-pilot logs
sudo journalctl -u jampa-monitor -u jampa-backup -t jampa-pilot --since today
sudo jampa-pilot backup
```

The readiness endpoint checks PostgreSQL access and a scheduler heartbeat under 120 seconds old. The gateway checks process ports and an actual synthetic receipt cycle. A missing or stale gateway heartbeat turns the panel unhealthy after 90 seconds. Receipts age out after 12 minutes. The host monitor runs every two minutes and restarts unhealthy containers. Low disk, an aging backup or certificate produces a local alert. Collect the Docker logs with the controller and review the local system journal. No external paging destination is configured.

A backup is scheduled every 12 hours. The dashboard warns after 26 hours without a successful local snapshot. It also warns if free disk falls below the greater of 10% or 512 MiB. Plan space for the active database, temporary physical backup, recovery drills, retained release copies and encrypted archives. No automatic deletion is enabled. Rotate old copies under a documented retention policy only after verifying off-host recovery.

## Recovery drill and controlled restoration

The backup includes an online PostgreSQL base backup, streamed write-ahead log, key inventory and private application material. It is checked by pg_verifybackup and encrypted with age. Copy the encrypted file, source release identifier and independently protected SHA-256 record off the VM. The local sidecar digest alone does not prove provenance. Host TLS, system configuration and gateway runtime are separate from this data backup.

1. Stage the matching release and an authorized recovery identity on an isolated test host. Set ARCHIVE, IDENTITY and DIGEST to absolute paths and the trusted digest as appropriate. Never paste private key material into the command.
2. Run the drill. It starts an isolated database with no published ports, checks identity and payload decryption, tenant policies and wallet reads, invalidates restored web sessions and removes the successful drill copy. It does not replace active data.

```bash
sudo jampa-pilot drill "$ARCHIVE" "$IDENTITY" "$DIGEST"
```

3. For an actual restore, freeze messaging, preserve current evidence and establish a maintenance window. Verify the archive and authorization first. Older state can contain previously valid API keys, pending work and older consent decisions. Keep the VM isolated. The following command explicitly replaces pilot data and retains the previous directory. The scheduler starts when the restored service starts. Use synthetic data only.

```bash
sudo jampa-pilot restore "$ARCHIVE" "$IDENTITY" "$DIGEST" REPLACE-PILOT
sudo jampa-pilot status
```

4. Reconcile the journal, queued jobs, ambiguous handoffs, opt-outs and credential revocations before any further tests. Do not resend uncertain work. If the restored service fails startup verification the controller attempts to reinstate the previous data. A host failure requires a clean guest, matching code, recovery identity, trusted backup and replacement TLS material. Record measured recovery time and recovery point during the VM drill.

## Release procedure

Use a reviewed checkout and run the installer again from the desired revision. It builds versioned images before switching, backs up the running pilot, stops it, saves a cold copy, starts the candidate and verifies readiness. Startup failure triggers reinstatement of the previous data and images. No unattended Git pull is enabled. The controller keeps the previous release and data. Do not downgrade a migrated database in place. Use matching code and compatible data for manual rollback.

## Stability qualification

Start the observer only after all initial checks pass. It samples at 60-second intervals for 259,200 seconds by default. A failed health check or excessive observation gap stops the run. Check the service result and journal for the final PASS line.

```bash
sudo systemd-run --unit=jampa-soak --property=Type=exec /bin/bash /opt/jampa-pilot/current/ops/observe.sh
sudo journalctl -fu jampa-soak
```

This measures service availability and synthetic route probes. It does not certify sustained commercial throughput. The 72-hour window requires elapsed time on a continuously running host. A VM shutdown invalidates the window.

## Reproduce local checks

Follow the [portal prerequisites](PHASE9.md) and use Python 3.12, PostgreSQL 17 tools, gunicorn 23.0.0, age, curl, Nginx and OpenSSL. From the repo root in an isolated environment run the following.

```bash
python -m unittest -v ops.spec
bash ops/qualify.sh
bash core/lab.sh stress
bash portal/upgrade_test.sh ../old10
```

The upgrade input is a pristine Phase 10 checkout. For gateway tests use the pinned and patched Jasmin environment, fresh private state for each run, Redis, RabbitMQ and Erlang. See [gateway tests](README.md) and [core tests](PHASE5.md). The [hosted runner](.github/workflows/pilot.yml) is disposable. Never run its destructive restart check on an active installation.

## Release boundaries

Single-host recovery does not provide high availability. Database and web processes share a service identity in this pilot. Production deployment requires independent privilege and secret management, external alert routing, off-host backup custody, sustained load qualification, verified commercial operator integration, payment settlement and an independent security review. No real carrier or payment credentials are required here.

### Dashboard and supervisor drill

[Browser harness](tests/phase11/panel.sh) uses a separate disposable portal and a running gateway heartbeat. Run it with GATEWAY_STATUS set to the absolute path of the gateway service's status JSON on a separate isolated sandbox sharing only that status file. The portal and the gateway test core each bind PostgreSQL on local port 15437, so give them separate network namespaces. The harness trusts the generated TLS key for the browser run, signs into the synthetic account, checks all nine indicators at three widths, stops only its own scheduler and verifies supervisor failure and database recovery.

### Verified deployment evidence

The [Ubuntu runner](https://github.com/austinsdoe/Jampa-Messaging/actions/runs/53009946687) installed both images from commit 1e7ceeb2a4a77544b29e961ecc2bf1fdb68822a4. It verified encrypted recovery, restart and key persistence, five short health samples, deployment over existing state and rollback after deliberately failing the web entrypoint. The installed code and Docker configuration are unchanged in the evidence update. The two test tags exist only on the disposable runner. This run excludes VirtualBox acceptance, a full 72-hour window and live operation. The older 18,000-message endurance mode was not repeated in this phase.
