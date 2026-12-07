"""
Free test: can we link to the seller's own page instead of Google Shopping?

Today every offer on the site links to a google.com Shopping page, because
that is the only link Serper returns. SerpApi can open Google's "compare
stores" panel for a product (its Immersive Product API), which lists each
store with its OWN link, price and shipping. This script tries that on a few
clubs and prints what comes back. It writes nothing to the site or database.

Cost: 1 SerpApi search per seed query plus 1 per product looked up.
The defaults (2 queries x 4 products = 10 searches) fit easily in SerpApi's
free plan (250 searches a month).

    Put the key in a file called .env in the project folder:
        SERPAPI_KEY=your-key
    (or set it in the terminal), then:
    python scripts/check_direct_links.py
    python scripts/check_direct_links.py "Titleist drivers" --products 5

Output: a table per product, and direct-links-sample.json with the raw store
rows, so we can build the real adapter against fields we have actually seen.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

try:  # lets the key live in a .env file next to this project (already git-ignored)
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ModuleNotFoundError:  # pragma: no cover
    pass

URL = "https://serpapi.com/search.json"
DEFAULT_QUERIES = ["TaylorMade drivers", "Titleist Vokey wedges"]


def host(url: str | None) -> str:
    try:
        return urlparse(url or "").netloc.lower()
    except ValueError:
        return ""


def is_google(url: str | None) -> bool:
    h = host(url)
    return h == "google.com" or h.endswith(".google.com")


def shopping_tokens(payload: dict, limit: int) -> list[dict]:
    """Products from a google_shopping response that can be opened."""
    rows = []
    for key in ("shopping_results", "categorized_shopping_results", "inline_shopping_results"):
        for r in payload.get(key) or []:
            token = r.get("immersive_product_page_token")
            if token:
                rows.append({"title": r.get("title"), "source": r.get("source"),
                             "price": r.get("extracted_price"), "token": token,
                             "google_link": r.get("product_link") or r.get("link")})
    return rows[:limit]


def store_rows(payload: dict) -> list[dict]:
    """Each store from an immersive-product response, in our terms."""
    out = []
    for s in (payload.get("product_results") or {}).get("stores") or []:
        link = s.get("link")
        price = s.get("extracted_price")
        ship = s.get("shipping_extracted")
        total = s.get("extracted_total")
        out.append({
            "store": s.get("name"),
            "title": s.get("title"),
            "price": price,
            # None = not stated. Never assume free.
            "shipping": ship,
            "total": total if total is not None else (
                round(price + ship, 2) if price is not None and ship is not None else None),
            "link": link,
            "direct": bool(link) and not is_google(link),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("queries", nargs="*", help="seed queries to try")
    ap.add_argument("--products", type=int, default=4, help="products per query")
    ap.add_argument("--country", default="us")
    args = ap.parse_args()

    key = os.getenv("SERPAPI_KEY")
    if not key:
        print("SERPAPI_KEY is not set. Get a free key at serpapi.com and add this line\n"
              "to a file called .env in the project folder:\n"
              "  SERPAPI_KEY=your-key")
        return 2

    queries = args.queries or DEFAULT_QUERIES
    sample, searches = [], 0
    direct = total_stores = 0
    with httpx.Client(timeout=40) as client:
        for q in queries:
            r = client.get(URL, params={"engine": "google_shopping", "q": q,
                                        "gl": args.country, "hl": "en", "api_key": key})
            searches += 1
            if r.status_code != 200:
                print(f"google_shopping failed for {q!r}: HTTP {r.status_code} {r.text[:200]}")
                continue
            products = shopping_tokens(r.json(), args.products)
            if not products:
                print(f"{q!r}: no products with a store panel came back.")
            for p in products:
                r2 = client.get(URL, params={"engine": "google_immersive_product",
                                             "page_token": p["token"], "more_stores": "true",
                                             "api_key": key})
                searches += 1
                if r2.status_code != 200:
                    print(f"  store panel failed for {p['title']!r}: HTTP {r2.status_code}")
                    continue
                stores = store_rows(r2.json())
                sample.append({"query": q, "product": p["title"],
                               "google_link": p["google_link"], "stores": stores})
                total_stores += len(stores)
                direct += sum(1 for s in stores if s["direct"])
                print(f"\n{p['title']}")
                print(f"  today's link: {host(p['google_link']) or '-'} (Google)")
                for s in stores:
                    tot = f"${s['total']:,.2f}" if s["total"] is not None else "total ?"
                    ship = ("free" if s["shipping"] == 0 else
                            f"+${s['shipping']:,.2f}" if s["shipping"] is not None else "ship ?")
                    mark = "direct" if s["direct"] else "GOOGLE"
                    print(f"  {(s['store'] or '?')[:28]:<28} {tot:>11}  {ship:<10} {mark}  {host(s['link'])}")

    Path("direct-links-sample.json").write_text(json.dumps(sample, indent=2))
    print(f"\n{searches} SerpApi searches used. {direct} of {total_stores} store links "
          "go straight to the seller. Raw rows saved to direct-links-sample.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
