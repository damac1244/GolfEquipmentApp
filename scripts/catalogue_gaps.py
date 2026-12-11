#!/usr/bin/env python3
"""
Which modern clubs is the site missing?

Compares data/club_models.csv (every model from 2020 on, by brand) with what
the site carries today in site/prices.json, and writes a plain list of the
models with no listing at all.

    python scripts/catalogue_gaps.py                     # prints the report
    python scripts/catalogue_gaps.py --out gaps.md       # also saves it
    python scripts/catalogue_gaps.py --since 2022        # only newer models

Free to run: it reads two files and spends no API credits. A gap is fixed by
adding a line to data/seed_queries.txt (which does cost credits, about 60 a
month per line on Serper), so the report suggests one line per brand and club
type rather than one per model: a line like "Wilson drivers" catches every
Wilson driver, old and new.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import catalogue  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CREDITS_PER_LINE_PER_MONTH = 60   # Serper: 2 credits a search, one a day

TYPE_WORD = {
    "driver": "drivers", "fairway": "fairway woods", "hybrid": "hybrids",
    "irons": "irons", "wedge": "wedges", "putter": "putters",
}
TYPE_OF = {"driver": "driver", "fairway_wood": "fairway", "hybrid": "hybrid",
           "iron_set": "irons", "single_iron": "irons", "wedge": "wedge",
           "putter": "putter"}


def ref_types(ref: catalogue.RefModel) -> list[str]:
    return sorted({TYPE_OF[t] for t in ref.types},
                  key=list(TYPE_WORD).index)


def covered(clubs: list[dict]) -> set[tuple]:
    """(reference line, csv type) pairs that have at least one club on the site."""
    have: set[tuple] = set()
    for c in clubs:
        if c.get("type") not in TYPE_OF:
            continue
        years = {v.get("year") for v in c.get("variants", []) if v.get("year")}
        if c.get("year"):
            years.add(c["year"])
        ident = catalogue.identify(c.get("brand"), c["type"],
                                   catalogue.clean_model(c.get("model")), years)
        if ident:
            for ref in ident.refs:
                have.add((ref, TYPE_OF[c["type"]]))
    return have


def seed_lines(path: Path) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.strip().lower() for ln in lines
            if ln.strip() and not ln.lstrip().startswith("#")}


def report(clubs: list[dict], since: int, seeds: set[str]) -> str:
    have = covered(clubs)
    refs = [r for r in catalogue.load() if r.year >= since]

    total = 0
    missing: dict[str, list[tuple[str, catalogue.RefModel]]] = defaultdict(list)
    for ref in refs:
        for t in ref_types(ref):
            total += 1
            if (ref, t) not in have:
                missing[ref.brand].append((t, ref))
    n_missing = sum(len(v) for v in missing.values())

    out = [f"# Modern clubs missing from the site ({since}–present)", ""]
    out.append(f"{total - n_missing} of {total} model-and-type pairs on the reference "
               f"list have at least one listing. {n_missing} have none.")
    out.append("")

    suggestions: dict[str, set[str]] = defaultdict(set)
    for brand in sorted(missing, key=lambda b: (-len(missing[b]), b)):
        out.append(f"## {brand} ({len(missing[brand])} missing)")
        rows = sorted(missing[brand], key=lambda x: (-x[1].year, x[0], x[1].model))
        for t, ref in rows:
            who = f" ({ref.audience}'s)" if ref.audience == "women" else ""
            out.append(f"- {ref.year} {ref.model} {TYPE_WORD[t]}{who}")
            parent = {"Scotty Cameron": "Scotty Cameron", "Odyssey": "Odyssey"}.get(
                brand, brand)
            suggestions[f"{parent} {TYPE_WORD[t]}"].add(f"{ref.model} ({ref.year})")
        out.append("")

    new_lines = {q: m for q, m in suggestions.items() if q.lower() not in seeds}
    out.append("## Search lines that would cover these")
    out.append("")
    if not new_lines:
        out.append("Every gap above already has a brand line in seed_queries.txt, so "
                   "the searches are running but the shops aren't returning those "
                   "models. A more specific line (for example the model name) is "
                   "the fix there.")
    else:
        out.append(f"Each new line costs about {CREDITS_PER_LINE_PER_MONTH} Serper "
                   "credits a month. Lines already in seed_queries.txt are left out.")
        out.append("")
        for q in sorted(new_lines, key=lambda q: -len(new_lines[q])):
            out.append(f"- `{q}` — {len(new_lines[q])} missing: "
                       + ", ".join(sorted(new_lines[q])))
        out.append("")
        out.append(f"All {len(new_lines)} lines: about "
                   f"{len(new_lines) * CREDITS_PER_LINE_PER_MONTH:,} credits a month.")
    already = {q: m for q, m in suggestions.items() if q.lower() in seeds}
    if already:
        out.append("")
        out.append("Gaps where a brand line already runs (the shops aren't returning "
                   "these; a model-named line would be needed): "
                   + "; ".join(f"`{q}`" for q in sorted(already)))
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--prices", default=str(ROOT / "site" / "prices.json"))
    ap.add_argument("--since", type=int, default=2020)
    ap.add_argument("--out")
    args = ap.parse_args()

    clubs = json.loads(Path(args.prices).read_text(encoding="utf-8"))["clubs"]
    text = report(clubs, args.since, seed_lines(ROOT / "data" / "seed_queries.txt"))
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
