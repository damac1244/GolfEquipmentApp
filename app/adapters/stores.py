"""
Store-panel adapter: the seller's own link instead of a Google page.

Every shopping-search offer links to a google.com Shopping page, because that
is the only link Serper returns. SerpApi can open Google's "compare stores"
panel for a product (its Immersive Product API), which lists each store with
its OWN link, price and shipping. A free test on 7 Dec 2026 got 99 of 99
store links pointing straight at the seller.

Budget. Each club costs 2 SerpApi searches (one search to find the product's
panel, one to open it). The free plan is 250 searches a month, so this runs a
few clubs a day (GOLF_STORE_LOOKUPS_PER_DAY, default 4 = about 240 a month)
and rotates through the top clubs (GOLF_STORE_TOP_CLUBS, default 50, ranked by
how many sellers they have in the last export). Each of the top 50 gets fresh
shop links about every two weeks. To cover more, raise those two numbers and
the SerpApi plan together.

What it does NOT trust from SerpApi:
- `extracted_total` can already have a discount taken off, so the total we
  show is price + stated shipping, like every other row on the site.
- The store's listing can be a different item (an SM11 on the SM10 card, a
  two-wedge set, a left-handed junior wedge). Every row goes through the
  normal matcher by its own title, so it lands on the club it really is.
- Tracking parameters (srsltid, utm_*, gclid...) are stripped from links.

Needs SERPAPI_KEY. Serper stays the main price source; this only adds rows.

    python -m app.ingest --probe stores
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from .. import config
from .base import Adapter, AdapterError, RawOffer

log = logging.getLogger(__name__)

URL = "https://serpapi.com/search.json"

_TRACKING = {"srsltid", "gclid", "gad_source", "gbraid", "wbraid", "dclid",
             "fbclid", "msclkid", "mc_cid", "mc_eid", "_gl"}


def clean_link(url: str | None) -> str | None:
    """Drop tracking parameters; keep the ones that pick the product."""
    if not url:
        return None
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in _TRACKING and not k.lower().startswith("utm_")]
    return urlunparse(parts._replace(query=urlencode(query), fragment=""))


def is_google(url: str | None) -> bool:
    host = (urlparse(url or "").netloc or "").lower()
    return host == "google.com" or host.endswith(".google.com")


def top_clubs(prices_path, limit: int) -> list[str]:
    """Club names from the last export, most sellers first. Golf balls are
    left out: they are not what people come here to compare."""
    try:
        data = json.loads(prices_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    clubs = [c for c in data.get("clubs") or [] if c.get("type") != "golf_balls"]
    clubs.sort(key=lambda c: (-(c.get("sellers") or 0), c.get("name") or ""))
    return [c["name"] for c in clubs[:limit] if c.get("name")]


def todays_slice(names: list[str], per_day: int, today: dt.date) -> list[str]:
    """A different few clubs each day, cycling through the whole list."""
    if not names or per_day <= 0:
        return []
    start = (today.toordinal() * per_day) % len(names)
    return [names[(start + i) % len(names)] for i in range(min(per_day, len(names)))]


def store_offers(payload: dict) -> list[dict]:
    """Store rows from an immersive-product response, cleaned and deduped."""
    best: dict[tuple, dict] = {}
    for s in (payload.get("product_results") or {}).get("stores") or []:
        link = clean_link(s.get("link"))
        price = s.get("extracted_price")
        name = (s.get("name") or "").strip()
        title = (s.get("title") or "").strip()
        if not (link and name and title) or is_google(link):
            continue
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        ship = s.get("shipping_extracted")
        row = {"store": name, "title": title, "price": round(float(price), 2),
               "shipping": round(float(ship), 2) if isinstance(ship, (int, float)) and ship >= 0 else None,
               "link": link}
        key = (name.lower(), link)
        if key not in best or row["price"] < best[key]["price"]:
            best[key] = row
    return list(best.values())


class StoresAdapter(Adapter):
    id = "stores"
    name = "Store links (SerpApi store panel)"

    def is_configured(self) -> bool:
        return bool(config.SERPAPI_KEY) and config.STORE_LOOKUPS_PER_DAY > 0

    def fetch(self, query: str | None = None, limit: int = 5000) -> list[RawOffer]:
        if not self.is_configured():
            raise AdapterError("Store links need SERPAPI_KEY and GOLF_STORE_LOOKUPS_PER_DAY > 0.")
        if query:
            names = [query]
        else:
            ranked = top_clubs(config.BASE_DIR / "site" / "prices.json", config.STORE_TOP_CLUBS)
            names = todays_slice(ranked, config.STORE_LOOKUPS_PER_DAY, dt.date.today())
        if not names:
            log.info("stores: no clubs to look up (no previous export yet?)")
            return []

        offers: list[RawOffer] = []
        searches = 0
        with httpx.Client(timeout=config.HTTP_TIMEOUT) as client:
            for name in names:
                try:
                    r = client.get(URL, params={"engine": "google_shopping", "q": name,
                                                "gl": config.SHOPPING_COUNTRY, "hl": "en",
                                                "api_key": config.SERPAPI_KEY})
                    searches += 1
                    self._raise_for(r)
                    token = next((row.get("immersive_product_page_token")
                                  for row in r.json().get("shopping_results") or []
                                  if row.get("immersive_product_page_token")), None)
                    if not token:
                        log.info("stores: %r has no store panel", name)
                        continue
                    r2 = client.get(URL, params={"engine": "google_immersive_product",
                                                 "page_token": token, "more_stores": "true",
                                                 "api_key": config.SERPAPI_KEY})
                    searches += 1
                    self._raise_for(r2)
                except httpx.HTTPError as exc:
                    log.warning("stores: lookup for %r failed: %s", name, exc)
                    continue
                for row in store_offers(r2.json()):
                    offers.append(self.to_offer(row))
        log.info("stores: %d direct-link offers for %d clubs (%d SerpApi searches)",
                 len(offers), len(names), searches)
        return offers[:limit]

    @staticmethod
    def _raise_for(r: httpx.Response) -> None:
        if r.status_code in (401, 403):
            raise AdapterError(
                f"SerpApi refused the request (HTTP {r.status_code}): usually the monthly "
                f"searches are used up or the key is wrong. {r.text[:200]!r}")
        if r.status_code == 429:
            raise AdapterError("SerpApi rate limit or monthly quota reached; skipping today.")
        r.raise_for_status()

    def to_offer(self, row: dict) -> RawOffer:
        return RawOffer(
            source=self.id,
            retailer=row["store"],
            external_id="store:" + hashlib.sha256(
                f"{row['store']}|{row['link']}".encode()).hexdigest()[:24],
            # The store's own title, so the matcher files it as what it is.
            title=row["title"],
            price=row["price"],
            currency=config.SHOPPING_CURRENCY,
            url=row["link"],
            shipping=row["shipping"],
            availability="in_stock",
            # A plain shop link earns nothing until an affiliate network wraps it.
            commission_rate=None,
        )
