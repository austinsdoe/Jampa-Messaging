# Phase 10 • Security, fraud prevention and abuse management

[Security center](evidence/phase10/security-center.png) · [Offline results](evidence/phase10/results.txt) · [Database migration](portal/007.sql) · [Rules](portal/risk.py)

This release protects the local multi-tenant messaging simulator. It uses synthetic data and makes no live carrier calls. The sign-in and security center run on the existing loopback portal. Use a disposable lab, never real subscribers or real credentials.

## Upgrade from Phase 9

1. Stop the portal. Back up the entire private lab directory and matching code. Keep the database and keys together. The default state path is under ~/.local/state/jampa/portal.
2. Follow the [Phase 6 prerequisites](PHASE6.md) and [Phase 9 setup](PHASE9.md). No additional Python packages are required for the security features. From the repository root run the following commands.

```bash
source .venv/bin/activate
export PATH="/usr/lib/postgresql/17/bin:$PATH"
bash portal/start.sh check
bash portal/start.sh serve
```

3. Migration 007 creates the tenant policies and incident records. **It signs out existing portal sessions once.** It retains accounts, authenticator seeds, balances, jobs and prior permissions. The migration and test scripts run against local PostgreSQL. Roll back with the matching private backup and old code together.
4. In a second terminal use the commands below to access the seeded test accounts. Use separate browser profiles for owner and admin at [local sign-in](http://127.0.0.1:5086/login).

```bash
source .venv/bin/activate
state="${XDG_STATE_HOME:-$HOME/.local/state}/jampa/portal"
python -m portal.codes "$state" owner
python -m portal.codes "$state" admin
```

## Investigate an incident

1. Open **Security center** as owner or platform administrator. Confirm the workspace before acting. Refresh the dashboard to see the current risk score, alerts, sign-in activity and route exposure.
2. Inspect the rule, time and event count. Use Report abuse for a manual incident. Reference an internal ticket without personal data, credentials or message contents. Select Start investigation. The user performing a transition takes responsibility for it.
3. If abuse is suspected, freeze outbound SMS. This increments the policy version immediately. A freeze blocks new submissions and is rechecked at handoff after the current tenant transaction completes. Previously completed sends cannot be recalled. Inbound STOP remains available. Check the message log and reservations before retrying.
4. End affected workspace sessions, revoke exposed keys and check subscriptions. Revocation disables the corresponding webhook subscriptions and holds unsent API jobs at handoff. Existing family rotation preserves the API identity. Review outstanding campaign approvals after changing a member's access version.
5. Mark the incident contained after applying the appropriate controls. Recurrence of the same signal during containment returns it to investigation. An administrator resolves the incident. Closure does not lift a freeze.
6. Under Traffic policy, submit a new policy with enabled sending and the intended limits. A different platform administrator must approve it within 24 hours. An intervening policy revision, revoked author access or an expired request requires a fresh proposal. Reject questionable changes. Inspect paused campaigns and held work separately. Restoration does not replay held messages automatically.

## Default lab policy

| Control | Decision |
|---|---|
| Destination | Allow the LR and US fixture routes subject to existing permissions. An explicit blocked dialing prefix takes precedence. |
| Rolling exposure | Warn when crossing USD 80. Deny above USD 100. Count unreleased base route charges from the previous 24 hours plus older reservations once. Wallet credit, taxes and final invoices remain separate. |
| Rate | At most 25 messages per recipient and 1,500 per prefix in 60 seconds. Count recent submissions even if later cancelled. Prefix buckets use the first six digits after the plus sign. |
| OTP pumping | At most eight verification messages per prefix in ten minutes. Hold new verifications if fewer than 10% of at least ten challenges aged 5–30 minutes were consumed. Existing device, network, recipient and OTP spending controls remain active. |
| Sign-in | Existing password and authenticator checks continue. Five failed attempts lock the account for five minutes, revoke sessions and advance the account version. Twenty denied events from one source within five minutes throttle sign-in and recovery. |
| Session | A keyed digest binds the session to the direct peer address and user agent. A change invalidates it. Successful logins from a different source create a review signal. Recovery requires a fresh authenticator time step. |
| Risk score | Sum unresolved rule weights plus one per repeat up to ten extra per rule. Cap at 100. Scores from 30 are elevated and from 70 are high. Contained cases count until resolved. |

The score prioritizes review. Individual controls make the blocking decisions. The lab thresholds are engineering defaults and have not been calibrated with operator data. Approved policy changes can adjust geography, blocked prefixes, exposure and velocity. Account and conversion thresholds are fixed in this version.

The tenant lock serializes submissions and exposure checks. The core checks security after idempotency lookup and again before handoff. A rejected batch rolls back its messages and reservations. The enclosing transaction stores the denial separately from that failed operation. Runtime roles can insert and read safety history without update or delete permission. Database administrators retain privileged access. Automated signals omit raw message bodies, telephone numbers and credentials. Staff-entered notes are visible to authorized workspace reviewers.

## Repeat offline verification

Use the earlier [client and browser prerequisites](PHASE8.md) with Chromium, Playwright, Node, PHP and Mono. Stop the portal first. Use the pristine Phase 9 commit c0565db893f6af5cd8a943f5fb9cf8ac39dfa62a for the upgrade input.

```bash
set -e
python -m unittest discover -v
bash core/lab.sh
bash core/lab.sh stress
for mode in security securityweb test browser finance moneyweb api apiweb contract clients campaign campaignweb volume
do
  bash portal/start.sh "$mode"
done
bash portal/upgrade_test.sh ../old9
```

The maximum API batch now uses 100 distinct permitted fixture numbers. A separate same-recipient burst test confirms rejection and rollback. The concurrency test permits two USD 0.02 jobs under a USD 0.04 cap and groups six denials. The standalone core stress harness verifies crash recovery and backup restoration independently of the portal rules.

## Before production

Keep public deployment on hold. Validate source handling behind any proxy, configure TLS and secure cookies, review the effect of shared networks on throttling, establish incident notification and retention procedures, and calibrate rules against approved traffic. The dashboard uses manual refresh. There is no external paging service or carrier-side freeze. The separate Jasmin gateway integration, fault and soak harnesses require additional infrastructure and were not rerun in this environment. Operator certification, real settlement and independent security assessment remain open.
