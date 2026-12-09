"""
Generate one static HTML page per club, plus the sitemap that lists them.

WHY THIS EXISTS
---------------
Until now the whole site was one URL. 679 clubs lived behind a JavaScript
search box on the homepage, which meant Google had exactly four pages to index
— home, about, privacy, terms — and nothing to rank for "titleist tsr3 driver
price". No pages, no search traffic; no search traffic, no visitors; no
visitors, no commission, however good the affiliate plumbing gets.

This script turns each club into a real page at /clubs/<slug>, served as HTML
with its prices already in the markup. A crawler sees the club name, the
sellers and the prices without running any JavaScript.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------
It writes no claim the data does not carry. There is no invented review text,
no "best price guaranteed", no star ratings we did not receive, and no
structured-data field filled with a plausible guess. Search engines penalise
structured data that disagrees with the visible page, and more to the point, a
price comparison site that embellishes is worthless. Every number on the page
also appears in prices.json, and every page says when it was last checked.

    python scripts/build_pages.py                  # reads site/prices.json
    python scripts/build_pages.py --limit 20       # a sample, for eyeballing
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

SITE = "https://thebagdropgolf.com"

TYPE_LABELS = {
    "driver": "Driver", "fairway_wood": "Fairway Wood", "hybrid": "Hybrid",
    "iron_set": "Irons", "single_iron": "Iron", "wedge": "Wedge",
    "putter": "Putter", "golf_balls": "Golf Balls",
}
TYPE_PLURAL = {
    "driver": "drivers", "fairway_wood": "fairway woods", "hybrid": "hybrids",
    "iron_set": "iron sets", "single_iron": "irons", "wedge": "wedges",
    "putter": "putters", "golf_balls": "golf balls",
}

CURRENCY_SYMBOL = {"USD": "$", "CAD": "CA$", "GBP": "£", "EUR": "€", "AUD": "A$"}


# --- small helpers --------------------------------------------------------

def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def money(amount, currency: str = "USD") -> str:
    if amount is None:
        return "—"
    symbol = CURRENCY_SYMBOL.get(currency, currency + " ")
    return f"{symbol}{amount:,.2f}"


def slugify(text: str) -> str:
    """
    URL-safe, ASCII, lowercase. Accents are folded rather than dropped so
    "Pérez" and "Perez" do not become different clubs.
    """
    text = unicodedata.normalize("NFKD", str(text))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return re.sub(r"-{2,}", "-", text) or "club"


def club_slug(club: dict, taken: dict) -> str:
    """
    A stable, readable URL for a club.

    The club's numeric id is NOT used: it comes from a database row and moves
    whenever the catalogue is rebuilt, which would change every URL on the site
    every night and throw away whatever ranking they had earned. The name is
    derived from brand + model + type + year, which is the club's actual
    identity, so it only changes when the club does.

    Collisions are resolved by appending the club type, and failing that a
    counter — deterministic, because an unstable tie-break is the same problem
    as an unstable id.
    """
    base = slugify(club.get("name") or "club")
    slug = base
    if slug in taken and taken[slug] != club["id"]:
        slug = f"{base}-{slugify(TYPE_LABELS.get(club.get('type'), 'club'))}"
    counter = 2
    while slug in taken and taken[slug] != club["id"]:
        slug = f"{base}-{counter}"
        counter += 1
    taken[slug] = club["id"]
    return slug


def days_old(seen: str | None):
    if not seen:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            then = datetime.strptime(seen, fmt)
            if then.tzinfo is None:
                then = then.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - then).days
        except ValueError:
            continue
    return None


def seen_label(seen: str | None) -> str:
    d = days_old(seen)
    if d is None:
        return "last checked unknown"
    if d <= 0:
        return "checked today"
    if d == 1:
        return "checked yesterday"
    return f"checked {d} days ago"


# --- reading the data -----------------------------------------------------

def live_offers(club: dict) -> list[dict]:
    """Every offer we are willing to stand behind, cheapest first."""
    out = []
    for index, variant in enumerate(club.get("variants", [])):
        for offer in variant.get("offers", []):
            if not offer.get("suspect"):
                out.append(dict(offer, _label=variant.get("label") or "", _v=index))
    out.sort(key=lambda o: o.get("total") or float("inf"))
    return out


def best_of(offers: list[dict], used: bool):
    for offer in offers:
        is_new = offer.get("condition") == "new"
        if is_new != used:
            return offer
    return None


# --- the page -------------------------------------------------------------

def page_title(name: str, sellers: int) -> str:
    """
    Search engines cut a title around 60-65 characters, so the useful part has
    to survive on its own. Club names here run from "Ping G440 Driver" to
    "Titleist T100 Shafts True Temper AMT Tour White Irons", which is why this
    steps down through shorter forms rather than using one template and letting
    a third of the catalogue get truncated mid-word.

    "compare 1 sellers" is not a thing, so a lone seller gets its own wording.
    """
    if sellers > 1:
        forms = [
            f"{name} price — compare {sellers} sellers | The Bag Drop",
            f"{name} — {sellers} seller prices | The Bag Drop",
            f"{name} price | The Bag Drop",
            f"{name} price",
        ]
    else:
        forms = [
            f"{name} price — 1 seller | The Bag Drop",
            f"{name} price | The Bag Drop",
            f"{name} price",
        ]
    for form in forms:
        if len(form) <= 65:
            return form
    return forms[-1]


def meta_description(club: dict, offers: list[dict]) -> str:
    """
    Written from the figures, never padded. If there is one seller it says one
    seller; it does not say "compare prices from top retailers".
    """
    name = club.get("name") or "This club"
    sellers = club.get("sellers") or len({o.get("retailer") for o in offers})
    currency = club.get("currency") or "USD"
    if not offers:
        return f"{name} — no live prices right now on The Bag Drop."
    low = money(offers[0].get("total"), currency)
    seller_words = "1 seller" if sellers == 1 else f"{sellers} sellers"
    bit = f"{name}: cheapest {low} of {seller_words}, delivered."
    used = best_of(offers, used=True)
    if used:
        bit += f" Used from {money(used.get('total'), currency)}."
    return bit + " Prices checked daily."


def structured_data(club: dict, offers: list[dict], url: str) -> str:
    """
    schema.org Product with an AggregateOffer.

    Only fields the data actually supports. No `review`, no `aggregateRating`
    invented from nothing, no `gtin` we never received. Where a seller rating
    exists in the feed it belongs to the SELLER, not the product, so it is not
    smuggled in here as if shoppers had rated the club.
    """
    if not offers:
        return ""
    currency = club.get("currency") or "USD"
    totals = [o["total"] for o in offers if o.get("total") is not None]
    if not totals:
        return ""

    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": club.get("name"),
        "url": url,
        "category": TYPE_LABELS.get(club.get("type"), "Golf Club"),
        "offers": {
            "@type": "AggregateOffer",
            "offerCount": len(offers),
            "lowPrice": round(min(totals), 2),
            "highPrice": round(max(totals), 2),
            "priceCurrency": currency,
        },
    }
    if club.get("brand"):
        data["brand"] = {"@type": "Brand", "name": club["brand"]}
    if club.get("image"):
        data["image"] = club["image"]

    return ('<script type="application/ld+json">'
            + json.dumps(data, separators=(",", ":"))
            + "</script>")


def ship_words(offer: dict, currency: str) -> str:
    shipping = offer.get("shipping")
    if shipping is None:
        return "shipping not stated"
    if shipping > 0:
        return f"incl. {money(shipping, currency)} shipping"
    return "free shipping"


def offer_row(offer: dict, currency: str, is_best: bool) -> str:
    condition = offer.get("condition")
    if condition == "new":
        cond_text = "New"
    else:
        base = {"open_box": "Open box", "refurbished": "Refurbished",
                "demo": "Demo"}.get(condition, "Used")
        cond_text = f"{base} · {offer['grade']}" if offer.get("grade") else base

    ship_text = ship_words(offer, currency)

    # The link goes where it goes. Until a merchant feed lands these are Google
    # Shopping result pages, so the button says what it does and the row says
    # where it lands, instead of a vague "Find it".
    url = offer.get("url") or ""
    via_google = "google." in url
    retailer = str(offer.get("retailer") or "the seller")
    aria = "Go to " + retailer + (" (opens Google Shopping)" if via_google else "")
    note = ' <span class="via">opens Google Shopping</span>' if via_google else ""

    rating = ""
    if offer.get("rating"):
        count = offer.get("rating_count")
        rating = f" · {offer['rating']}★" + (f" ({count})" if count else "")

    # Built as plain values first, then assembled. Nested f-strings and
    # backslashes inside f-string expressions only became legal in Python 3.12
    # (PEP 701); the workflow pins 3.11, where they are a SyntaxError. Keeping
    # the expressions trivial means this file does not care which it runs on.
    row_class = ' class="best"' if is_best else ""
    spec = offer.get("_label") or ""
    spec_html = '<span class="vspec">' + esc(spec) + "</span>" if spec else ""
    variant = str(offer.get("_v", 0))

    return (
        "<tr" + row_class + ' data-v="' + variant + '"'
        + ' data-total="' + esc(offer.get("total")) + '"'
        + ' data-seller="' + esc(retailer) + '"'
        + ' data-url="' + esc(url) + '"'
        + ' data-ship="' + esc(ship_text) + '">'
        '<td><span class="seller">' + esc(retailer) + "</span>" + note
        + '<span class="seen">' + esc(seen_label(offer.get("seen")))
        + esc(rating) + "</span></td>"
        "<td>" + esc(cond_text) + spec_html + "</td>"
        '<td class="r"><span class="total">'
        + esc(money(offer.get("total"), currency)) + "</span>"
        '<span class="ship">' + esc(ship_text) + "</span></td>"
        '<td class="r"><a class="go" href="' + esc(url) + '" target="_blank" '
        'rel="nofollow noopener sponsored" aria-label="' + esc(aria) + '">'
        "Go to seller</a></td>"
        "</tr>"
    )


def fitting_picker(club: dict, offers: list[dict]) -> str:
    """
    One chip per fitting that has a price, so a 9° stiff and a listing that
    never stated its loft are not read as one list. Shown only when there is
    more than one fitting to choose between. Without JavaScript the chips do
    nothing and every row stays on screen, which is still correct.
    """
    counts: dict[int, int] = {}
    for offer in offers:
        counts[offer["_v"]] = counts.get(offer["_v"], 0) + 1
    variants = club.get("variants") or []
    if len(counts) < 2:
        return ""
    chips = ['<button class="fit" type="button" data-v="" aria-pressed="true">'
             'All fittings <span class="fitn">' + str(len(offers)) + "</span></button>"]
    for index, variant in enumerate(variants):
        if index not in counts:
            continue
        label = variant.get("label") or "Fitting not stated"
        attrs = (' data-v="' + str(index) + '"'
                 + ' data-dex="' + esc(variant.get("dex") or "") + '"'
                 + ' data-flex="' + esc(variant.get("flex") or "") + '"')
        chips.append('<button class="fit" type="button"' + attrs
                     + ' aria-pressed="false">' + esc(label)
                     + ' <span class="fitn">' + str(counts[index]) + "</span></button>")
    return ('<div class="fitting"><h2 class="fithead">Your fitting</h2>'
            '<div class="fits" role="group" aria-label="Fitting">'
            + "".join(chips) + "</div></div>")


def price_check(club: dict, offers: list[dict], currency: str) -> str:
    """
    "Is today a good price?" from three numbers the feed already carries: the
    lowest price recorded in 90 days, today's best, and today's priciest
    seller. No chart: the feed keeps one 90-day low, not a daily history, and
    drawing a history we do not have would be making it up.

    A 90-day low under half of today's best is almost always a mismatched
    listing (a single iron filed under a set, a used club under new), so the
    box stays off rather than repeat it.
    """
    low = club.get("lowest_90d")
    if not offers or low is None:
        return ""
    best = offers[0]["total"]
    top = max(o["total"] for o in offers)
    if not best or low < best * 0.5 or low > best + 0.005:
        return ""
    span = top - low
    pos = 0 if span <= 0 else round((best - low) / span * 100, 1)
    pos = max(0.0, min(100.0, pos))
    gap = best - low
    if club.get("is_low") or gap < 0.005:
        verdict = "Today's best price is the lowest we've seen in 90 days."
    else:
        verdict = ("Today's best is " + money(gap, currency)
                   + " above the lowest price we've seen in 90 days.")
    return (
        '<section class="pricecheck" aria-labelledby="pchead">'
        '<h2 id="pchead">Is today a good price?</h2>'
        '<div class="pcbar" role="img" aria-label="' + esc(verdict) + '">'
        '<span class="pcfill" style="width:' + str(pos) + '%"></span>'
        '<span class="pcmark" style="left:' + str(pos) + '%"></span></div>'
        '<div class="pclabels"><span><b>' + esc(money(low, currency))
        + "</b> lowest in 90 days</span><span><b>" + esc(money(best, currency))
        + "</b> best today</span><span><b>" + esc(money(top, currency))
        + "</b> priciest seller today</span></div>"
        '<p class="pcnote">' + esc(verdict) + "</p></section>"
    )


BAG_SVG = ('<svg viewBox="0 0 24 24" width="20" height="20" fill="none" '
           'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
           'stroke-linejoin="round" aria-hidden="true"><path d="M7 7h10l-1.2 14H8.2z"/>'
           '<path d="M9.5 7V4.5h5V7"/></svg>')


def alert_box(club: dict, cheapest: dict | None) -> str:
    """The "email me when the price drops" box. Hidden in the HTML: alerts.js
    shows it only once the alerts service answers, so the page never offers
    a form that can't work."""
    if not cheapest or not cheapest.get("total"):
        return ""
    return (
        '<section class="alertbox" id="alertbox" hidden aria-labelledby="alerthead">'
        '<h2 id="alerthead">Watch this price</h2>'
        '<p class="alerttext">We\'ll email you when the best price drops below '
        '<b id="alertprice">' + esc(money(cheapest["total"], club.get("currency") or "USD"))
        + '</b>. One email to confirm, then only when it drops.</p>'
        '<form id="alertform" class="alertform" novalidate>'
        '<label class="sr" for="alertemail">Email address</label>'
        '<input id="alertemail" name="email" type="email" required autocomplete="email" '
        'inputmode="email" placeholder="you@example.com">'
        '<input class="hp" name="website" tabindex="-1" autocomplete="off" aria-hidden="true">'
        '<button type="submit">Email me</button>'
        '</form>'
        '<p class="alertmsg" id="alertmsg" role="status" aria-live="polite"></p>'
        '<p class="alertfine">Used only for this alert. Stop it from any email. '
        '<a href="/privacy#alerts">Privacy</a></p>'
        '</section>'
    )


