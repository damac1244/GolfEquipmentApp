"""Offline tests for scripts/check_direct_links.py, using response shapes from
SerpApi's Google Shopping and Immersive Product documentation."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from check_direct_links import is_google, shopping_tokens, store_rows  # noqa: E402


def test_only_products_with_a_store_panel_are_kept():
    payload = {"shopping_results": [
        {"title": "Qi35 Driver", "immersive_product_page_token": "abc",
         "product_link": "https://www.google.com/shopping/product/1", "extracted_price": 599.0},
        {"title": "No panel", "product_link": "https://www.google.com/shopping/product/2"},
    ]}
    rows = shopping_tokens(payload, 10)
    assert [r["title"] for r in rows] == ["Qi35 Driver"]
    assert rows[0]["token"] == "abc"


def test_limit_is_respected():
    payload = {"shopping_results": [{"title": str(i), "immersive_product_page_token": str(i)}
                                    for i in range(9)]}
    assert len(shopping_tokens(payload, 4)) == 4


def test_store_rows_use_the_sellers_own_link_and_total():
    payload = {"product_results": {"stores": [
        {"name": "PGA TOUR Superstore", "link": "https://www.pgatoursuperstore.com/qi35.html",
         "extracted_price": 599.99, "shipping_extracted": 0, "extracted_total": 599.99},
        {"name": "Somebody", "link": "https://www.google.com/aclk?x=1",
         "extracted_price": 550.0},
    ]}}
    a, b = store_rows(payload)
    assert a["direct"] and a["total"] == 599.99 and a["shipping"] == 0
    assert not b["direct"]
    # Unknown shipping stays unknown, so no total is invented.
    assert b["shipping"] is None and b["total"] is None


def test_total_is_worked_out_when_only_price_and_shipping_are_given():
    payload = {"product_results": {"stores": [
        {"name": "X", "link": "https://x.com/p", "extracted_price": 100.0, "shipping_extracted": 9.99}]}}
    assert store_rows(payload)[0]["total"] == 109.99


def test_google_hosts():
    assert is_google("https://www.google.com/shopping/product/1")
    assert is_google("https://google.com/x")
    assert not is_google("https://www.2ndswing.com/x")
    assert not is_google("https://notgoogle.com/x")
    assert not is_google(None)
