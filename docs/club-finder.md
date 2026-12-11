# Club finder chat

A "Find my club" button on the homepage opens a chat. It asks the golfer about
their game (which club, handicap, swing speed, usual miss, budget, new or used),
then shows the cheapest matching clubs from today's price list as cards that
link to each club's compare page.

![Club finder on a laptop](club-finder/desktop-picks.png)

## How it fits together

| File | What it does |
| --- | --- |
| `site/finder.js`, `site/finder.css` | The button and chat panel. Runs the club search against `/prices.json` in the visitor's browser and draws the result cards. |
| `functions/api/club-finder.js` | A small Cloudflare Pages Function at `/api/club-finder`. Holds the Claude API key, adds the instructions, and passes the chat to Claude (model `claude-haiku-5-5`). |
| `site/index.html` | Two lines that load the two files above. |

Claude never quotes a price itself. It asks the page to search, picks from
what comes back, and the page shows the real prices and links.

Until the API key is set, the button doesn't appear and the site is unchanged.

## Switching it on (about 10 minutes)

1. **Anthropic account.** Go to platform.claude.com, sign up, and add credit
   under Billing ($5 is the minimum and lasts a long time; see costs below).
2. **Set a spend limit first.** Settings → Limits → set a monthly limit, for
   example $10. When it's reached the chat says it's busy; nothing else breaks
   and nothing more is charged.
3. **Create an API key.** Settings → API keys → Create key. Copy it.
4. **Give it to Cloudflare.** Cloudflare dashboard → Workers & Pages → the
   site's project → Settings → Variables and secrets → Add. Type: **Secret**,
   name `ANTHROPIC_API_KEY`, value: the key. Save for Production.
5. **Redeploy.** Deployments → latest → Retry deployment (or wait for the next
   daily price refresh, which redeploys anyway).
6. Open thebagdropgolf.com. The yellow-ringed "Find my club" button should be
   bottom right.

If the button doesn't show after step 5, check Settings → Build → **Root
directory** is empty (the repo's top level). The `functions` folder has to sit
there for Cloudflare to find it.

Optional settings (same place as the key, type Text):
- `FINDER_MODEL`: a different Claude model, e.g. `claude-sonnet-5-5`.
- `FINDER_PER_IP`: requests one visitor may make per 10 minutes (default 40).

## What it costs

Cloudflare: free (Pages Functions include 100,000 requests a day).

Claude Haiku 5.5 is $0.10 per million input tokens (word pieces) and $0.50
per million output. A typical chat is about six calls and roughly 20,000 input
and 2,000 output tokens, so **about half a cent per chat**:

| Chats a month | Approx. cost |
| --- | --- |
| 100 | $0.40 |
| 1,000 | $4 |
| 10,000 | $40 |

The spend limit from step 2 is the hard ceiling.

## Abuse protection

- Only requests from the site's own pages are accepted.
- Each visitor is limited to `FINDER_PER_IP` requests per 10 minutes.
- Messages are capped in length and number, replies are capped at 1,500
  tokens, and only the two club-finder tools are allowed, so it can't be used
  as a free general chatbot.
- For a stronger per-visitor limit, Cloudflare's free plan includes one rate
  limiting rule (Security → WAF → Rate limiting rules): for example, path
  starts with `/api/club-finder`, 20 requests per 1 minute, block.
