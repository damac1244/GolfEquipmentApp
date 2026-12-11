#!/usr/bin/env python3
"""
Turn the database into one JSON file a static website can read.

This is what lets the site work with no server at all. Cloudflare Pages serves
prices.json next to index.html, the page fetches it, and there is nothing to
run, pay for, or keep alive.

    python scripts/export_prices.py                       # -> site/prices.json
    python scripts/export_prices.py --out docs/prices.json
    python scripts/export_prices.py --min-offers 2        # only real comparisons

Prices are as fresh as the last ingest, which for golf equipment is fine —
retailers reprice in campaign cycles, not by the second.

Sanity limit: at a few thousand products this file gets too big for a browser
to load happily. That is the point to move to a real server, and the script
warns you when you are close.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app import fx  # noqa: E402
from app import catalogue  # noqa: E402

SIZE_WARN_MB = 2.0

# An offer priced below this fraction of the group's median is almost certainly
# not the same thing as the others -- typically a single iron sitting in a set's
# listing, or a headcover, or a shaft alone.
#
# Why a price rule rather than better parsing: retailers list an individual iron
# and a full seven-iron set under the same words ("Titleist T150 Irons"), so no
# amount of title reading separates them. The price does. Real observed case:
# a $170 single iron inside a set group averaging $1,400, which the site would
# have advertised as $1,825 of savings that do not exist.
#
# These offers are NOT deleted. They are flagged, kept out of the headline
# best/spread figures, and shown with a warning — hiding data would be worse
# than showing it honestly labelled.
QUANTITY_OUTLIER_RATIO = 0.5

# And the same problem at the other end. Observed live: Titleist Pro V1x golf
# balls listed from $27.99 to $591.44 — the $591 being a bulk case, not a
# dozen. The first version of this guard only looked downward, so an expensive
# mismatch sailed through and inflated the spread from the top instead.
#
# 3x the median is deliberately loose: a new club really can cost three times a
# well-worn used one, and that is a comparison worth showing. Beyond 3x you are
# almost always looking at a different quantity.
QUANTITY_OUTLIER_HIGH = 3.0

# Below this many offers a median means little, so small groups use the rule
# below instead of being left unchecked. Leaving them unchecked was the first
# attempt, and it let a 2-seller product through at $137 against $1,057.
MIN_OFFERS_FOR_MEDIAN = 4

# Small-group rule: with only 2-3 offers there is no meaningful middle, so
# compare against the dearest instead. Anything under this fraction of the most
# expensive offer is treated as a different item.
#
# Calibrated against real golf pricing: the legitimate range for one club
# across sellers — new at full price down to a well-worn used copy — tops out
# around 3x. Beyond that you are looking at a single iron in a set's listing,
# a head-only, or a shaft. 0.35 sits just past 3x and leaves genuine used
# bargains alone.
SMALL_GROUP_MAX_RATIO = 0.35


FLEX_WORDS = {"R": "Regular", "S": "Stiff", "X": "X-Stiff", "TX": "Tour X",
              "A": "Senior", "L": "Ladies"}

TYPE_LABELS = {
    "driver": "Driver", "fairway_wood": "Fairway Wood", "hybrid": "Hybrid",
    "iron_set": "Irons", "single_iron": "Iron", "wedge": "Wedge",
    "putter": "Putter", "golf_balls": "Golf Balls",
}

# Only iron sets carry the year in their identity, because only there does the
# generation change the club. Everywhere else a year in the title is just how
# one shop writes the same club, so it must not split the family.
YEAR_IS_PART_OF_THE_CLUB = {"iron_set", "single_iron"}


def bounce_degrees(bounce: str | None) -> float | None:
    """The matcher stores loft and bounce together ("56/10"); the bounce is the second."""
    if not bounce:
        return None
    head, _, tail = str(bounce).partition("/")
    try:
        loft, deg = float(head), float(tail)
    except ValueError:
        return None
    # "60.0" (a loft written with a decimal) and "34.25" (a putter length)
    # come through as loft/bounce pairs too. Real wedge bounce is 2-20 degrees
    # on a 44-65 degree wedge; anything else is not a bounce.
    if not (44 <= loft <= 65 and 2 <= deg <= 20):
        return None
    return deg


def variant_label(p, audience: str | None = None, grind: str | None = None) -> str:
    """
    What makes this variant different from its siblings: "4-PW, Stiff, RH".

    Empty when no seller stated a spec. That is not a failure — roughly half of
    all listings never say the loft — and the page says so out loud rather than
    pretending the row is the definitive one.
    """
    spec: list[str] = []
    if p["set_composition"]:
        spec.append(p["set_composition"])
    if p["loft"] is not None:
        spec.append(f'{p["loft"]:g}°')
    if bounce_degrees(p["bounce"]) is not None:
        spec.append(f'{bounce_degrees(p["bounce"]):g}° bounce')
    if grind:
        spec.append(f"{grind} grind")
    if p["length"]:
        spec.append(f'{p["length"]:g}"')
    if p["flex"]:
        spec.append(FLEX_WORDS.get(p["flex"], p["flex"]))
    if p["dexterity"]:
        spec.append(p["dexterity"])
    # "Ladies" flex already says it; otherwise name a women's version outright.
    if audience == "women" and p["flex"] != "L":
        spec.append("Women's")
    return ", ".join(spec)


def club_key(v: dict) -> tuple:
    """
    The club a variant belongs to — everything except the fitting specs.

    The model is the cleaned one: "ZX5 Evenflow Riptide 60" and "ZX5" are the
    same driver with a shaft named in one title, so they group as one club.
    """
    year = v["year"] if v["type"] in YEAR_IS_PART_OF_THE_CLUB else None
    brand, model = display_brand_model(v)
    return (brand, v["type"], model, year)


# Sub-brands that sellers sometimes file under the parent: "Titleist SM10
# Vokey Wedge" is the Vokey SM10, and showed as a second SM10 beside it.
SUB_BRANDS = {"titleist": ["vokey", "scotty cameron"], "callaway": ["odyssey"]}


def display_brand_model(v: dict) -> tuple[str | None, str]:
    """The brand and tidy model a club is shown and grouped under."""
    brand = v["brand"]
    model = catalogue.clean_model(v["model"])
    for sub in SUB_BRANDS.get((brand or "").lower(), []):
        words = model.split()
        n = len(sub.split())
        for i in range(len(words) - n + 1):
            if " ".join(words[i:i + n]) == sub and len(words) > n:
                brand = {"vokey": "Vokey", "scotty cameron": "Scotty Cameron",
                         "odyssey": "Odyssey"}[sub]
                model = " ".join(words[:i] + words[i + n:])
                break
    if v["type"] == "wedge":
        # "Milled Grind 4 TW" is the TW grind of the MG4, not its own club.
        model, _ = catalogue.split_wedge_grind(brand, model)
    return brand, model


# How golf brands actually write their model names. str.title() turned
# "Srixon ZXi LS" into "Srixon Zxi Ls" and "TSR3" into "Tsr3", which reads like
# a typo in every title, search result and page heading.
#
# Rule: a word with a digit in it is a model code and is uppercased ("tsr3" ->
# "TSR3", "p790" -> "P790"); short letter codes in UPPER_WORDS are uppercased;
# everything else is title case. MODEL_WORDS holds the names whose own casing
# is mixed and would be wrong either way.
MODEL_WORDS = {
    "qi": "Qi", "qi10": "Qi10", "qi35": "Qi35", "qi4d": "Qi4D",
    "zxi": "ZXi", "zxi4": "ZXi4", "zxi5": "ZXi5", "zxi5+": "ZXi5+", "zxi7": "ZXi7",
    "gts": "GTs", "gts2": "GTs2", "gts3": "GTs3", "gts4": "GTs4",
    "ai": "Ai", "ti": "Ti", "stealth2": "Stealth2", "limit3d": "Limit3D",
    "mezz.1": "Mezz.1", "link.1": "Link.1", "oz.1": "OZ.1", "oz.1i": "OZ.1i",
    "prov1": "Pro V1", "1st": "1st", "50th": "50th", "250th": "250th",
    "gen2": "Gen2", "lab": "LAB", "v1x": "V1x", "tp5x": "TP5x",
}
UPPER_WORDS = {
    "b", "c", "d", "g", "h", "i", "k", "m", "p", "q", "t", "v", "z",
    "amt", "avx", "awt", "bb", "cb", "cbx", "cg", "ch", "db", "dcb", "df", "dfx",
    "ds", "dvs", "dzb", "ex", "fg", "hb", "hd", "hl", "hx", "ii", "iii", "jpx",
    "le", "lme", "ls", "lst", "mg", "mim", "mk", "mmt", "mt", "oc", "og", "os",
    "pcb", "pld", "pmp", "pvd", "rb", "rct", "rkt", "rs", "rtx", "rtz", "rx",
    "rxs", "sb", "se", "sfw", "sft", "sim", "sp", "ss", "st", "std", "tcs", "tec",
    "tp", "trk", "tsi", "tsr", "tw", "tws", "uhx", "uw", "vzn", "xl", "xs", "xv",
    "zt", "zx",
}


def model_title(model: str) -> str:
    """'zxi ls' -> 'ZXi LS', 'tsr3' -> 'TSR3', 'spider tour' -> 'Spider Tour'."""
    out = []
    for word in model.split():
        low = word.lower()
        if low in MODEL_WORDS:
            out.append(MODEL_WORDS[low])
        elif any(ch.isdigit() for ch in low) or low in UPPER_WORDS:
            out.append(word.upper())
        else:
            out.append(word.title())
    return " ".join(out)


def club_name(v: dict) -> str:
    """
    "TaylorMade P790 Irons (2023)".

    The year belongs in the name whenever it is part of the identity. Without
    it four generations of P790 all rendered as the same title and the site
    looked like it was showing the same club four times.
    """
    brand, model = display_brand_model(v)
    bits = [brand or "", model_title(model)]
    if v["type"] in TYPE_LABELS:
        bits.append(TYPE_LABELS[v["type"]])
    name = " ".join(b for b in bits if b).strip() or "Unknown club"
    if v["year"] and v["type"] in YEAR_IS_PART_OF_THE_CLUB:
        name += f' ({v["year"]})'
    return name


def group_into_clubs(variants: list[dict]) -> list[dict]:
    """
    Collapse fitting variants into one club.

    Sellers describe the same club at wildly different levels of detail: one
    says "Callaway Elyte Driver", the next "Elyte Driver 10.5° Regular RH".
    Both are right, and the matcher is right to keep them apart — a 9° stiff is
    not a 12° ladies, and quoting one price for both would be a lie. But it
    left ten rows for one club, the sellers scattered between them, and no row
    with enough offers to be worth reading.

    So identity stays strict and presentation groups. The club is what someone
    searches for; the variant is what they buy.
    """
    groups: dict[tuple, list[dict]] = {}
    for v in variants:
        groups.setdefault(club_key(v), []).append(v)

    clubs = []
    for key, vs in groups.items():
        # Most specific first: a labelled variant is more useful at the top
        # than the "spec not stated" pile, and cheapest first within that.
        vs.sort(key=lambda v: (not v["label"], v["best"]))

        comparable = [o for v in vs for o in v["offers"] if not o["suspect"]]
        if not comparable:
            comparable = [o for v in vs for o in v["offers"]]

        best = min(o["total"] for o in comparable)
        lead = next((v for v in vs
                     if any(o["total"] == best for o in v["offers"] if o in comparable)),
                    vs[0])

        # The saving we advertise is the biggest gap WITHIN one variant — a
        # price difference on an identical item, which someone can actually
        # act on. Measuring across variants would resurrect the fake-saving
        # problem in a new costume: a 9° stiff against a 12° ladies is not a
        # deal, it is two different clubs.
        deepest = max(vs, key=lambda v: v["spread"])

        new_from = [v["new_from"] for v in vs if v["new_from"] is not None]
        label = release_label(key, vs)
        used_from = [v["used_from"] for v in vs if v["used_from"] is not None]

        clubs.append({
            "id": f'c{vs[0]["id"]}',
            "name": club_name(vs[0]),
            "brand": key[0],
            "type": vs[0]["type"],
            "model": key[2],
            "year": key[3],
            # From data/club_models.csv. release_year is null when the name
            # was used for several generations and no seller said which;
            # release_years then lists every year it could be.
            "family": label["family"],
            "release_year": label["year"],
            "release_years": label["years"],
            # "women" or "junior" when the club is made for them; has_womens
            # when a women's version is among the fittings.
            "audience": label["audience"],
            "has_womens": label["has_womens"],
            # Wedges only: what the maker sells (loft range, grinds with
            # their bounce) and the lofts and grinds sellers actually named.
            "wedge": wedge_info(key[0], key[1], label["family"], vs),
            "image": next((v["image"] for v in vs if v["image"]), None),
            "currency": vs[0]["currency"],
            # Distinct sellers across the whole club. This is the number the
            # old layout could never show: the sellers were real, they were
            # just split across rows.
            "sellers": len({o["retailer"] for o in comparable}),
            "variant_count": len(vs),
            "best": best,
            "spread": deepest["spread"],
            "spread_pct": deepest["spread_pct"],
            "new_from": min(new_from) if new_from else None,
            "used_from": min(used_from) if used_from else None,
            "suspect_count": sum(v["suspect_count"] for v in vs),
            # Both come from the variant that holds the headline price. Taking
            # the minimum across every fitting compared a full set's price
            # today with a single iron's price last month.
            "is_low": lead["is_low"],
            "lowest_90d": lead["lowest_90d"],
            "variants": vs,
        })

    clubs.sort(key=lambda c: c["spread"], reverse=True)
    return clubs


def wedge_info(brand: str | None, club_type: str | None, family: str | None,
               vs: list[dict]) -> dict | None:
    if club_type != "wedge":
        return None
    spec = catalogue.wedge_spec(brand, family)
    listed_lofts = sorted({v["loft"] for v in vs if v.get("loft")})
    listed_grinds = sorted({v["grind"] for v in vs if v.get("grind")})
    listed_bounce = sorted({catalogue.bounce_class(v.get("bounce_deg"))
                            for v in vs if v.get("bounce_deg") is not None})
    if not (spec or listed_lofts or listed_grinds):
        return None
    return {
        "lofts": spec["lofts"] if spec else None,
        "grinds": spec["grinds"] if spec else [],
        "note": spec["note"] if spec else None,
        "listed_lofts": listed_lofts,
        "listed_grinds": listed_grinds,
        "listed_bounce": listed_bounce,
    }


def release_label(key: tuple, vs: list[dict]) -> dict:
    """Family, release year and who it is for, for one club."""
    brand, club_type, model, key_year = key
    title_years: set[int] = set()
    for v in vs:
        title_years |= set(v.get("title_years") or [])
        if v.get("year"):
            title_years.add(v["year"])
    if key_year:
        title_years = {key_year}
    ident = catalogue.identify(brand, club_type, model, title_years)

    said_women = [v for v in vs if v.get("audience") == "women"]
    juniors = [v for v in vs if v.get("audience") == "junior"]
    audience = ident.audience if ident else None
    if len(juniors) * 2 >= len(vs):
        audience = "junior"
    elif not audience and len(said_women) == len(vs):
        audience = "women"
    # Ladies flex alone does not make a club a women's model, but it does mean
    # there is a version for women to buy.
    has_womens = bool(said_women) or audience == "women" or \
        any(v.get("flex") == "L" for v in vs)

    year, years = (ident.year, ident.years) if ident else (None, [])
    # Iron sets carry the seller's year in their name ("P790 Irons (2023)"),
    # so the label has to agree with it.
    # Not a year ahead, though: shops sell autumn launches as next year's
    # model ("ZXi5 '27"), and the list knows when it really came out.
    this_year = datetime.now(timezone.utc).year
    if key_year and key_year not in years and (not years or key_year <= this_year):
        year, years = key_year, [key_year]
    # A year the seller wrote is better than nothing when the club is not on
    # the reference list yet.
    if not years and len(title_years) == 1:
        year = next(iter(title_years))
        years = [year]
    return {
        "family": ident.family if ident else None,
        "year": year,
        "years": years,
        "audience": audience,
        "has_womens": has_womens,
    }


def median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def flag_foreign_currencies(offers: list[dict]) -> int:
    """
    Keep one product's comparison inside one currency. Returns how many offers
    were set aside.

    A US query can still surface a seller quoting pounds or Canadian dollars.
    Ranking those totals against each other is not a near-miss, it is
    arithmetic on different units: £899 would sort below $1,099 and be
    presented as the better buy. The majority currency wins the group and the
    rest are flagged, exactly like a quantity mismatch -- shown, labelled, and
    kept out of the headline figures.
    """
    present = [o.get("currency") for o in offers if o.get("currency")]
    if len(set(present)) < 2:
        return 0

    counts: dict[str, int] = {}
    for c in present:
        counts[c] = counts.get(c, 0) + 1
    # Ties break towards the cheaper-to-explain option: the currency of the
    # cheapest offer in the group, so the headline price stays a real one.
    dominant = max(counts, key=lambda c: (counts[c], -min(
        o["total"] for o in offers if o.get("currency") == c)))

    flagged = 0
    for o in offers:
        if o.get("currency") and o["currency"] != dominant:
            # Count only rows the quantity pass had not already set aside,
            # so a single bad offer is not reported twice.
            if not o.get("suspect"):
                flagged += 1
            o["suspect"] = True
            o["suspect_reason"] = "currency"
    return flagged


def _via_google(url: str | None) -> bool:
    host = (urlparse(url or "").netloc or "").lower()
    return host == "google.com" or host.endswith(".google.com")


def prefer_direct_links(offers: list[dict]) -> list[dict]:
    """
    Once a seller has a row with its own link (from the store panel), its
    Google-Shopping rows for the same item and condition are the same offer
    seen second-hand. Keep the direct one; showing both would count the
    seller twice and send people via Google for no reason.
    """
    direct = {(o["retailer"].lower(), o["condition"]) for o in offers
              if not _via_google(o["url"])}
    return [o for o in offers
            if not (_via_google(o["url"]) and (o["retailer"].lower(), o["condition"]) in direct)]


def plausible_floor(totals: list[float]) -> float:
    """The lowest total that can still be the same item, by the same rule
    flag_quantity_outliers uses. 0 when there is too little to judge."""
    if len(totals) < 2:
        return 0.0
    if len(totals) >= MIN_OFFERS_FOR_MEDIAN:
        return median(totals) * QUANTITY_OUTLIER_RATIO
    return max(totals) * SMALL_GROUP_MAX_RATIO


def flag_quantity_outliers(offers: list[dict]) -> int:
    """
    Mark offers too cheap to plausibly be the same item. Returns how many.
    Every offer gets an explicit `suspect` key so the front end never has to
    guess at a missing field.
    """
    for o in offers:
        o["suspect"] = False
        o["suspect_reason"] = None

    totals = [o["total"] for o in offers]
    if len(totals) < 2:
        return 0

    if len(totals) >= MIN_OFFERS_FOR_MEDIAN:
        reference = median(totals)
        low = reference * QUANTITY_OUTLIER_RATIO
        high = reference * QUANTITY_OUTLIER_HIGH
    else:
        # With two or three offers there is no meaningful middle, and no way to
        # tell which end is the odd one out. Compare against the dearest and
        # flag only the bottom -- the safer guess, since a mismatched single
        # club is far more common than a mismatched bulk case.
        reference = max(totals)
        low = reference * SMALL_GROUP_MAX_RATIO
        high = float("inf")

    if reference <= 0:
        return 0

    flagged = 0
    for o in offers:
        if o["total"] < low or o["total"] > high:
            o["suspect"] = True
            o["suspect_reason"] = "quantity"
            flagged += 1

    # Never flag everything -- if each offer is below the threshold the
    # threshold is wrong, not the data.
    if flagged == len(offers):
        for o in offers:
            o["suspect"] = False
            o["suspect_reason"] = None
        return 0
    return flagged


def build(conn: sqlite3.Connection, min_offers: int, include_used: bool) -> dict:
    products = []

    rows = conn.execute("""
        SELECT id, display_name, brand, club_type, model, loft, flex,
               dexterity, set_composition, bounce, length, year,
               image_url, msrp
          FROM products ORDER BY display_name
    """).fetchall()

    # Seller titles say things the parsed fields drop: "Women's", "Junior",
    # "2023". Read once, grouped by product.
    titles: dict[int, list[str]] = {}
    for t in conn.execute("SELECT product_id, title FROM offers"):
        titles.setdefault(t["product_id"], []).append(t["title"] or "")

    for p in rows:
        sql = """
            SELECT retailer, source, condition, grade, price, shipping,
                   currency, url, commission_rate, rating, rating_count,
                   last_seen
              FROM offers WHERE product_id = ?
        """
        params: list = [p["id"]]
        if not include_used:
            sql += " AND condition = 'new'"
        sql += " ORDER BY (price + COALESCE(shipping, 0)) ASC"

        offers = []
        for o in conn.execute(sql, params):
            total = round(o["price"] + (o["shipping"] or 0), 2)
            offers.append({
                "retailer": o["retailer"],
                "condition": o["condition"],
                "grade": o["grade"],
                "price": round(o["price"], 2),
                # null means unknown shipping, which is not the same as free.
                "shipping": o["shipping"],
                "total": total,
                "currency": o["currency"] or "USD",
                "url": o["url"],
                # Whether this row pays you. The page must never sort on it,
                # but you want to know.
                "earns": bool(o["commission_rate"]),
                "rating": o["rating"],
                "rating_count": o["rating_count"],
                "seen": o["last_seen"],
            })

        offers = prefer_direct_links(offers)

        if len(offers) < min_offers:
            continue

        # Order matters: the quantity pass clears the flags before setting its
        # own, so the currency pass has to run after it, not before.
        suspect_count = flag_quantity_outliers(offers)
        suspect_count += flag_foreign_currencies(offers)

        # Headline numbers come from comparable offers only. A suspect row can
        # still be the genuinely cheapest thing on the page, but claiming it as
        # "the best price for this product" would be false.
        comparable = [o for o in offers if not o["suspect"]]
        if not comparable:
            comparable = offers

        totals = [o["total"] for o in comparable]
        best, worst = min(totals), max(totals)

        history = [dict(h) for h in conn.execute("""
            SELECT observed_on, MIN(price) AS low
              FROM price_history
             WHERE product_id = ? AND observed_on >= date('now', '-90 days')
             GROUP BY observed_on ORDER BY observed_on
        """, (p["id"],))]

        # The history table keeps every seller's daily price, including the
        # ones flagged above as a different item (a single iron filed under a
        # set, a used club, a three-pack). Left in, one of those becomes the
        # "90-day low" and the page claims a $500 set was once $75. Hold the
        # history to the same floor the current offers have to clear.
        floor = plausible_floor([o["total"] for o in offers])
        lows = [h["low"] for h in history if h["low"] >= floor]
        history = [h for h in history if h["low"] >= floor]
        grind = None
        if p["club_type"] == "wedge":
            ident = catalogue.identify(p["brand"], "wedge",
                                       catalogue.clean_model(p["model"]))
            spec = catalogue.wedge_spec(p["brand"], ident.family if ident else None)
            if spec:
                _, grind = catalogue.split_wedge_grind(
                    p["brand"], catalogue.clean_model(p["model"]))
                grind = grind or catalogue.grind_in(
                    titles.get(p["id"], []), [g["code"] for g in spec["grinds"]])

        products.append({
            "id": p["id"],
            "name": p["display_name"],
            "brand": p["brand"],
            "type": p["club_type"],
            "model": p["model"],
            "loft": p["loft"],
            "flex": p["flex"],
            "dex": p["dexterity"],
            "set": p["set_composition"],
            "bounce": p["bounce"],
            "length": p["length"],
            "year": p["year"],
            "image": p["image_url"],
            "audience": catalogue.audience(titles.get(p["id"], [])),
            "title_years": sorted(catalogue.years_in(titles.get(p["id"], []))),
            # What distinguishes this variant from its siblings, e.g.
            # "10.5°, Regular, RH". Empty when no seller stated a spec.
            "grind": grind,
            "bounce_deg": bounce_degrees(p["bounce"]),
            "label": variant_label(p, catalogue.audience(titles.get(p["id"], [])), grind),
            # The currency the headline figures are quoted in. Comparable
            # offers share one by construction, so the first is the group's.
            "currency": comparable[0]["currency"],
            "best": best,
            "worst": worst,
            "spread": round(worst - best, 2),
            "spread_pct": round((worst - best) / worst * 100, 1) if worst else 0.0,
            "new_from": min([o["total"] for o in comparable if o["condition"] == "new"],
                            default=None),
            "used_from": min([o["total"] for o in comparable if o["condition"] != "new"],
                             default=None),
            # Sellers whose price actually counts. A seller whose only listing
            # was set aside still appears in the table, but claiming them in
            # "6 sellers" would overstate how much comparing we did.
            "retailers": len({o["retailer"] for o in comparable}),
            "suspect_count": suspect_count,
            "lowest_90d": round(min(lows), 2) if lows else None,
            # Only claim a low when there is enough history to mean it.
            "is_low": bool(lows and len(history) >= 3 and best <= min(lows) + 0.005),
            "offers": offers,
        })

    clubs = group_into_clubs(products)

    # What currency is this site in? Counted rather than assumed, so the page
    # states what the data actually holds. `currencies` lets the front end tell
    # the ordinary case (one currency, label it once) from the awkward one
    # (several, label every row).
    tally: dict[str, int] = {}
    for p in products:
        for o in p["offers"]:
            tally[o["currency"]] = tally.get(o["currency"], 0) + 1
    primary = max(tally, key=lambda c: tally[c]) if tally else "USD"

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "club_count": len(clubs),
        # Variants: the same club at a specific loft, flex and dexterity.
        "product_count": len(products),
        "offer_count": sum(len(p["offers"]) for p in products),
        "retailer_count": len({o["retailer"] for p in products for o in p["offers"]}),
        "currency": primary,
        "currencies": dict(sorted(tally.items(), key=lambda kv: -kv[1])),
        "clubs": clubs,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Export prices for a static site")
    ap.add_argument("--out", default="site/prices.json")
    ap.add_argument("--min-offers", type=int, default=1,
                    help="skip products with fewer offers than this "
                         "(2 = only real comparisons)")
    ap.add_argument("--new-only", action="store_true",
                    help="exclude used and open-box listings")
    ap.add_argument("--no-fx", action="store_true",
                    help="skip exchange rates (the site then shows the data's "
                         "own currency only)")
    args = ap.parse_args()

    conn = db.connect()
    try:
        payload = build(conn, args.min_offers, include_used=not args.new_only)
    finally:
        conn.close()

    if not payload["clubs"]:
        print("No products to export. Run an ingest first:")
        print("  python -m app.ingest --source shopping")
        raise SystemExit(1)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Exchange rates, so the site can show visitors their own currency. Only
    # when the data is in one currency: converting a mixed file would hide
    # which figures were which. Yesterday's file supplies a fallback.
    fx_note = "skipped"
    if not args.no_fx and len(payload["currencies"]) == 1:
        previous = None
        try:
            previous = json.loads(out.read_text()).get("fx")
        except (OSError, ValueError, AttributeError):
            pass
        rates, fx_note = fx.rates_for(payload["currency"], previous)
        if rates:
            payload["fx"] = rates

    out.write_text(json.dumps(payload, separators=(",", ":")))

    size_mb = out.stat().st_size / 1_048_576
    print(f"{payload['club_count']} clubs ({payload['product_count']} variants), "
          f"{payload['offer_count']} offers from {payload['retailer_count']} retailers")
    mix = payload["currencies"]
    print("currency: " + ", ".join(f"{c} x{n}" for c, n in mix.items()))
    if len(mix) > 1:
        print("  ! More than one currency in the data. Offers outside the "
              "majority currency are flagged and kept out of headline prices.")
    fx_line = payload.get("fx")
    print(f"exchange rates: {fx_note}"
          + (f" ({len(fx_line['rates'])} currencies, {fx_line['date']})" if fx_line else ""))
    print(f"-> {out} ({size_mb:.2f} MB)")

    if size_mb > SIZE_WARN_MB:
        print(f"\n  ! Over {SIZE_WARN_MB} MB. Browsers will start to feel this.")
        print("    Narrow it with --min-offers 2, or move to a real API.")


if __name__ == "__main__":
    main()