def write_alerts_feed(clubs_dir: Path, slugs: list[tuple], payload: dict) -> int:
    """A small price file for the price-alert service: each club's page slug,
    name and today's best delivered price, plus the exchange rates. Keyed by
    slug rather than database id, because the database sits in a best-effort
    cache and ids would be reissued to other clubs if it were ever rebuilt.

    The service runs on Cloudflare's free plan, which allows about 10 ms of
    work per run, too little to read the full prices.json. It lives inside
    clubs/ so the daily refresh commits it with the pages, with no change to
    the workflow file."""
    rows = {}
    for club, slug in slugs:
        offers = live_offers(club)
        if offers and offers[0].get("total"):
            rows[slug] = [slug, club.get("name") or slug,
                                     round(float(offers[0]["total"]), 2)]
    fx = payload.get("fx") or {}
    feed = {
        "generated_at": payload.get("generated_at", ""),
        "currency": "USD",
        "rates": fx.get("rates") if fx.get("base") == "USD" else {},
        "clubs": rows,
    }
    (clubs_dir / "alerts-feed.json").write_text(
        json.dumps(feed, separators=(",", ":")), encoding="utf-8")
    return len(rows)


def render(club: dict, slug: str, generated: str, neighbours: list[tuple],
           fx: dict | None = None) -> str:
    offers = live_offers(club)
    currency = club.get("currency") or "USD"
    url = f"{SITE}/clubs/{slug}"
    name = club.get("name") or "Golf club"
    ctype = club.get("type")
    type_label = TYPE_LABELS.get(ctype, "Club")
    plural = TYPE_PLURAL.get(ctype, "clubs")

    best_new = best_of(offers, used=False)
    best_used = best_of(offers, used=True)
    cheapest = offers[0] if offers else None

    # The headline. One sentence stating what we found, from the numbers.
    if not offers:
        headline = ("No seller we reach is listing this club right now. "
                    "The page stays up because it usually comes back.")
    elif best_new and best_used:
        gap = abs(best_new["total"] - best_used["total"])
        if best_used["total"] < best_new["total"]:
            headline = (f"Cheapest used is {money(gap, currency)} less than cheapest "
                        f"new, delivered.")
        elif gap < 0.005:
            headline = "Cheapest new and cheapest used cost the same, delivered."
        else:
            headline = (f"New is {money(gap, currency)} cheaper than the cheapest "
                        f"used listing, delivered.")
    elif best_used:
        headline = "Only used listings right now — no seller we reach has it new."
    elif len({o.get("retailer") for o in offers}) == 1:
        headline = "Only one seller lists this club, so there is no other price to compare it with yet."
    else:
        # No cheapest-to-priciest gap here: the priciest listing is too often
        # a mismatched product, so the gap overstated the saving.
        sellers = len({o.get("retailer") for o in offers})
        headline = f"Compared across {sellers} sellers, cheapest delivered price first."

    rows = "".join(
        offer_row(o, currency, is_best=(o is cheapest)) for o in offers
    )

    # A dead image link falls back to the type label instead of a broken icon.
    placeholder = f'<span class="ph">{esc(type_label.lower())}</span>'
    shot = (f'<img src="{esc(club["image"])}" alt="" loading="lazy" '
            f'decoding="async" referrerpolicy="no-referrer" '
            f'onerror="this.parentNode.classList.add(\'noimg\')">' + placeholder
            if club.get("image") else placeholder)

    # The best box leads with one offer and a button straight to it. The
    # script swaps it when a fitting is picked; without the script it shows
    # the cheapest offer on the page, which is what the table's top row says.
    lead = best_new or best_used
    price_block = ""
    if lead:
        lead_kind = "new" if lead is best_new else "used"
        via = ("Opens Google Shopping, where you pick this seller's listing."
               if "google." in (lead.get("url") or "") else "")
        used_box = (
            '<div class="usedbox"><span class="kick">Used from</span>'
            "<b>" + esc(money(best_used["total"], currency)) + "</b>"
            '<span class="who">at ' + esc(best_used.get("retailer")) + "</span></div>"
            if best_used and lead is best_new else
            '<div class="usedbox none"><span class="kick">Used</span>'
            '<span class="who">No used listings for this club yet. We are adding '
            "pre-owned sellers.</span></div>"
            if not best_used else ""
        )
        price_block = (
            '<div class="buy">'
            '<div class="bestbox p-' + lead_kind + '">'
            '<span class="kick" id="bestkick">Best ' + lead_kind + " price</span>"
            '<div class="bestline"><b id="besttotal">' + esc(money(lead["total"], currency))
            + '</b><span class="ship" id="bestship">' + esc(ship_words(lead, currency)) + "</span></div>"
            '<span class="who">at <b id="bestseller">' + esc(lead.get("retailer")) + "</b></span>"
            '<div class="buyrow">'
            '<a class="gobig" id="bestgo" href="' + esc(lead.get("url") or "") + '" target="_blank" '
            'rel="nofollow noopener sponsored"><span id="bestgoname">Go to '
            + esc(lead.get("retailer")) + "</span></a>"
            '<button class="bagbig" type="button" id="bagbtn" hidden aria-pressed="false">'
            + BAG_SVG + '<span id="bagword">Save to my bag</span></button>'
            "</div>"
            + ('<p class="vianote">' + via + "</p>" if via else "")
            + "</div>" + used_box + "</div>"
        )

    related = ""
    if neighbours:
        links = "".join(
            f'<li><a href="/clubs/{esc(s)}">{esc(n)}</a></li>' for s, n in neighbours
        )
        related = (f'<h2>Other {esc(plural)}'
                   f'</h2><ul class="related">{links}</ul>')

    checked = ""
    if offers:
        freshest = min((days_old(o.get("seen")) for o in offers
                        if days_old(o.get("seen")) is not None), default=None)
        if freshest is not None:
            checked = ("checked today" if freshest <= 0
                       else "checked yesterday" if freshest == 1
                       else f"last checked {freshest} days ago")

    seller_count = club.get("sellers") or len({o.get("retailer") for o in offers})
    facts = " · ".join(filter(None, [
        type_label,
        f"{seller_count} seller" + ("" if seller_count == 1 else "s"),
        f"{len(offers)} listing" + ("" if len(offers) == 1 else "s"),
        checked,
    ]))

    table = ('<div class="scroller"><table><thead><tr><th scope="col">Seller</th>'
             '<th scope="col">Condition</th><th scope="col" class="r">Total</th>'
             '<th scope="col" class="r"><span class="sr">Link</span></th></tr></thead>'
             '<tbody id="offers">' + rows + '</tbody></table></div>'
             if rows else '<p class="empty">Nothing listed at the moment. This page is '
             'rebuilt every day, so it will fill back in when a seller lists one.</p>')

    sticky = ""
    if lead:
        sticky = (
            '<div class="stickybuy" id="stickybuy" aria-hidden="true">'
            '<div class="sbprice"><b id="sbtotal">' + esc(money(lead["total"], currency))
            + '</b><span id="sbseller">' + esc(lead.get("retailer")) + "</span></div>"
            '<a class="gobig" id="sbgo" tabindex="-1" href="' + esc(lead.get("url") or "")
            + '" target="_blank" rel="nofollow noopener sponsored">Go to seller</a></div>'
        )

    # Facts the page script needs for My bag and "You looked at". Kept to
    # values already on the page.
    data_attrs = (' data-id="' + esc(club.get("id")) + '" data-slug="' + esc(slug)
                  + '" data-name="' + esc(name) + '" data-price="'
                  + esc(cheapest["total"] if cheapest else "") + '" data-cur="'
                  + esc(currency) + '"')
    # The day's exchange rates, so fx.js can show visitors their own currency
    # without a second download. Only when they convert from this currency.
    if fx and fx.get("base") == currency and fx.get("rates"):
        data_attrs += (' data-fx="' + esc(json.dumps(
            {"base": fx["base"], "date": fx.get("date"), "rates": fx["rates"]},
            separators=(",", ":"))) + '"')

    type_link = '<a href="/?type=' + esc(ctype or "") + '">' + esc(plural.capitalize()) + "</a>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0f3d2a">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700;800&family=Cinzel:wght@700&family=Source+Sans+3:wght@400;600;700&display=swap">
