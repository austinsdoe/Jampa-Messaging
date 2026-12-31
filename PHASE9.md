# Phase 9 • Campaign studio and two-way SMS

[Campaign studio](evidence/phase9/phase9-studio.png) · [Run report](evidence/phase9/phase9-report.png) · [Inbox](evidence/phase9/phase9-inbox.png) · [Verification](evidence/phase9/results.txt)

Use synthetic data exclusively. Campaigns run inside the existing PostgreSQL tenant, routing, service permission, wallet and invoice simulator. Jasmin remains the gateway choice. The portal does not transmit traffic to Jasmin or operators. Lab accounts, numbers, permissions, prices and inbound routes are fixtures. There is no commercial marketing authorization.

## Start or upgrade

Follow the [Linux lab prerequisites](PHASE6.md). Stop the previous portal and back up the entire private lab state including its keys. Use the same state directory across terminals. The launcher applies [migration 006](portal/006.sql) transactionally and creates a private inbound signing key. To roll back, restore the old code and matching private backup together.

```bash
source .venv/bin/activate
export PATH="/usr/lib/postgresql/17/bin:$PATH"
python -m pip install -r portal/requirements.txt
bash portal/start.sh check
bash portal/start.sh serve
```

Use two separate browser profiles at [local sign-in](http://127.0.0.1:5086/login). In a second terminal generate the local sign-ins as needed.

```bash
source .venv/bin/activate
state="${XDG_STATE_HOME:-$HOME/.local/state}/jampa/portal"
python -m portal.codes "$state" owner
python -m portal.codes "$state" approver
```

## Try a campaign

1. Start with the seeded directory. To test additional contacts, open Contacts and preview the [sample CSV](examples/contacts.csv) or a single-sheet XLSX. Map phone and name, keep phone numbers as text and choose a country for local numbers. Optional columns are county, company, tag, birthday, anniversary and zone. Use ISO dates and IANA zones. Files are limited to 5 MiB and 10,000 contacts. Remove formulas, macros and conflicting records. Review exclusions and confirm the group and evidence reference. Importing alone grants no permission.
2. As owner or operator, open Campaign studio and submit a template such as “Hello {name}, your meeting is on Friday.” Leave the reply keyword blank. Other variables include {company}, {county}, {group} and {tag}. Avoid links. Reuse the title for a new revision. A separate approver or owner reviews each version.
3. Select the approved version. Group, county and tag filters all apply together. A blank filter includes every value. Choose a schedule and a series spending limit in the wallet currency. Preview the audience, personalized text, encoding, parts, exclusions and expected charge. The first 100 records appear in the review. Submit for independent approval. Check the allowed hours before expecting delivery.
4. Monitor counters every five seconds. Refresh for full details. Pause before the next batch, resume as the original reviewer or cancel remaining work. Completed sends retain their invoices. Export the run CSV for reconciliation. Owners, administrators and finance staff can also see sales, costs and contribution from journal entries. Contribution excludes fixed overhead.
5. In SMS inbox simulate STOP from +231000000001 with a unique event ID. Confirm exclusion before the next dispatch. A later START requires owner review and fresh evidence. It can restore only an unexpired JAMPA service notice grant. Inspect HELP, assign a thread, add private notes and submit a reviewed reply. Unrecognized keywords enter quarantine.

## Scheduling rules

- Once, daily and weekly schedules use the chosen time zone, defaulting to Africa/Monrovia. Ambiguous or missing daylight-saving times are rejected. Set an end date and at most 366 runs within 366 days. Daily and weekly repeats generate fresh drafts for review.
- Birthday and anniversary policies evaluate the recipient's local month and day at each due time, after the original date. February 29 matches only in leap years. One approval covers the bounded series including future matching contacts. End the series to stop future matches.
- Each run freezes up to 10,000 matching contacts. New contacts wait for another run. The worker rechecks eligibility, pricing, routing, authorization, rendered content and budget. Changes can exclude individual recipients or pause the run for review. Rebuild a stale preview. A budget ceiling does not reserve the entire wallet.
- Default hours are 08:00 inclusive to 20:00 exclusive in recipient local time. The default limit is three studio sends per contact per local day. These controls apply to studio runs. Keyword replies have separate limits. The lab infers Monrovia for +231 and New York for the +120255501xx fixture range. Supply an explicit zone elsewhere.
- The portal checks every ten seconds and processes up to 40 eligible targets per due run per cycle under the tenant transaction lock. Each run expires after 24 hours. Missed, expired occurrences are skipped. An opt-out applies after its transaction commits and cannot recall completed sends.

## Inbound integration fixture

POST exact JSON bytes to /lab/inbound/school on loopback. The school route requires 9001 and school-local. The overseas route uses /lab/inbound/overseas with 9002 and overseas-in.

```json
{"number":"9001","account":"school-local","phone":"+231000000001","text":"HELP","event":"demo-help-001"}
```

Use X-Jampa-Timestamp in Unix seconds and X-Jampa-Signature from portal.studio.signature(org, ts, raw) with the same private lab state. The endpoint accepts up to 4096 bytes and five minutes of clock difference. Event IDs deduplicate replays. Reuse with changed content fails. See [callback tests](portal/campaign_spec.py).

An approved exact keyword can send a personalized reply to an eligible contact. STOP and START are reserved. HELP can have an approved response. Automatic replies have a USD 0.10 equivalent ceiling, one per number per hour and 100 per workspace per rolling day. A blocked reply remains available for review.

## Reproduce offline checks

Stop the portal first. Use the [Phase 8 test prerequisites](PHASE8.md) including Playwright, Chromium and the client runtimes. Use a pristine Phase 8 source checkout for the final argument.

```bash
set -e
python -m unittest discover -q
bash core/lab.sh
for mode in test browser finance moneyweb api apiweb contract clients campaign campaignweb volume
do
  bash portal/start.sh "$mode"
done
bash portal/upgrade_test.sh ../phase8
```

The volume harness calls the scheduler directly and checks 25 committed batches plus a repeat cycle. It imported 10,000 synthetic contacts, excluded 9,000 without grants and reconciled 1,000 simulated deliveries to 1,000 invoices, USD 20 charged and USD 9 contribution. This measures lab processing only. The results cover the portal simulator and underlying unit suites. The separate legacy Jasmin Docker fault and soak exercises were not rerun. Before commercial use, qualify real operator routes, approved sender IDs and short codes, consent policies, inbound authentication, actual receipts, throughput, recovery and settlement against provider records.
