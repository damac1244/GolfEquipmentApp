"""
Exchange rates for showing prices in the visitor's own currency.

Every price on the site is in US dollars, from US sellers. The site converts
them for display only, so a visitor in Toronto sees "≈ CA$962" next to what
the seller actually charges. The rates come from the European Central Bank's
daily reference rates, served free and without a key by Frankfurter
(https://frankfurter.dev). One request a day, during the refresh.

If the request fails, the previous day's rates are reused for up to a week,
and after that the site simply shows US dollars. A failed rate fetch never
stops the price refresh.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import httpx

FX_URL = "https://api.frankfurter.dev/v1/latest"
MAX_AGE_DAYS = 7


def fetch_rates(base: str = "USD", timeout: float = 20.0) -> dict:
    """Today's rates as {"base", "date", "source", "rates": {code: per-1-base}}."""
    resp = httpx.get(FX_URL, params={"base": base}, timeout=timeout)
    resp.raise_for_status()
    return clean(resp.json(), base)


def clean(raw: dict, base: str) -> dict:
    """Keep only sane, positive rates. Raises ValueError on a malformed reply."""
    if not isinstance(raw, dict) or not isinstance(raw.get("rates"), dict):
        raise ValueError("no rates in the response")
    if str(raw.get("base", "")).upper() != base.upper():
        raise ValueError(f"asked for base {base}, got {raw.get('base')}")
    rates = {}
    for code, value in raw["rates"].items():
        if (isinstance(code, str) and len(code) == 3 and code.isalpha()
                and isinstance(value, (int, float)) and value > 0):
            rates[code.upper()] = round(float(value), 6)
    if not rates:
        raise ValueError("every rate was missing or invalid")
    return {
        "base": base.upper(),
        "date": str(raw.get("date") or date.today().isoformat()),
        "source": "European Central Bank reference rates via frankfurter.dev",
        "rates": dict(sorted(rates.items())),
    }


def still_fresh(fx: dict | None, base: str, today: date | None = None) -> bool:
    """True when yesterday's rates are good enough to reuse."""
    if not fx or fx.get("base") != base or not fx.get("rates"):
        return False
    try:
        published = datetime.strptime(fx["date"], "%Y-%m-%d").date()
    except (KeyError, TypeError, ValueError):
        return False
    today = today or datetime.now(timezone.utc).date()
    return (today - published).days <= MAX_AGE_DAYS


def rates_for(base: str, previous: dict | None = None, fetch=fetch_rates) -> tuple[dict | None, str]:
    """
    Rates to publish, and one line saying where they came from.
    Never raises: the refresh must not fail because of exchange rates.
    """
    try:
        return fetch(base), "fetched"
    except Exception as exc:  # network, HTTP error, bad JSON: all the same here
        reason = f"{type(exc).__name__}: {exc}"
    if still_fresh(previous, base):
        return previous, f"fetch failed ({reason}); reusing rates from {previous['date']}"
    return None, f"fetch failed ({reason}); no recent rates, site shows {base} only"