<link rel="stylesheet" href="/page.css">
<link rel="stylesheet" href="/club.css">
<title>{esc(page_title(name, seller_count))}</title>
<meta name="description" content="{esc(meta_description(club, offers))}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:title" content="{esc(name)} — price comparison">
<meta property="og:description" content="{esc(meta_description(club, offers))}">
<meta property="og:url" content="{esc(url)}">
<meta property="og:type" content="website">
{structured_data(club, offers, url)}
<script src="/fx.js" defer></script>
<script src="/club.js" defer></script>
<script src="/alerts.js" defer></script>
</head>
<body{data_attrs}>
<header class="masthead">
  <div class="wrap">
    <a class="mark" href="/" aria-label="The Bag Drop, home"><span>The</span>Bag Drop</a>
    <nav aria-label="Club types">
      <a href="/?type=driver">Drivers</a>
      <a href="/?type=iron_set">Irons</a>
      <a href="/?type=wedge">Wedges</a>
      <a href="/?type=putter">Putters</a>
      <a class="baglink" href="/?bag=1">My bag<span class="bagn" id="bagcount" hidden></span></a>
    </nav>
  </div>
</header>
<main class="wrap club-page">
<nav class="crumbs" aria-label="Breadcrumb">
  <a href="/">Home</a> <span aria-hidden="true">/</span> {type_link} <span aria-hidden="true">/</span> <span>{esc(name)}</span>
