"""
The model reference list: which clubs exist, and when they came out.

Seller titles almost never say the year ("Ping G430 Max Driver"), so the site
could not sort or filter by it. This module reads data/club_models.csv, a
hand-kept list of the modern models, and answers two questions:

  * What family and release year is this club?   -> identify()
  * Which modern models is the site missing?     -> scripts/catalogue_gaps.py

It also tidies the model names shown on the site (clean_model), because the
matcher leaves shaft makers, weights and stock numbers in some of them, and
spots clubs made for women or juniors from the seller titles (audience).

None of this changes how listings are matched into products: it only labels
and groups what the matcher already produced, so price history is untouched.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "club_models.csv"

# The CSV's types, mapped onto the matcher's club types.
TYPE_MAP = {
    "driver": {"driver"},
    "fairway": {"fairway_wood"},
    "hybrid": {"hybrid"},
    "irons": {"iron_set", "single_iron"},
    "wedge": {"wedge"},
    "putter": {"putter"},
}

# Sub-brands are matched as their parent, because sellers file them either way:
# "Titleist Vokey SM10" and "Vokey SM10" are the same wedge.
BRAND_GROUP = {
    "vokey": "titleist", "scotty cameron": "titleist", "titleist": "titleist",
    "odyssey": "callaway", "toulon": "callaway", "callaway": "callaway",
}


def brand_group(brand: str | None) -> str:
    b = (brand or "").strip().lower()
    return BRAND_GROUP.get(b, b)


def compact(text: str) -> str:
    """'JPX 925 Hot Metal' -> 'jpx925hotmetal'. '+' is kept: ZXi5+ is its own iron."""
    return re.sub(r"[^a-z0-9+]", "", (text or "").lower())


@dataclass(frozen=True)
class RefModel:
    brand: str
    types: frozenset[str]   # matcher club types
    model: str
    year: int
    patterns: tuple[str, ...]   # compacted
    audience: str | None        # "women", "junior" or None


@lru_cache(maxsize=4)
def load(path: str | None = None) -> tuple[RefModel, ...]:
    rows: list[RefModel] = []
    with open(path or CSV_PATH, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    for row in csv.DictReader(lines):
        types: set[str] = set()
        for t in (row.get("types") or "").split("+"):
            types |= TYPE_MAP.get(t.strip().lower(), set())
        if not types or not (row.get("year") or "").strip().isdigit():
            continue
        brand = row["brand"].strip()
        model = row["model"].strip()
        raw = (row.get("match") or "").strip()
        pats = raw.split("|") if raw else [model]
        patterns = tuple(p for p in (compact(x) for x in pats) if p)
        rows.append(RefModel(brand, frozenset(types), model, int(row["year"]),
                             patterns, (row.get("for") or "").strip().lower() or None))
    return tuple(rows)


def _starts(model: str) -> list[str]:
    """The compacted model from each word onwards: 'apex mb 24' ->
    ['apexmb24', 'mb24', '24']. A pattern must begin at a word, so 'gt2' never
    matches inside 'tgt2' and 'phantom' still finds '21 phantom 5'."""
    words = (model or "").lower().split()
    return [compact(" ".join(words[i:])) for i in range(len(words))]


@dataclass
class Identity:
    family: str            # "G430", "Apex Pro 21"
    year: int | None       # one year when it is certain
    years: list[int]       # every year it could be, oldest first
    audience: str | None
    refs: tuple[RefModel, ...] = ()   # the reference lines it matched


def identify(brand: str | None, club_type: str | None, model: str | None,
             title_years: set[int] | frozenset[int] = frozenset(),
             refs: tuple[RefModel, ...] | None = None) -> Identity | None:
    """
    Find the reference model a club belongs to.

    The longest matching pattern wins, so 'stealth 2 plus' is Stealth 2 Plus
    and not Stealth. When the same name was used for several generations
    (P790 2019/2021/2023/2025), a year written in a seller title picks one;
    otherwise every possible year is returned and the year is left unknown.
    """
    refs = load() if refs is None else refs
    group = brand_group(brand)
    starts = _starts(model or "")
    if not starts or not club_type:
        return None
    # A match that starts at an earlier word wins, then the longer one: the
    # model name leads, so "limit3d pista 3d printed" is Limit3D, not 3D Printed.
    best: tuple[int, int] | None = None
    hits: list[RefModel] = []
    for ref in refs:
        if club_type not in ref.types or brand_group(ref.brand) != group:
            continue
        score = None
        for i, s in enumerate(starts):
            n = max((len(p) for p in ref.patterns if s.startswith(p)), default=0)
            if n:
                score = (-i, n)
                break
        if score is None:
            continue
        if best is None or score > best:
            best, hits = score, [ref]
        elif score == best:
            hits.append(ref)
    if not hits:
        return None
    years = sorted({r.year for r in hits})
    chosen = [y for y in years if y in title_years]
    if not chosen:
        # Autumn launches are sold as next year's model: "ZXi7 '27" is 2026's.
        chosen = [y for y in years if y + 1 in title_years]
    if len(chosen) == 1:
        years = chosen
    # Several generations under one name: show the plainest of their names.
    family = min((r.model for r in hits), key=len)
    audience = next((r.audience for r in hits if r.audience), None)
    matched = tuple(r for r in hits if r.year in years)
    return Identity(family, years[0] if len(years) == 1 else None, years, audience,
                    matched)


# --------------------------------------------------------------------------
# Name cleanup for display
# --------------------------------------------------------------------------

# Words that are about the shaft, the grip or the listing, not the club. Left
# in, "Srixon ZX5 Evenflow Riptide 60 Driver" showed as its own club beside
# "Srixon ZX5 Driver". Only used for the name on the site: matching is not
# changed, so no price history moves.
_NOISE_PHRASES = [
    "mitsubishi chemical", "mitsubishi", "kai li", "kaili", "kai'li", "tensei",
    "evenflow", "riptide", "fujikura", "ventus", "hzrdus", "project x",
    "true temper", "dynamic gold", "nippon", "n.s. pro", "ns pro", "modus",
    "kbs", "aldila", "graphite design", "tour ad", "ust mamiya", "ust",
    "recoil", "lin q", "linq", "denali", "speeder", "diamana", "reax",
    "elevate", "accra", "orochi", "superstroke", "golf pride", "lamkin",
    "std length", "standard length", "standard", "std", "condition",
    "shafts", "shaft", "major direct", "adjustable", "catalog", "option",
    "includes", "pitching wedge", "approach", "pieces", "piece", "pc", "set",
    "dot color", "flat", "upright", "black dot", "red dot", "blue dot",
    "1 degree", "degre", "s300", "s400", "x100", "r300", "amt", "mmt",
    "irons", "only",
]
_NOISE_RE = re.compile(
    r"(?<![a-z0-9])(" + "|".join(re.escape(p) for p in
                                 sorted(_NOISE_PHRASES, key=len, reverse=True))
    + r")(?![a-z0-9])")
# Shaft weights: "60g", "50g".
_WEIGHT_RE = re.compile(r"(?<![a-z0-9.])\d{2,3}\s*g(?![a-z0-9])")
# Shop stock numbers: five or more digits ("207224", "9239330").
_STOCK_RE = re.compile(r"(?<![a-z0-9])\d{5,}(?![a-z0-9])")
# A colour followed by a weight is a shaft ("blue 60", "red 60").
_SHAFT_COLOUR_RE = re.compile(r"(?<![a-z0-9])(red|blue|black|white|orange|silver)\s+\d{2}(?![a-z0-9])")


def clean_model(model: str | None, family_patterns: tuple[str, ...] = ()) -> str:
    """'zx5 evenflow riptide 60' -> 'zx5'. 'apex tcb 207224' -> 'apex tcb'."""
    text = (model or "").lower()
    text = _STOCK_RE.sub(" ", text)
    text = _SHAFT_COLOUR_RE.sub(" ", text)
    text = _WEIGHT_RE.sub(" ", text)
    cut = _NOISE_RE.search(text)
    if cut:
        # Everything after a shaft maker is the shaft's name and weight.
        head = text[:cut.start()].strip()
        if head:
            text = head
        else:
            text = _NOISE_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" -,/")
    # Never clean a name down to nothing: an odd name beats a blank one.
    return text or (model or "").strip()


# --------------------------------------------------------------------------
# Who a club is made for
# --------------------------------------------------------------------------

_WOMEN_RE = re.compile(r"\b(women'?s|womens|ladies'?|lady|female)\b", re.I)
_JUNIOR_RE = re.compile(r"\b(junior|juniors|jr\.?|kids?'?|youth|prodi\s*g)\b", re.I)


def audience(titles: list[str]) -> str | None:
    """'women' or 'junior' when the seller titles say so, else None."""
    blob = " ".join(titles or [])
    if _JUNIOR_RE.search(blob):
        return "junior"
    if _WOMEN_RE.search(blob):
        return "women"
    return None


_YEAR_RE = re.compile(r"\b(20[12]\d)\b|[‘’'`](2\d)\b")


def years_in(titles: list[str]) -> set[int]:
    """Model years written in seller titles: '2023', or "'23"."""
    out: set[int] = set()
    for t in titles or []:
        for m in _YEAR_RE.finditer(t):
            y = int(m.group(1)) if m.group(1) else 2000 + int(m.group(2))
            if 2015 <= y <= 2030:
                out.add(y)
    return out


# --------------------------------------------------------------------------
# Wedges: loft, bounce and grind
# --------------------------------------------------------------------------
#
# Wedge buyers choose by loft, bounce and grind, but most shop listings name
# none of them: the loft is picked on the seller's page. So the site shows what
# the maker sells (data/wedge_specs.csv) and, where a listing does say, that.

WEDGE_CSV = Path(__file__).resolve().parent.parent / "data" / "wedge_specs.csv"

# Bounce in degrees -> the three words buyers use.
def bounce_class(degrees: float | None) -> str | None:
    if degrees is None:
        return None
    if degrees <= 6:
        return "low"
    if degrees <= 10:
        return "mid"
    return "high"


@lru_cache(maxsize=4)
def load_wedges(path: str | None = None) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    with open(path or WEDGE_CSV, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    for row in csv.DictReader(lines):
        key = (brand_group(row["brand"]), row["family"].strip().lower())
        lo, _, hi = (row.get("lofts") or "").partition("-")
        spec = out.setdefault(key, {
            "lofts": [int(lo), int(hi or lo)] if lo.strip().isdigit() else None,
            "grinds": [],
            "note": None,
        })
        grind = (row.get("grind") or "").strip()
        if grind:
            spec["grinds"].append({
                "code": grind,
                "bounce": [b for b in (row.get("bounce") or "").split("+") if b],
                "suits": (row.get("suits") or "").strip(),
            })
        elif (row.get("suits") or "").strip():
            spec["note"] = row["suits"].strip()
    return out


def wedge_spec(brand: str | None, family: str | None) -> dict | None:
    """The maker's loft range and grinds for a wedge family, or None."""
    if not family:
        return None
    return load_wedges().get((brand_group(brand), family.strip().lower()))


