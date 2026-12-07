# Bagdrop — project handover

Everything a fresh session needs to pick this up. Current as of **7 December 2026**.

---

## What it is

**Bagdrop** (https://thebagdropgolf.com) is a golf club price comparison site. It
collects prices once a day from public shopping listings, matches listings that
describe the same club in different ways, and ranks them by total price
including shipping.

Built and run by Dan, from Ontario, Canada. **Dan is not a developer** — he
builds with Claude's help and cross-checks against GitHub Copilot. Explain
things in plain terms; don't assume he'll spot a bug in code you hand him. He
works on a Windows laptop; the repo lives at
`C:\Users\mgall\Desktop\golf-deal-finder\GolfEquipmentApp` and pushes to
`github.com/damac1244/GolfEquipmentApp`.

**Current numbers:** 1,024 clubs · ~4,500 offers · ~280 sellers · USD ·
refreshed daily at 11:00 UTC.

---

## How it works

```
seed queries → Serper (Google Shopping) → SQLite → matcher → prices.json
                                                                  ↓
                                              build_pages.py → 1,024 club pages
                                                             → sitemap.xml
                                                                  ↓
                                        GitHub Actions commits → Cloudflare Pages
```

There is no server and no database service. GitHub Actions runs the whole
pipeline daily, commits the output back to the repo, and Cloudflare Pages
deploys whatever lands in `site/`.

### The pieces

| Path | What it does |
|---|---|
| `data/seed_queries.txt` | **The catalogue.** One search query per line. A club with no matching query can never appear on the site. |
| `app/adapters/shopping.py` | Serper/SerpAPI shopping search. The only working data source. |
| `app/adapters/{awin,impact,cj,avantlink}.py` | Affiliate feed adapters. Written, registered, none currently returning data. |
| `app/matching.py` | The heart of it. Parses brand, model, loft, flex, dexterity, set composition out of listing titles so the same club from five sellers becomes one row. |
| `app/ingest.py` | Runs each configured adapter, writes to SQLite, prunes offers older than 7 days. |
| `scripts/export_prices.py` | SQLite → `site/prices.json`. Groups variants into clubs. |
| `scripts/build_pages.py` | `prices.json` → one HTML page per club + `sitemap.xml` + `/clubs/` index. |
| `site/index.html` | The whole homepage app in one file — search, filters, club rows. |
| `site/club.css` | Styling for the generated club pages. |
| `.github/workflows/refresh-prices.yml` | The daily job. |

### Data shape

`site/prices.json` is `clubs` → `variants` → `offers`:

- **club** — `id`, `slug`, `name`, `brand`, `type`, `year`, `image`, `sellers`,
  `best`, `spread`, `spread_pct`, `new_from`, `used_from`, `is_low`,
  `lowest_90d`, `variants`
- **variant** — one fitting (`loft`, `flex`, `dex`, `set`, `bounce`, `length`),
  with its own price fields and `offers`
- **offer** — `retailer`, `condition`, `grade`, `price`, `shipping`, `total`,
  `currency`, `url`, `earns`, `rating`, `rating_count`, `seen`, `suspect`

A **variant** is one specific fitting; a **club** is the family. They are kept
separate on purpose: quoting one price for a 9° stiff and a 12° ladies would be
misleading. Over-merging is the worse failure — be conservative.

`slug` is written back into `prices.json` by `build_pages.py` so the homepage
can link to club pages without re-deriving the slug in JavaScript.

---

## Design

Dark, square-cornered, Archivo. Tokens live in `:root` in `index.html` and
`page.css`:

```
bg #131211 · surface #1c1b1a · text #f3f2f2
accent #7aa8b4 (slate)  ·  --new #5b8f9e  ·  --used #adc16b
radius 0 everywhere · headings Archivo 800
```

`--new` and `--used` carry meaning on every price in the site. Don't repurpose
them.

The homepage shows each club as a row with **new and used side by side**, a
delivered total on each, and a one-line verdict naming the cheaper option.
Filters live behind a **peek tab** that is shut by default and reads out which
filters are on while closed.

---

## The honest state of play

**Working:** the daily refresh has run unattended for months. Matching is
solid. 1,024 club pages with unique titles, descriptions and structured data.
Sitemap has 1,028 URLs.

**Not working:** **nothing on the site earns anything.** Every one of the ~4,500
links goes to a Google Shopping results page (`earns: false` on all of them),
because shopping search is the only live source and that is the only URL it
returns. Links are honestly labelled "— via Google Shopping" so visitors aren't
misled.

**Traffic is approximately zero.** Per-club pages and the sitemap went live on
6 December; **the sitemap has not yet been submitted in Google Search Console**,
and nothing gets indexed until it is. That is the single highest-value
outstanding task and only Dan can do it.

### Affiliate history — don't re-walk this

- **Impact** — marketplace application **declined** (reach too low). The UTT
  tracking tag is on the site and verifies the domain. Re-apply when traffic
  justifies it.
- **Awin** — approved for 2nd Swing's programme, but **the feed never
  connected**. Diagnosis: the datafeed account shows 907 feeds and **0 joined**,
  and no golf advertisers appear in the directory search at all, though Awin
  plainly has them (American Golf is advertiser 813; 2nd Swing is 95935). Most
  likely the **publisher account itself was never fully validated** — Awin won't
  process an application until the £5 deposit is paid, and merchant approval is
  a separate thing from account approval. **Unresolved. Check account status
  before writing any more Awin code.**
- **ShareASale** — 2nd Swing is also listed there as merchant 119470. Untried.
- The `awin.py` adapter is finished and tested; it matches on advertiser ID,
  feed ID or name, and prints the full advertiser list on failure.

---

## Open items

1. **Submit the sitemap in Google Search Console.** Nothing else matters until
   this is done.
2. **Resolve the Awin account question** (or drop Awin and try ShareASale).
3. **Brand normalisation bug** — "Vokey" arrives as a separate brand from
   "Titleist", so the same wedge line is split across two brand values. The
   homepage brand filter groups them as a workaround; the underlying matcher
   still splits them. Scotty Cameron and Odyssey are deliberately *not* merged.
4. **Club name casing** — `club_name()` uses `.title()`, so "Srixon ZXi LS"
   renders as "Srixon Zxi Ls". Visible in page titles and search results now.
5. **Year is 96% missing** — only ~40 of 1,024 clubs have a year. A year filter
   was requested and deliberately *not* built: it would hide the catalogue.
   Fix extraction first if this matters. **Do not infer years from model names.**
6. **A handful of non-clubs** in the catalogue — shafts, one baseball bat.
7. **Used stock is ~0.3%** of listings. Only a merchant feed fixes this.
8. `hello@thebagdropgolf.com` **has no MX records** — every contact link on the
   site bounces. Cloudflare Email Routing fixes it in five minutes, free.
9. Repo clutter: a nested `golf-deal-finder/` folder and stray root copies of
   `matching.py`, `export_prices.py`, `check_shopping.py`, `refresh-prices_1.yml`.

---

## Gotchas — learned the hard way

**The workflow pins Python 3.11.** Nested same-quote f-strings and backslashes
inside f-string expressions are a `SyntaxError` there (they only became legal in
3.12). Cloud sandboxes usually run 3.13, so this passes every local check and
then dies in CI. **Test with `python3.11` explicitly.**

**Claude cannot write `.github/workflows/*` through the device bridge** — they
are protected. Hand Dan the file and have him copy it. He has hit YAML
indentation trouble twice doing this; the file uses **CRLF** line endings, so
preserve them.

**Cloudflare Pages serves extensionless URLs** — `/about` from `about.html`,
`/clubs/<slug>` from `clubs/<slug>.html`. Verified working.

**Verify every file write.** Files have gone missing between a write and Dan's
commit more than once. Commit, then re-stage and compare the md5.

**`prices.json` is committed daily by the workflow**, so Dan's local clone goes
stale fast. **Always have him pull before editing.**

**Seed queries are the catalogue, and they rot.** The file originally named
specific models ("Titleist Vokey SM10 wedge"), so when Vokey released the SM11
it could never appear — and nobody noticed for three months while the catalogue
shrank from 918 clubs to 679. It is now built on **brand lines** ("Titleist
Vokey wedges") plus brand sweeps ("Titleist drivers") that catch lines whose
names don't exist yet. That one change took the catalogue from 679 to 1,024.
**Every query must name a club type**, or you pull in headcovers, grips and
shafts.

**Each seed line is a billed API call** — Serper charges 2 credits per request.
91 lines ≈ 5,500 credits a month. Running out of credits kills the entire
refresh, and has.

**One failing adapter does not stop the run** — `ingest.py` catches per-adapter
errors and continues; it only exits non-zero when *every* source fails. So a
stale site usually means Serper, not the affiliate adapter that is shouting in
the log.

**Don't put anything on a page the data doesn't carry.** No invented ratings, no
returns policies, no warranty terms, no structured-data fields filled with
plausible guesses — the feed carries none of those. Every number on a club page
also appears in `prices.json`. This is a price comparison site; embellishment
makes it worthless, and mismatched structured data gets it penalised.

---

## Testing

There are tests under `tests/` (matching, shopping, export, ingest, awin —
roughly 270 cases). Run them before touching `matching.py`.

For anything that renders, test it in a real browser with Playwright rather
than reading the HTML — several bugs here were only visible when rendered (a
dropdown clipped by `overflow:hidden`, a progress bar that never displayed).
Chromium lives at `/opt/pw-browsers/chromium-*/chrome-linux*/chrome`; launch
with `--no-sandbox`.