</nav>

<div class="clubtop">
  <div class="shot">{shot}</div>
  <div>
    <h1>{esc(name)}</h1>
    <p class="kick facts">{esc(facts)}</p>
    <p class="headline">{esc(headline)}</p>
  </div>
</div>

{fitting_picker(club, offers)}

<div class="curbar" id="curbar" hidden></div>

{price_block}

{price_check(club, offers, currency)}

{alert_box(club, cheapest)}

<h2>Every price we found <span class="count" id="rowcount"></span></h2>
{table}

<p class="note">Totals include shipping where the seller states it, in
{esc(currency)}.<span id="fxnote" hidden></span> Prices are collected once a day from public shopping listings
and are not guaranteed — check the seller's own page before you buy. Ranking is
by total price and nothing else.</p>

{related}

<p class="backlink"><a href="/">Compare every club we track</a></p>
</main>
{sticky}
<footer>
  <div class="wrap">
    <span class="kick">Prices generated {esc(generated)}</span>
    <a href="/about">About</a>
    <a href="/privacy">Privacy</a>
    <a href="/terms">Terms</a>
  </div>
</footer>
</body>
</html>
"""


# --- sitemap --------------------------------------------------------------

def write_sitemap(out_dir: Path, pages: list[str], today: str) -> None:
    static = [("/", "daily", "1.0"), ("/about", "monthly", "0.5"),
              ("/privacy", "yearly", "0.3"), ("/terms", "yearly", "0.3")]
    entries = [
        f"  <url><loc>{SITE}{path}</loc><lastmod>{today}</lastmod>"
        f"<changefreq>{freq}</changefreq><priority>{pri}</priority></url>"
        for path, freq, pri in static
    ]
    entries += [
        f"  <url><loc>{SITE}/clubs/{slug}</loc><lastmod>{today}</lastmod>"
        f"<changefreq>daily</changefreq><priority>0.7</priority></url>"
        for slug in pages
    ]
    body = "\n".join(entries)
    (out_dir / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- Written by scripts/build_pages.py on every refresh. -->\n"
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n</urlset>\n",
        encoding="utf-8",
    )


def write_index(out_dir: Path, pages: list[tuple], today: str) -> None:
    """
    A plain A–Z of every club page.

    The sitemap tells crawlers the pages exist; this gives them, and anyone
    without JavaScript, a path to actually walk. One link per club, no script.
    """
    by_letter: dict[str, list[tuple]] = {}
    for slug, name, type_key in sorted(pages, key=lambda p: p[1].lower()):
        by_letter.setdefault(name[:1].upper(), []).append((slug, name))

    sections = ""
    for letter in sorted(by_letter):
        links = "".join(f'<li><a href="/clubs/{esc(s)}">{esc(n)}</a></li>'
                        for s, n in by_letter[letter])
        sections += f'<h2 id="{esc(letter)}">{esc(letter)}</h2><ul class="related">{links}</ul>'

    (out_dir / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0f3d2a">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700;800&family=Cinzel:wght@700&family=Source+Sans+3:wght@400;600;700&display=swap">
<link rel="stylesheet" href="/page.css">
<link rel="stylesheet" href="/club.css">
<title>Every golf club we track — {len(pages)} clubs | The Bag Drop</title>
<meta name="description" content="An A-Z of every golf club The Bag Drop tracks prices for, {len(pages)} in all, each with its own price comparison page.">
<link rel="canonical" href="{SITE}/clubs/">
</head>
<body>
<header class="masthead">
  <div class="wrap">
    <a class="mark" href="/" aria-label="The Bag Drop, home"><span>The</span>Bag Drop</a>
    <nav>
      <a href="/">Compare prices</a>
      <a href="/about">About</a>
      <a href="/privacy">Privacy</a>
      <a href="/terms">Terms</a>
    </nav>
  </div>
</header>
<main class="wrap club-page">
<h1>Every club we track</h1>
<p class="lede">{len(pages)} clubs, each with its own page of prices. Rebuilt daily.</p>
{sections}
<p class="backlink"><a href="/">Back to the search</a></p>
</main>
<footer>
  <div class="wrap">
    <span class="kick">Generated {esc(today)}</span>
    <a href="/about">About</a>
    <a href="/privacy">Privacy</a>
    <a href="/terms">Terms</a>
  </div>
</footer>
</body>
</html>
""", encoding="utf-8")


