"""
Tests for the eBay adapter. No keys needed: items are shaped the way the
Browse API documents item_summary/search.

The two that matter most: a used club must never be recorded as new, and only
a tracked affiliate link may be marked as earning.

    python tests/test_ebay.py
    pytest tests/
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402
from app.adapters.ebay import (  # noqa: E402
    EbayAdapter, buy_price, condition_text, shipping_cost,
)
from app.matching import extract_condition  # noqa: E402


def _item(**kw):
    base = {
        "itemId": "v1|123|0",
        "title": "TaylorMade Qi10 Driver 10.5 Stiff RH",
        "price": {"value": "189.99", "currency": "USD"},
        "buyingOptions": ["FIXED_PRICE"],
        "condition": "Pre-owned",
        "conditionId": "3000",
        "itemWebUrl": "https://www.ebay.com/itm/123",
        "seller": {"username": "golfshop1"},
        "shippingOptions": [{"shippingCostType": "FIXED",
                             "shippingCost": {"value": "12.50", "currency": "USD"}}],
        "image": {"imageUrl": "https://i.ebayimg.com/x.jpg"},
    }
    base.update(kw)
    return base


def test_used_listing_is_read_as_used():
    o = EbayAdapter().to_offer(_item())
    assert extract_condition(o.title, o.condition) == "used"


def test_every_non_new_condition_reads_as_not_new():
    for cid, cond in [("2750", "Like New"), ("3000", "Used"), ("4000", "Very Good"),
                      ("5000", "Good"), ("6000", "Acceptable"), ("3000", "Pre-owned")]:
        text = condition_text({"conditionId": cid, "condition": cond})
        assert extract_condition("Ping G440 Driver", text) != "new", (cid, cond, text)


def test_new_listing_is_new():
    text = condition_text({"conditionId": "1000", "condition": "New"})
    assert extract_condition("Ping G440 Driver", text) == "new"


def test_new_other_is_open_box_not_new():
    text = condition_text({"conditionId": "1500", "condition": "New other (see details)"})
    assert extract_condition("Ping G440 Driver", text) == "open_box"


def test_bid_only_auction_has_no_price():
    assert buy_price(_item(buyingOptions=["AUCTION"])) is None


def test_auction_with_buy_it_now_keeps_the_fixed_price():
    assert buy_price(_item(buyingOptions=["AUCTION", "FIXED_PRICE"])) == 189.99


def test_calculated_shipping_is_unknown_not_free():
    item = _item(shippingOptions=[{"shippingCostType": "CALCULATED"}])
    assert shipping_cost(item) is None


def test_free_shipping_is_zero():
    item = _item(shippingOptions=[{"shippingCostType": "FIXED",
                                   "shippingCost": {"value": "0.00"}}])
    assert shipping_cost(item) == 0.0


def test_plain_link_does_not_earn():
    o = EbayAdapter().to_offer(_item())
    assert o.commission_rate is None
    assert o.url == "https://www.ebay.com/itm/123"


def test_affiliate_link_is_used_and_earns():
    o = EbayAdapter().to_offer(_item(itemAffiliateWebUrl="https://www.ebay.com/itm/123?mkcid=1&campid=555"))
    assert "campid=555" in o.url
    assert o.commission_rate == config.EBAY_DEFAULT_RATE


def test_each_seller_is_its_own_retailer():
    o = EbayAdapter().to_offer(_item())
    assert o.retailer == "eBay · golfshop1"


def test_no_rating_is_invented():
    o = EbayAdapter().to_offer(_item())
    assert o.rating is None and o.rating_count is None


def test_listing_without_price_is_dropped():
    assert EbayAdapter().to_offer(_item(price={})) is None


def test_ball_lines_are_skipped():
    qs = EbayAdapter().seed_queries()
    assert qs and not any("ball" in q.lower() for q in qs)


def test_campaign_header_carries_campaign_and_sub_id(monkeypatch=None):
    a = EbayAdapter()
    a._token, a._token_expires = "t", 1e12
    old = config.EBAY_CAMPAIGN_ID
    config.EBAY_CAMPAIGN_ID = "5338000000"
    try:
        h = a.headers(None)
    finally:
        config.EBAY_CAMPAIGN_ID = old
    assert "affiliateCampaignId=5338000000" in h["X-EBAY-C-ENDUSERCTX"]
    assert f"affiliateReferenceId={config.SUB_ID}" in h["X-EBAY-C-ENDUSERCTX"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for n, f in tests:
        try:
            f()
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {n}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
