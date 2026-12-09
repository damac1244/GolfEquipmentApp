"""The small price file the price-alert service reads, and the alert box."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def club(cid, name, totals):
    return {
        "id": cid, "name": name, "type": "driver", "currency": "USD",
        "sellers": len(totals), "image": None,
        "variants": [{"id": 1, "offers": [
            {"retailer": f"Shop {i}", "condition": "new", "price": t, "shipping": 0,
             "total": t, "currency": "USD", "url": "https://example.com", "seen": None}
            for i, t in enumerate(totals)]}],
    }


def build(tmp_path, clubs):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({
        "generated_at": "2026-12-09T11:40:00+00:00", "clubs": clubs,
        "fx": {"base": "USD", "date": "2026-12-08", "rates": {"CAD": 1.42}},
    }))
    out = tmp_path / "site"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_pages.py"),
                    "--prices", str(prices), "--out", str(out)], check=True,
                   capture_output=True)
    return out


def test_feed_lists_each_club_by_slug_with_its_best_price(tmp_path):
    out = build(tmp_path, [club("c1", "Acme Driver", [399.99, 349.5]),
                           club("c2", "Other Driver", [200, 210])])
    feed = json.loads((out / "clubs" / "alerts-feed.json").read_text())
    assert feed["generated_at"] == "2026-12-09T11:40:00+00:00"
    assert feed["rates"] == {"CAD": 1.42}
    assert feed["clubs"]["acme-driver"] == ["acme-driver", "Acme Driver", 349.5]
    assert feed["clubs"]["other-driver"][2] == 200


def test_club_page_has_hidden_alert_box_and_script(tmp_path):
    out = build(tmp_path, [club("c1", "Acme Driver", [399.99, 349.5])])
    html = (out / "clubs" / "acme-driver.html").read_text()
    assert '<section class="alertbox" id="alertbox" hidden' in html
    assert '<script src="/alerts.js" defer></script>' in html
    assert "$349.50" in html.split('id="alertprice"')[1][:40]
    assert 'data-slug="acme-driver"' in html
