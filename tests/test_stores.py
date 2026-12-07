"""Tests for the store-panel adapter and the direct-link preference in the
export. Response shapes follow SerpApi's Immersive Product docs and the real
rows seen in the 7 Dec 2026 free test."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.adapters.stores import (  # noqa: E402
    StoresAdapter, clean_link, store_offers, todays_slice, top_clubs,
)
from app.matching import parse  # noqa: E402
from export_prices import prefer_direct_links  # noqa: E402


def _panel(*stores):
    return {"product_results": {"stores": list(stores)}}


def test_tracking_parameters_are_stripped_but_product_ones_kept():
    url = "https://www.2ndswing.com/p/vokey?sku=123&srsltid=AfmB&utm_source=google&gclid=x"
    assert clean_link(url) == "https://www.2ndswing.com/p/vokey?sku=123"


def test_non_web_links_are_rejected():
    assert clean_link("javascript:alert(1)") is None
    assert clean_link(None) is None


def test_total_from_serpapi_is_not_trusted():
    # ParWest: price 399.00, SerpApi "total" 359.10 after a discount.
    rows = store_offers(_panel({"name": "ParWest Golf", "title": "Qi10 Driver",
                                "link": "https://www.parwestgolf.com/qi10",
                                "extracted_price": 399.0, "extracted_total": 359.1}))
    assert rows[0]["price"] == 399.0 and "total" not in rows[0]


def test_unknown_shipping_stays_unknown():
    rows = store_offers(_panel({"name": "A", "title": "T", "link": "https://a.com/x",
                                "extracted_price": 10.0}))
    assert rows[0]["shipping"] is None


def test_duplicate_store_rows_collapse_to_the_cheapest():
    s = {"name": "Halpenny Golf", "title": "Qi10", "link": "https://www.halpennygolf.com/q?srsltid=1"}
    rows = store_offers(_panel(dict(s, extracted_price=505.99),
                               dict(s, link="https://www.halpennygolf.com/q?srsltid=2", extracted_price=499.0)))
    assert len(rows) == 1 and rows[0]["price"] == 499.0


def test_google_links_and_bad_prices_are_dropped():
    rows = store_offers(_panel(
        {"name": "G", "title": "T", "link": "https://www.google.com/aclk?x", "extracted_price": 5.0},
        {"name": "Z", "title": "T", "link": "https://z.com/x", "extracted_price": 0},
    ))
    assert rows == []


def test_wrong_item_rows_are_filed_by_their_own_title():
    # Dallas Golf listed an SM11 on the SM10 card. The adapter keeps the
    # store's own title, so the matcher files it under the SM11.
    rows = store_offers(_panel({"name": "Dallas Golf", "title": "Titleist Vokey SM11 Wedge 56 S",
                                "link": "https://www.dallasgolf.com/sm11", "extracted_price": 199.0}))
    offer = StoresAdapter().to_offer(rows[0])
    assert "sm11" in parse(offer.title).model


def test_store_offers_earn_nothing_and_are_not_google():
    rows = store_offers(_panel({"name": "TGW", "title": "R7 Quad Mini Driver",
                                "link": "https://www.tgw.com/r7", "extracted_price": 399.99,
                                "shipping_extracted": 0}))
    o = StoresAdapter().to_offer(rows[0])
    assert o.commission_rate is None and o.shipping == 0.0 and o.url == "https://www.tgw.com/r7"


def test_rotation_covers_every_club_and_stays_in_budget():
    names = [f"club {i}" for i in range(50)]
    seen = set()
    day = dt.date(2026, 12, 7)
    for i in range(13):
        today = todays_slice(names, 4, day + dt.timedelta(days=i))
        assert len(today) == 4
        seen.update(today)
    assert seen == set(names)


def test_top_clubs_skip_balls_and_rank_by_sellers(tmp_path=None):
    import tempfile
    d = Path(tempfile.mkdtemp())
    p = d / "prices.json"
    p.write_text(json.dumps({"clubs": [
        {"name": "Pro V1", "type": "golf_balls", "sellers": 30},
        {"name": "Qi10 Driver", "type": "driver", "sellers": 14},
        {"name": "SM10 Wedge", "type": "wedge", "sellers": 20},
    ]}))
    assert top_clubs(p, 5) == ["SM10 Wedge", "Qi10 Driver"]
    assert top_clubs(d / "missing.json", 5) == []


def _o(retailer, url, cond="new", total=100.0):
    return {"retailer": retailer, "url": url, "condition": cond, "total": total}


def test_direct_row_replaces_the_same_sellers_google_row():
    offers = [_o("TGW", "https://www.google.com/search?ibp=oshop"),
              _o("TGW", "https://www.tgw.com/r7"),
              _o("Golf Galaxy", "https://www.google.com/search?ibp=oshop")]
    kept = prefer_direct_links(offers)
    assert [o["url"] for o in kept] == ["https://www.tgw.com/r7",
                                        "https://www.google.com/search?ibp=oshop"]


def test_a_used_direct_row_does_not_hide_a_new_google_row():
    offers = [_o("2nd Swing Golf", "https://www.google.com/s", cond="new"),
              _o("2nd Swing Golf", "https://www.2ndswing.com/x", cond="used")]
    assert len(prefer_direct_links(offers)) == 2