# --- main -----------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="Generate one page per club")
    ap.add_argument("--prices", default="site/prices.json")
    ap.add_argument("--out", default="site")
    ap.add_argument("--limit", type=int, help="only the first N clubs (for a look)")
    args = ap.parse_args()

    payload = json.loads(Path(args.prices).read_text(encoding="utf-8"))
    clubs = payload.get("clubs", [])
    if args.limit:
        clubs = clubs[: args.limit]
    if not clubs:
        raise SystemExit("No clubs in the price file. Run the export first.")

    out_dir = Path(args.out)
    clubs_dir = out_dir / "clubs"
    # Clubs that fall out of the catalogue must lose their page, or the site
    # slowly fills with URLs quoting prices nobody can buy any more.
    if clubs_dir.exists():
        shutil.rmtree(clubs_dir)
    clubs_dir.mkdir(parents=True, exist_ok=True)

    generated = payload.get("generated_at", "")[:10] or date.today().isoformat()
    fx = payload.get("fx")
    today = date.today().isoformat()

    taken: dict[str, str] = {}
    slugs = [(club, club_slug(club, taken)) for club in clubs]

    by_type: dict[str, list[tuple]] = {}
    for club, slug in slugs:
        by_type.setdefault(club.get("type"), []).append((slug, club.get("name")))

    written = []
    for club, slug in slugs:
        siblings = [p for p in by_type.get(club.get("type"), [])
                    if p[0] != slug][:6]
        (clubs_dir / f"{slug}.html").write_text(
            render(club, slug, generated, siblings, fx), encoding="utf-8"
        )
        written.append((slug, club.get("name") or slug, club.get("type")))

    write_index(clubs_dir, written, today)
    watched = write_alerts_feed(clubs_dir, slugs, payload)
    write_sitemap(out_dir, [s for s, _, _ in written], today)

    # Write each club's slug back into the price file, so the homepage links to
    # the right page without having to re-derive the slug in JavaScript. Two
    # implementations of the same slug rule would drift the first time two
    # clubs collided, and the homepage would start linking to 404s.
    for club, slug in slugs:
        club["slug"] = slug
    Path(args.prices).write_text(
        json.dumps(payload, separators=(",", ":")), encoding="utf-8"
    )

    print(f"{len(written)} club pages -> {clubs_dir}")
    print(f"sitemap: {len(written) + 4} urls -> {out_dir / 'sitemap.xml'}")
    print(f"index:   {clubs_dir / 'index.html'}")
    print(f"alerts:  {watched} clubs -> {clubs_dir / 'alerts-feed.json'}")


if __name__ == "__main__":
    main()
