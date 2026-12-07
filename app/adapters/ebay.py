"""
eBay adapter: used and new clubs, with links that can earn.

Why this source: the shopping-search adapter returns Google Shopping URLs
only, so nothing on the site earns, and it sees almost no used stock (about
0.3% of listings). eBay is where most used clubs are listed, and its Browse
API hands back `itemAffiliateWebUrl` -- the listing's own page with your
eBay Partner Network (EPN) tracking already on it.

What you need (all free):

    EBAY_CLIENT_ID       production App ID     (developer.ebay.com -> keysets)
    EBAY_CLIENT_SECRET   production Cert ID
    EBAY_CAMPAIGN_ID     EPN campaign id       (partnernetwork.ebay.com -> campaigns)

Without EBAY_CAMPAIGN_ID the adapter still runs, but eBay returns plain
listing links and every row is recorded as earning nothing -- honest, just
unpaid.

Decisions worth knowing:

- FIXED PRICE ONLY. An auction's current bid is not a price anyone can pay,
  and putting a $40 bid with six days left at the top of the table would be a
  lie. Auctions with a Buy It Now price are kept, at that price.
- SHIPPING. eBay states a fixed cost, free, or "calculated" (depends on the
  buyer's address). Calculated is recorded as None -- unknown -- never 0.
- SELLER. Each eBay seller is a separate retailer ("eBay · seller"), so ten
  listings from ten sellers count as ten sellers, as they do today.
- NO RATINGS. eBay gives feedback percentages, not star ratings; converting
  one into the other would be inventing data, so rating stays empty.
- Queries reuse data/seed_queries.txt (the catalogue), skipping golf-ball
  lines: used balls are a different market and eBay files them elsewhere.

Calls: one per seed line per run, about 150 a day, well inside eBay's default
Browse allowance (5,000 a day).

    python -m app.ingest --probe ebay      # see what comes back, writes nothing
"""

from __future__ import annotations

import base64
import logging
import time

import httpx

from .. import config
from .base import Adapter, AdapterError, RawOffer

log = logging.getLogger(__name__)

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
SCOPE = "https://api.ebay.com/oauth/api_scope"


def to_float(v) -> float | None:
    try:
        f = round(float(v), 2)
    except (TypeError, ValueError):
        return None
    return f


def shipping_cost(item: dict) -> float | None:
    """Cheapest stated shipping option. None when eBay can't say without an
    address (CALCULATED) or gives no options at all."""
    costs = []
    for opt in item.get("shippingOptions") or []:
        if (opt.get("shippingCostType") or "").upper() == "CALCULATED":
            continue
        cost = to_float((opt.get("shippingCost") or {}).get("value"))
        if cost is not None and cost >= 0:
            costs.append(cost)
    return min(costs) if costs else None


def buy_price(item: dict) -> float | None:
    """The price a buyer can pay now, or None for a bid-only auction."""
    options = {o.upper() for o in item.get("buyingOptions") or []}
    if options and "FIXED_PRICE" not in options:
        return None
    price = to_float((item.get("price") or {}).get("value"))
    return price if price and price > 0 else None


def condition_text(item: dict) -> str:
    """eBay's own condition wording, mapped so the matcher reads it right.

    The matcher defaults to "new" when it finds no used marker, so every
    non-new eBay condition must carry the word "used" (or refurbished), or a
    worn club would be listed as new -- the one error that matters most.
    """
    cond = (item.get("condition") or "").strip()
    cid = str(item.get("conditionId") or "")
    if cid == "1000" or cond.lower() == "new":
        return "New"
    if cid in {"1500", "1750"} or cond.lower().startswith("new"):
        # "New other" / "New with defects": unused but not boxed retail stock.
        return "Open box"
    if cid in {"2000", "2010", "2020", "2030", "2500"} or "refurb" in cond.lower():
        return f"Refurbished {cond}".strip()
    return f"Used {cond}".strip() if "used" not in cond.lower() else cond


