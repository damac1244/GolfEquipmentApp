# Price-drop email alerts

Visitors type their email into **Watch this price** on any club page. We email
them a confirmation link, and once they click it, they get an email whenever
that club's best price drops below the price they were last told. Prices in the
email are in the visitor's own currency, with the US price next to it.

The box stays hidden on the site until the steps below are done, so nothing
breaks in the meantime.

## What it costs

Nothing, on these free plans:

| Service | What it does | Free allowance |
|---|---|---|
| Cloudflare Workers (you already have Cloudflare) | Runs the sign-up form and the price check | 100,000 requests a day |
| Cloudflare Workers KV | Stores the alerts | 1 GB, 1,000 saves a day |
| [Resend](https://resend.com) | Sends the emails | 3,000 a month, 100 a day |

The free plans can't run up a bill: if alerts ever outgrow 100 emails a day,
the extras just wait for the next check, and Resend will tell you.

## Setup (about 20 minutes, once)

1. **Resend account.** Sign up at resend.com (free). Go to **Domains → Add
   domain**, enter `thebagdropgolf.com`, and pick the **Sign in to Cloudflare**
   option so it adds its DNS records for you. Wait until the domain shows
   **Verified**. Then **API Keys → Create API key** (permission: Sending
   access) and copy the key. It starts with `re_`.

2. **Postal address.** Canada's anti-spam law (CASL) asks for a mailing
   address in emails like these. A PO box is fine. Put it in
   `alerts/wrangler.toml` on the `MAILING_ADDRESS = ""` line.

3. **Create the Worker from GitHub.** In the Cloudflare dashboard:
   **Workers & Pages → Create → Import a repository** → pick
   `GolfEquipmentApp`. Under **Advanced settings**, set **Root directory** to
   `alerts`. Keep the deploy command `npx wrangler deploy`. Click **Deploy**.
   The first deploy also creates the storage for alerts and attaches the
   Worker to `thebagdropgolf.com/api/alerts`.

4. **Add the Resend key.** Open the new `bagdrop-alerts` Worker →
   **Settings → Variables and Secrets → Add** → type **Secret**, name
   `RESEND_API_KEY`, value the key from step 1 → **Deploy**.

5. **Check it.** Open <https://thebagdropgolf.com/api/alerts/health>. It should
   say `{"ok":true}`. The **Watch this price** box then appears on club pages
   (visitors who looked in the last 6 hours may need a few hours to see it).
   Sign up for one club with your own email to try it end to end.

From then on, every push to GitHub redeploys the Worker automatically.

## How it works

- `scripts/build_pages.py` writes `site/clubs/alerts-feed.json` during the
  daily refresh: every club's page address, name and best delivered price,
  plus the day's exchange rates. It's small (about 120 KB) because the free
  Worker plan allows only ~10 ms of work per run, not enough to read the full
  `prices.json`.
- Every 3 hours the Worker downloads that file. If it hasn't changed since the
  last check, it stops. If it has, it emails everyone whose club is now at
  least 2% (and at least $1) below the price they were last told. That new
  price becomes the one to beat, so the same drop is never sent twice. A
  person watching several clubs gets one email listing all of them.
- A "drop" to under 40% of the old price is ignored. On this data that's
  nearly always a mismatched listing (one iron, a head only), not a real deal.
- Alerts are keyed by club page address, so they survive the price database
  being rebuilt.
- Every email has a one-click unsubscribe. Alerts end on their own a year
  after the last email.
- Abuse limits: the confirmation step, a hidden spam-bot field, 5 sign-ups a
  minute per visitor, and at most 5 confirmation emails to one address a day.

## Changing things

All in `alerts/wrangler.toml`:

- `crons` — how often to check (default every 3 hours).
- `MAX_EMAILS_PER_RUN` — cap per check (default 80, under Resend's 100 a day).
- `FROM_EMAIL` — the sender. Must be on the domain verified in Resend.

To see what the Worker did: Cloudflare dashboard → the Worker → **Logs**.
Each check logs a line like `price check {"alerts":12,"emailed":2,"waiting":0}`.

## Tests

```
cd alerts
node --test test/*.test.mjs
```
