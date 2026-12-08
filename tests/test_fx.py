"""Exchange rates for showing prices in the visitor's currency (app/fx.py)."""
from datetime import date

import pytest

from app import fx

RAW = {"amount": 1.0, "base": "USD", "date": "2026-12-04",
       "rates": {"CAD": 1.3871, "EUR": 0.8602, "GBP": 0.7511, "JPY": 155.2}}


def test_clean_keeps_good_rates_sorted():
    out = fx.clean(RAW, "USD")
    assert out["base"] == "USD"
    assert out["date"] == "2026-12-04"
    assert list(out["rates"]) == ["CAD", "EUR", "GBP", "JPY"]
    assert out["rates"]["CAD"] == pytest.approx(1.3871)


def test_clean_drops_junk_values():
    raw = dict(RAW, rates={"CAD": 1.38, "BAD": 0, "XYZ": -1, "EURO": 0.9,
                           "GBP": "0.75", "JPY": None})
    assert fx.clean(raw, "USD")["rates"] == {"CAD": 1.38}


@pytest.mark.parametrize("raw", [
    {}, {"base": "USD"}, {"base": "USD", "rates": {}},
    {"base": "EUR", "rates": {"CAD": 1.5}},       # wrong base
    {"base": "USD", "rates": {"CAD": 0}},          # nothing usable
])
def test_clean_rejects_malformed(raw):
    with pytest.raises(ValueError):
        fx.clean(raw, "USD")


def test_still_fresh_window():
    prev = fx.clean(RAW, "USD")
    assert fx.still_fresh(prev, "USD", today=date(2026, 12, 11))
    assert not fx.still_fresh(prev, "USD", today=date(2026, 12, 12))
    assert not fx.still_fresh(prev, "CAD", today=date(2026, 12, 5))
    assert not fx.still_fresh(None, "USD")
    assert not fx.still_fresh({"base": "USD", "rates": {"CAD": 1}, "date": "soon"}, "USD")


def test_rates_for_uses_fetch_when_it_works():
    rates, note = fx.rates_for("USD", None, fetch=lambda base: fx.clean(RAW, base))
    assert note == "fetched" and rates["rates"]["GBP"] == pytest.approx(0.7511)


def test_rates_for_falls_back_to_recent_previous(monkeypatch):
    def boom(base):
        raise OSError("network down")
    prev = fx.clean(dict(RAW, date=date.today().isoformat()), "USD")
    rates, note = fx.rates_for("USD", prev, fetch=boom)
    assert rates is prev and "reusing" in note


def test_rates_for_gives_up_quietly_when_nothing_recent():
    def boom(base):
        raise OSError("network down")
    stale = fx.clean(dict(RAW, date="2020-01-02"), "USD")
    rates, note = fx.rates_for("USD", stale, fetch=boom)
    assert rates is None and "shows USD only" in note