class EbayAdapter(Adapter):
    id = "ebay"
    name = "eBay (Browse API)"

    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expires = 0.0

    def is_configured(self) -> bool:
        return bool(config.EBAY_CLIENT_ID and config.EBAY_CLIENT_SECRET)

    # -- auth ---------------------------------------------------------------

    def token(self, client: httpx.Client) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        basic = base64.b64encode(
            f"{config.EBAY_CLIENT_ID}:{config.EBAY_CLIENT_SECRET}".encode()
        ).decode()
        r = client.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": SCOPE},
        )
        if r.status_code in (400, 401):
            raise AdapterError(
                f"eBay refused the keys (HTTP {r.status_code}). Check EBAY_CLIENT_ID "
                "and EBAY_CLIENT_SECRET are the PRODUCTION keyset, not sandbox. "
                f"Response: {r.text[:200]!r}"
            )
        r.raise_for_status()
        body = r.json()
        self._token = body["access_token"]
        self._token_expires = time.time() + float(body.get("expires_in", 7200))
        return self._token

    def headers(self, client: httpx.Client) -> dict:
        h = {
            "Authorization": f"Bearer {self.token(client)}",
            "X-EBAY-C-MARKETPLACE-ID": config.EBAY_MARKETPLACE,
        }
        ctx = [f"contextualLocation=country%3D{config.EBAY_COUNTRY}"]
        if config.EBAY_CAMPAIGN_ID:
            ctx.append(f"affiliateCampaignId={config.EBAY_CAMPAIGN_ID}")
            ctx.append(f"affiliateReferenceId={config.SUB_ID}")
        h["X-EBAY-C-ENDUSERCTX"] = ",".join(ctx)
        return h

    # -- fetch --------------------------------------------------------------

    def seed_queries(self) -> list[str]:
        path = config.DATA_DIR / "seed_queries.txt"
        if not path.exists():
            raise AdapterError(f"{path} not found -- it lists the clubs to price.")
        out = []
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "ball" not in line.lower():
                out.append(line)
        return out

    def search(self, client: httpx.Client, query: str) -> list[dict]:
        params = {
            "q": query,
            "limit": str(config.EBAY_PER_QUERY),
            "filter": ",".join([
                "buyingOptions:{FIXED_PRICE}",
                f"priceCurrency:{config.EBAY_CURRENCY}",
                f"deliveryCountry:{config.EBAY_COUNTRY}",
            ]),
        }
        if config.EBAY_CATEGORY_IDS:
            params["category_ids"] = config.EBAY_CATEGORY_IDS
        r = client.get(SEARCH_URL, params=params, headers=self.headers(client))
        if r.status_code == 403:
            raise AdapterError(
                "eBay answered 403: this keyset is not allowed to use the Browse "
                "API in production yet. Finish the eBay Partner Network Buy API "
                f"application, then retry. Response: {r.text[:200]!r}"
            )
        r.raise_for_status()
        return r.json().get("itemSummaries") or []

    def fetch(self, query: str | None = None, limit: int = 5000) -> list[RawOffer]:
        if not self.is_configured():
            raise AdapterError("eBay not configured. Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET.")
        queries = [query] if query else self.seed_queries()
        offers: list[RawOffer] = []
        seen: set[str] = set()
        ran = 0
        with httpx.Client(timeout=config.HTTP_TIMEOUT) as client:
            for q in queries:
                ran += 1
                try:
                    items = self.search(client, q)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 429:
                        log.warning("ebay rate limited after %d queries; stopping early.", ran)
                        break
                    log.warning("ebay query %r failed: %s", q, exc)
                    continue
                except httpx.HTTPError as exc:
                    log.warning("ebay query %r failed: %s", q, exc)
                    continue
                for item in items:
                    offer = self.to_offer(item)
                    if offer and offer.is_sellable() and offer.external_id not in seen:
                        seen.add(offer.external_id)
                        offers.append(offer)
        earning = sum(1 for o in offers if o.commission_rate)
        log.info("ebay: %d offers from %d queries (%d with affiliate links)",
                 len(offers), ran, earning)
        if offers and config.EBAY_CAMPAIGN_ID and not earning:
            log.warning("ebay: EBAY_CAMPAIGN_ID is set but no affiliate links came "
                        "back. Check the campaign id in the EPN dashboard.")
        return offers[:limit]

    def to_offer(self, item: dict) -> RawOffer | None:
        title = (item.get("title") or "").strip()
        price = buy_price(item)
        item_id = item.get("itemId")
        aff_url = item.get("itemAffiliateWebUrl")
        url = aff_url or item.get("itemWebUrl")
        if not (title and price and item_id and url):
            return None
        seller = ((item.get("seller") or {}).get("username") or "").strip()
        cond = condition_text(item)
        return RawOffer(
            source=self.id,
            retailer=f"eBay · {seller}" if seller else "eBay",
            external_id=f"ebay:{item_id}",
            # The condition goes into the matcher through `condition`, but it
            # is also kept out of the title so grading stays the seller's words.
            title=title,
            price=price,
            currency=(item.get("price") or {}).get("currency") or config.EBAY_CURRENCY,
            url=url,
            shipping=shipping_cost(item),
            condition=cond,
            image_url=(item.get("image") or {}).get("imageUrl"),
            availability="in_stock",
            # Only a tracked link earns. A plain itemWebUrl pays nothing.
            commission_rate=config.EBAY_DEFAULT_RATE if aff_url else None,
        )
