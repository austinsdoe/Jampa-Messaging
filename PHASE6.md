# Phase 6 • Jampa Messaging web portals

One loopback application serves two role-specific portals. It uses PostgreSQL, the Phase 5 tenant engine and its simulated routes. Everything runs locally after dependency installation. Use only fictional data.

[Customer dashboard](evidence/phase6/portal-dash.png) · [Mobile](evidence/phase6/portal-mobile.png) · [Administration](evidence/phase6/portal-admin.png) · [Sign-in](evidence/phase6/portal-login.png) · [Test results](evidence/phase6/results.txt)

## Start a private demonstration

Use Linux with a non-root user, Bash, flock, Python 3.12 with venv, PostgreSQL 17 client and server binaries, and available loopback ports 15437 and 5086. From the repository root run the following commands. Adjust the PostgreSQL binary path for your installation.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r portal/requirements.txt
export PATH="/usr/lib/postgresql/17/bin:$PATH"
bash portal/start.sh serve
```

Open [the local login page](http://127.0.0.1:5086/login) on the same computer. In a second terminal at the repository root, obtain the generated credentials for one demo user at a time.

```bash
source .venv/bin/activate
state="${XDG_STATE_HOME:-$HOME/.local/state}/jampa/portal"
python -m portal.codes "$state" owner
```

Enter the username, temporary password and current authenticator code. Use a separate browser profile or private window for the second user. Substitute the appropriate username for owner. Codes rotate every 30 seconds and cannot be reused. The helper prints the initial credentials, which become stale after recovery. Anyone with access to the state directory can obtain the demo secrets, including the recovery codes. Keep the entire directory private and outside source control.

| Login | What to try |
|---|---|
| owner | Manage contacts, campaigns, spending estimates, invitations, roles and audit history |
| operator | Prepare campaigns, preview costs and inspect delivery |
| approver | Independently approve or reject the operator's work |
| finance, analyst | Compare usage and report access by role |
| developer | Review integration availability |
| atlantic | View a second organization with no initial message activity |
| admin, reviewer | Switch workspaces, inspect routes and cases, stop sending and review another administrator's changes |
| support | Investigate masked message records and update cases |

## Acceptance walkthrough

1. Sign in as owner. The school starts with 100 synthetic messages, including 90 delivered out of 95 accepted. Inspect the delivery breakdown and open a message to see its event history.
2. In Contacts import a UTF-8 CSV with phone and name columns. Map the fields and review before confirming. Importing a contact gives no sending rights. For a new school test contact use +12025550150 with sample evidence. Request test permission and approve it as admin under Review queue. The test permission expires in 24 hours. An opt-out prevents reapproval.
3. In Campaigns choose an eligible contact or group and enter a service message such as "Hello {name}, your class begins at noon." Preview exclusions, segment counts and cost. Request approval. Sign in as approver and review the draft. Return as owner and simulate sending. For a scheduled campaign leave the server running. It checks due work every ten seconds in UTC. Stale approvals or changed eligibility can pause dispatch.
4. Download masked CSV and PDF reports. Open a support request and respond in the same workspace as admin. Confirm the customer can see the resolution.
5. Stop sending for the school under Organizations. Verify the suspension notice as owner. Use reviewer to authorize resumption in Review queue. A platform stop creates separate organization reviews. Review the audit log after each action.

Stop with Ctrl+C. Relaunching reuses the database. The lab intentionally expires permissions and routes. For a fresh fixture set XDG_STATE_HOME to a new private absolute directory in both terminals before starting. Preserve the previous directory for inspection.

## Repeat offline verification

Stop the server first. Run the following sequentially with the same PATH and virtual environment. Install Playwright and a compatible Chromium executable before disconnecting. Browser automation uses a sandbox-disabled test browser, so use an isolated test environment with local fixtures only. It writes four synthetic screenshots under /tmp/portal-*.png.

```bash
python -m pip install playwright==1.51.0
export CHROMIUM=/usr/bin/chromium
bash portal/start.sh test
bash portal/start.sh browser
bash portal/start.sh check
bash portal/start.sh check
bash core/lab.sh
python -m unittest discover -q
sha256sum --quiet -c SHA256SUMS
```

Test and browser runs create separate disposable clusters. Check mode starts and stops persistent state. Compare the member count and oldest message ID between checks. Test timings are local observations. Width checks cover Chromium at 360, 700 and 1400 CSS pixels. They do not establish accessibility certification or device compatibility.

## Release boundary

The two organizations, sender JAMPA, service purpose, simulated pricing and routes are fixtures. The portal exercises the core in process. It does not transmit SMS, invoke live Jasmin, send email or move money. Real tenant onboarding and verification, commercial sender and rate provisioning, wallet settlement, API key issuance and production campaign policies remain outside this lab. There is no external deployment. Before production, replace local credential handoff and the Flask development server, isolate secrets and service privileges, add TLS, durable distributed scheduling and operational monitoring, and qualify backup restoration, accessibility, capacity and carrier interoperability.
