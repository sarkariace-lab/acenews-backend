# Premium check (no Blaze plan)

1. The app buys the Play subscription `acenews_premium` and writes
   `premium_requests/{uid}` = `{purchase_token, requested_at}` (Firestore rules allow only that).
   With that the rules open the exam questions at once, for 15 minutes (justPaid in
   `firestore.rules`). The next steps confirm the purchase or take it back.
2. It POSTs to the Cloudflare Worker in `worker/`, which starts `.github/workflows/premium.yml`.
   The Worker's timer also starts it every 5 minutes (and the account cleanup once an hour, the
   nightly news edition and exam relevance at midnight IST, and the midday news edition at
   13:30 IST), because GitHub skipped almost every scheduled run here. So the Worker is required; the
   GitHub schedule is only a fallback.
3. `job.py` checks the token with the Google Play Developer API, binds it to the account
   (`_purchases`, admin-only), sets the `premium_until` custom claim, writes
   `premium_status/{uid}` and acknowledges the purchase. The rules read the date in either place.
4. Every run also re-checks purchases that end within two days, so renewals need no app. At the
   end of the paid time an open app asks Google Play itself and hands the purchase over again.

Test purchases of licence testers last only five minutes per "month" and renew at most six times.

Without Premium, a signed-in reader opens two stories a day: `free_checks/{uid}` = `{at, articles}`.

## One-time setup

- Google Cloud project `acenews-a8c01`: enable **Google Play Android Developer API**.
- Play Console > Users and permissions: invite the service account in the
  `FIREBASE_SERVICE_ACCOUNT_JSON` secret (its `client_email`) with
  "View financial data" and "Manage orders and subscriptions".
- Cloudflare (free): in `worker/`, run `npx wrangler login`, then
  `npx wrangler secret put GITHUB_TOKEN` (fine-grained token, this repository only,
  "Actions: Read and write"), then `npx wrangler deploy`. Put the printed workers.dev URL in the
  app's `local.properties` as `PREMIUM_KICK_URL=...`.