# "56.10 M", "58-08M", "60/04 T": Vokey and most shops write loft.bounce then
# the grind letter. Also "M Grind", "Grind: SB", "Full Sole", "Low Bounce".
_LOFT_BOUNCE_GRIND_RE = re.compile(
    r"\b\d{2}\s*[.\-/°]\s*\d{1,2}\s*°?\s*([A-Za-z]{1,2})\b")
_GRIND_WORD_RE = re.compile(
    r"\b([A-Za-z0-9]{1,8})[\s\-]*(?:grind|sole)\b|\bgrind\s*[:\-]?\s*([A-Za-z0-9]{1,8})\b",
    re.I)


def split_wedge_grind(brand: str | None, model: str) -> tuple[str, str | None]:
    """
    'milled grind 4 tw' -> ('milled grind 4', 'TW'),
    'sm10 m' -> ('sm10', 'M'). Only at the end, and only a grind the model
    really comes in. The matcher already drops lone flex letters (R, S, X, A,
    L), so a single letter still here is the grind a shop wrote ("58.08 M").
    """
    words = (model or "").split()
    if len(words) < 2:
        return model, None
    ident = identify(brand, "wedge", " ".join(words[:-1]))
    spec = wedge_spec(brand, ident.family if ident else None)
    if not spec:
        return model, None
    codes = {g["code"].lower(): g["code"] for g in spec["grinds"]
             if len(g["code"]) >= 2 or g["code"].lower() not in "rsxal"}
    last = words[-1].lower()
    if last in codes:
        return " ".join(words[:-1]), codes[last]
    return model, None


def grind_in(titles: list[str], codes: list[str]) -> str | None:
    """
    The grind a listing names, checked against the grinds the model really
    comes in so a stray letter is never read as one. None when the titles
    disagree or say nothing.
    """
    if not codes:
        return None
    by_low = {c.lower(): c for c in codes}
    found: set[str] = set()
    for t in titles or []:
        for m in _LOFT_BOUNCE_GRIND_RE.finditer(t):
            if m.group(1).lower() in by_low:
                found.add(by_low[m.group(1).lower()])
        for m in _GRIND_WORD_RE.finditer(t):
            word = (m.group(1) or m.group(2) or "").lower()
            if word in by_low:
                found.add(by_low[word])
        # Two-letter codes stand alone in titles ("MG4 Wedge 56 TW"). They are
        # distinctive enough to read without the word "grind"; single letters
        # and words like "Mid" are not ("S400 Mid" is a shaft).
        for word in re.findall(r"\b[A-Z]{2}\b", t):
            if len(by_low.get(word.lower(), "")) == 2:
                found.add(by_low[word.lower()])
    return found.pop() if len(found) == 1 else None
