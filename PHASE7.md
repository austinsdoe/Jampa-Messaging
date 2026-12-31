# Phase 7 • Billing, wallets and financial management

[Customer view](evidence/phase7/finance-customer.png) · [Administrator view](evidence/phase7/finance-admin.png) · [Verification record](evidence/phase7/results.txt)

This release is an offline accounting laboratory. All organizations, rates, thresholds, provider responses, tax examples, balances and settlements are fictional. Do not collect PINs, bank credentials or real customer information. No external payment, supplier, SMS or exchange-rate service is contacted.

## Run or upgrade

Follow the [Phase 6 Linux setup](PHASE6.md) for Python 3.12, PostgreSQL 17 and the virtual environment. Use the Phase 7 instructions here for billing. Stop the old lab first. For an existing fixture, take a private offline copy of the stopped state directory, including the private keys, before upgrade. From the repository root run these commands.

```bash
source .venv/bin/activate
export PATH="/usr/lib/postgresql/17/bin:$PATH"
bash portal/start.sh check
bash portal/start.sh serve
```

A fresh database receives the original fixtures and the financial schema. A Phase 6 state directory is upgraded automatically in a PostgreSQL transaction. The migration grants each of the two workspaces USD 10 in synthetic opening funds once. It leaves historic messages outside the new books. Recreate old drafts under current pricing before submitting them. The Phase 5 standalone lab stays separate. Use a private copy of pre-upgrade state with the old release if a rollback is necessary. Preserve new journals separately.

Visit [local sign-in](http://127.0.0.1:5086/login) on the lab machine. Run the following from a second terminal. Substitute finance, admin or reviewer for owner. Use separate browser profiles for independent users.

```bash
source .venv/bin/activate
python -m portal.codes "${XDG_STATE_HOME:-$HOME/.local/state}/jampa/portal" owner
```

The helper displays private demo credentials. Never share its output. Enter the authenticator code before its 30-second time window ends. Stop the server with Ctrl+C.

## Exercise the financial workflows

1. As owner, open **Billing & wallets**. Request USD 25 using a fictional payer with MTN MoMo, Orange Money or Bank. The wallet remains at USD 10 while pending. As admin in the same workspace, simulate success. Return to the owner window and refresh. Verify USD 35 and download the receipt PDF. Simulated failures and pending requests older than 30 minutes cannot credit a wallet.
2. Convert USD 2 into LRD at the initial synthetic rate of 190. Expect USD 33 and LRD 380. Only funded balances can be exchanged. View the journal CSV and PDF statement.
3. As admin request a Setup fee of USD 5. Include a reason. As reviewer inspect the values and approve. The owner now has USD 28 and a downloadable invoice. Credit and debit notes use the original reference printed under the invoice. A payment refund uses the payment reference, returns the full amount to the original simulated channel and requires independent approval.
4. Change the account to postpaid by proposing terms with a positive limit and agreement reference. Use zero for prepaid. Choose USD or LRD, supplier and buyer events, markup, tax, variable cost, commission, partner, quota, daily cap, FX source and rate. Fractions are decimal values. A second administrator approves or rejects the full change. The new terms expire after 30 days. Existing Phase 5 permissions and route fixtures have their own shorter validity.
5. Preview a campaign as owner. An approver approves it, then the owner simulates dispatch. Compare the invoice with the quoted maximum. Changing the approved contract between preview and dispatch requires a new review. The general overview shows base route estimates in USD. The billing page shows actual simulated postings.
6. As admin download the expected supplier CSV. Use an unchanged copy to test matching or alter a price to exercise a variance. Upload rows with reference, route, timestamp including timezone, segments, price, currency and tax. Review duplicate, missing, mismatched, unmatched and late records. Enter the variance identifier with the clear operation and supply evidence for independent review. Clearing documents a resolution. Correct financial discrepancies separately through approved notes.
7. Review accrued reseller commissions in the financial breakdown. Settle up to the payable balance with a second approval. Close a completed UTC month using YYYY-MM after resolving holds and exceptions. An approved reopening is logged. The journal is append-only. Corrections post in the current period.
8. As finance, dispute a payment. Confirm the disputed amount is excluded from available funds. Admin can request resolution to release the hold or a refund to reverse the original receipt. Check the balance and audit events as reviewer.

## Accounting decisions

- Each journal row contains an equal debit and credit in one currency. The tenant and posting reference are unique. PostgreSQL supplies posting time, enforces tenant row isolation and denies runtime updates and deletes. Monetary values use Decimal and fixed-scale database fields. USD and LRD totals are never added together.
- Each new job reserves its maximum immediately before dispatch or when queued by the core. The transaction lock serializes workspace activity. A second lock enforces a shared reseller cap across workspaces. The lowest configured partner cap applies. Daily quotas conservatively count reservations including subsequent cancellations. The original core exposure ceiling also remains in force.
- The synthetic default charges per accepted SMS segment. Buyer and supplier can independently use submission, acceptance or confirmed delivery. Submission means the first recorded handoff attempt. An uncertain acceptance stays reserved for acceptance-based charging. Delivery charging waits for all segment outcomes and releases unused funds. Unsettled reservations older than one day enter review. Duplicate notifications and replayed submissions retain their original references.
- Route pricing comes from the versioned Phase 5 rates. The default minimum contribution is 20% after supplier cost, variable fees and reseller commission. The demo commission is 5%, with zero markup, tax and extra cost. Terms are workspace-specific. Approved service charges exclude external transport. No statutory tax rates are assumed.
- Rates use eight fractional digits. Net and tax round half up at the individual message or service line. Currency conversion rounds down to a destination cent to prevent rounding gains. The quote or conversion event records residuals. Split credits use cumulative tax rounding.
- Invoices are issued per charge. Funding offsets oldest outstanding debt first within a currency. The displayed open amount is derived from net account debt, excluding holds. The lab uses 14-day terms, flags overdue invoices and blocks new billable submissions while debt is overdue. Status updates stay accessible during suspension. The portal records overdue events locally. No external collections notices are sent.
- The scheduler runs while the portal is open on the server. It expires pending payments and runs reconciliation once per UTC day. Manual reconciliation is also available. Closing requires independent approval and conservatively checks workspace-wide exceptions. Administrative exports include internal costs. Customers receive only their own financial records.

## Reproduce checks

Stop the persistent portal first. Use the browser setup in PHASE6.md. Run sequentially in a disposable environment with no real accounts. Browser tests use a sandbox-disabled Chromium process against loopback pages only.

```bash
set -e
bash portal/start.sh finance
bash portal/start.sh moneyweb
bash portal/start.sh test
bash portal/start.sh browser
bash core/lab.sh
python -m unittest discover -q
sha256sum --quiet -c SHA256SUMS
```

The finance suite deliberately alters disposable fixtures to test expired rates, late records, overdue debt and accounting drift. The launcher's test modes create fresh temporary clusters. Never run test setup against a persistent database.

## Production boundaries

Simulated merchant confirmations are generated and checked locally using a lab key. This does not verify an actual operator signature or bank transfer. Production requires separate provider integrations and credentials, operator contracts, verified identities and agreements, jurisdiction-specific accounting and tax review, hardened infrastructure, authenticated webhooks and independently reconciled settlement. The two seeded organizations share a demonstration reseller. Commission payouts are journal simulations. Customer-owned transport is excluded by using service-only invoices. The lab does not provision real downstream resellers, grant actual credit or issue legally validated invoices. Production-scale performance and independent security assurance remain untested.
