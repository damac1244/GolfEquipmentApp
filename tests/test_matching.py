"""
Tests for the matcher.

These are the tests that matter. If matching breaks, the app silently shows one
product per retailer instead of one product with five prices, and nothing else
in the codebase will notice.

Two failure modes, tested separately:
  - under-merging: the same club appears as several products (test_variants)
  - over-merging: different clubs collapse into one (test_must_not_merge)

Over-merging is the worse bug. It shows a shopper a price for a club that
isn't the one they're looking at.

Run with pytest, or directly with no dependencies at all:

    pytest tests/                  # normal
    python tests/test_matching.py  # no pytest installed
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import pytest
except ModuleNotFoundError:  # pragma: no cover - fallback for bare environments
    class _Mark:
        @staticmethod
        def parametrize(argnames, argvalues):
            names = [n.strip() for n in argnames.split(",")]

            def decorator(fn):
                fn._params = (names, argvalues)
                return fn

            return decorator

    class _PytestShim:
        mark = _Mark()

    pytest = _PytestShim()  # type: ignore[assignment]

from app.matching import (  # noqa: E402
    ProductIndex, build_display_name, normalize_gtin, parse,
)


# --------------------------------------------------------------------------
# The core case: one club, six retailers, six title styles
# --------------------------------------------------------------------------

QI35_VARIANTS = [
    "TaylorMade Qi35 Driver - 10.5° / Stiff / Right Hand",
    "TaylorMade Qi35 Driver (Right Hand, 10.5 Degree, Stiff Flex)",
    "TaylorMade Qi35 Driver 10.5 Stiff RH",
    "2025 TaylorMade Qi35 Men's Driver 10.5* S-Flex RH - NEW!",
    "TaylorMade Golf Qi35 Driver 10.5 Degree Stiff Right Handed",
    "TaylorMade Qi35 Driver w/ Ventus Blue 10.5 Stiff RH",
]


def test_variants_collapse_to_one_product():
    index = ProductIndex()
    keys = {index.assign(parse(t)) for t in QI35_VARIANTS}
    assert len(keys) == 1, f"expected 1 product, got {len(keys)}: {keys}"


def test_variants_parse_consistently():
    parsed = [parse(t) for t in QI35_VARIANTS]
    assert {p.brand for p in parsed} == {"TaylorMade"}
    assert {p.club_type for p in parsed} == {"driver"}
    assert {p.loft for p in parsed} == {10.5}
    assert {p.flex for p in parsed} == {"S"}
    assert {p.dexterity for p in parsed} == {"RH"}
    assert {p.model for p in parsed} == {"qi35"}


# --------------------------------------------------------------------------
# Over-merging guards
# --------------------------------------------------------------------------

@pytest.mark.parametrize("a,b,why", [
    ("TaylorMade Qi35 Driver 10.5 Stiff RH",
     "TaylorMade Qi35 Driver 9 Stiff RH", "different loft"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH",
     "TaylorMade Qi35 Driver 10.5 Regular RH", "different flex"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH",
     "TaylorMade Qi35 Driver 10.5 Stiff LH", "different dexterity"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH",
     "TaylorMade Qi35 Max Driver 10.5 Stiff RH", "different model"),
    ("Titleist Pro V1 Golf Balls",
     "Titleist Pro V1x Golf Balls", "Pro V1 vs Pro V1x are not the same ball"),
    ("Mizuno JPX925 Hot Metal Irons 5-PW Regular RH",
     "Mizuno JPX925 Forged Irons 5-PW Regular RH", "different iron model"),
    ("TaylorMade P790 Irons 4-PW Stiff RH",
     "TaylorMade P790 Irons 5-PW Stiff RH", "different set composition"),
    ("Vokey SM10 Wedge 56 RH",
     "Vokey SM10 Wedge 60 RH", "different wedge loft"),
    # Regression: a blanket "drop 1-2 digit tokens" rule in extract_model ate
    # putter model numbers and merged every Phantom into one product.
    ("Scotty Cameron Phantom 5 Putter 34\"",
     "Scotty Cameron Phantom 11 Putter 34\"", "different putter model number"),
    ("PING i230 Irons 4-PW Regular RH",
     "PING i530 Irons 4-PW Regular RH", "different iron model number"),
])
def test_must_not_merge(a, b, why):
    index = ProductIndex()
    ka, kb = index.assign(parse(a)), index.assign(parse(b))
    assert ka != kb, f"wrongly merged ({why}): {a!r} + {b!r}"


# --------------------------------------------------------------------------
# Attribute extraction
# --------------------------------------------------------------------------

@pytest.mark.parametrize("title,expected", [
    ("PING G440 Max Driver 10.5 Stiff RH", 10.5),
    ("Callaway Elyte Driver 9° Regular", 9.0),
    ("2025 Cobra DS-Adapt Max Driver 10.5* S-Flex", 10.5),
    ("Vokey SM10 Wedge 56.10 S Grind", 56.0),
    ("Titleist Pro V1 Golf Balls", None),
])
def test_loft(title, expected):
    assert parse(title).loft == expected


@pytest.mark.parametrize("title,expected", [
    ("TaylorMade Qi35 Driver X-Stiff", "X"),
    ("TaylorMade Qi35 Driver Stiff", "S"),
    ("TaylorMade Qi35 Driver Regular Flex", "R"),
    ("TaylorMade Qi35 Driver Senior", "A"),
    ("TaylorMade Qi35 Ladies Driver", "L"),
    ("2025 TaylorMade Qi35 Men's Driver 10.5* S-Flex RH", "S"),
])
def test_flex(title, expected):
    assert parse(title).flex == expected


def test_xstiff_is_not_read_as_stiff():
    """Longest-alias-first matching. Getting this wrong merges X into S."""
    assert parse("TaylorMade Qi35 Driver 9 X-Stiff RH").flex == "X"


@pytest.mark.parametrize("title,expected", [
    ("PING G440 Driver Left Handed", "LH"),
    ("PING G440 Driver (LH)", "LH"),
    ("PING G440 Driver Right Hand", "RH"),
    ("PING G440 Driver RH", "RH"),
])
def test_dexterity(title, expected):
    assert parse(title).dexterity == expected


@pytest.mark.parametrize("title,expected", [
    ("TaylorMade Qi35 Driver 10.5 Stiff", "driver"),
    ("Mizuno JPX925 Irons 5-PW", "iron_set"),
    ("Vokey SM10 Wedge 56", "wedge"),
    ("Scotty Cameron Phantom 11 Putter 34\"", "putter"),
    ("Titleist Pro V1 Golf Balls", "golf_balls"),
    ("Callaway Elyte 3 Wood 15 Stiff", "fairway_wood"),
    ("PING G440 Hybrid 19 Regular", "hybrid"),
])
def test_club_type(title, expected):
    assert parse(title).club_type == expected


@pytest.mark.parametrize("title,expected", [
    ("Titleist Scotty Cameron Phantom 11 Putter", "Scotty Cameron"),
    ("Titleist Vokey SM10 Wedge 56", "Vokey"),
    ("Taylor Made Qi35 Driver", "TaylorMade"),
    ("TAYLORMADE GOLF Qi35 Driver", "TaylorMade"),
    ("Callaway Golf Elyte Driver", "Callaway"),
    ("PXG Lightning Max 10K Driver 10.5 Regular RH", "PXG"),
    ("PXG 0311 Gen8 P Irons 5-PW Stiff", "PXG"),
    ("Parsons Xtreme Golf 0311 XP Irons", "PXG"),
    ("Evnroll ER5v Putter 34 RH", "Evnroll"),
    ("Odyssey Toulon Design Austin Putter 35", "Toulon"),
    ("Toulon Design Garage Putter 34", "Toulon"),
])
def test_brand_longest_alias_wins(title, expected):
    """"Titleist Scotty Cameron" is a Scotty Cameron, not a Titleist."""
    assert parse(title).brand == expected


def test_set_composition():
    assert parse("TaylorMade P790 Irons 4-PW Stiff RH").set_composition == "4-PW"
    assert parse("Mizuno JPX925 Irons 5-PW Regular").set_composition == "5-PW"


def test_condition_is_detected_but_not_part_of_identity():
    """
    Open-box and new are the same product at different prices. They must share
    a key so they appear in one compare table, with condition on the row.
    """
    new = parse("TaylorMade Qi35 Driver 10.5 Stiff RH")
    box = parse("TaylorMade Qi35 Driver 10.5 Stiff RH - Open Box")
    assert new.condition == "new"
    assert box.condition == "open_box"
    assert new.match_key == box.match_key


def test_shaft_naming_does_not_split_a_product():
    """The stock-shaft inconsistency -- see SHAFT_IN_KEY in matching.py."""
    bare = parse("TaylorMade Qi35 Driver 10.5 Stiff RH")
    shafted = parse("TaylorMade Qi35 Driver w/ Ventus Blue 10.5 Stiff RH")
    assert shafted.shaft == "Ventus Blue"
    assert bare.match_key == shafted.match_key


@pytest.mark.parametrize("title,grade", [
    ("TaylorMade Qi35 Driver 10.5 Stiff RH - Used Excellent", "Excellent"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH - Very Good", "Very Good"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH (Good)", "Good"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH - Mint", "Mint"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH Like New", "Like New"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH", None),
])
def test_grade_extraction(title, grade):
    assert parse(title).grade == grade


def test_very_good_is_not_read_as_good():
    """Longest-first again. Collapsing these misprices half the used market."""
    assert parse("Ping G440 Driver 10.5 Stiff RH Very Good").grade == "Very Good"


def test_grade_does_not_split_a_product():
    """
    The whole premise: a new listing and three differently-graded used ones
    are ONE product with four rows, not four products.
    """
    index = ProductIndex()
    titles = [
        "TaylorMade Qi35 Driver 10.5 Stiff RH",
        "TaylorMade Qi35 Driver 10.5 Stiff RH - Used Excellent",
        "TaylorMade Qi35 Driver 10.5 Stiff RH - Very Good",
        "TaylorMade Qi35 Driver 10.5 Stiff RH - Used Good",
    ]
    keys = {index.assign(parse(t)) for t in titles}
    assert len(keys) == 1, f"expected 1 product, got {len(keys)}: {keys}"


def test_grade_words_leave_the_model_string():
    p = parse("TaylorMade Qi35 Driver 10.5 Stiff RH - Used Excellent")
    assert p.model == "qi35"
    assert p.condition == "used"
    assert p.grade == "Excellent"


def test_unknown_shaft_after_w_slash_does_not_split_a_product():
    """
    Regression: "Denali" wasn't in SHAFT_BRANDS, so it stayed in the model
    string and split the Titleist GT2 into two products. The shaft list will
    never be complete, so "w/ <anything>" is handled generically.
    """
    bare = parse("Titleist GT2 Driver 10 Regular RH")
    shafted = parse("Titleist GT2 Driver w/ Denali 10 Regular RH")
    assert bare.match_key == shafted.match_key
    assert shafted.shaft is not None


def test_unlisted_shaft_is_still_captured():
    p = parse("Callaway Elyte Driver w/ Graphite Design Tour AD 9 Stiff RH")
    assert p.shaft is not None
    assert p.model == "elyte"


def test_iron_generations_are_separate_products():
    """
    P790 and T150 keep their names across generations sold years apart at very
    different prices. Observed live: one "P790 Irons" product spanning 2019 to
    2025, $479 to $1,399, shown as a 66% saving. The range was real; calling it
    one product was not.
    """
    index = ProductIndex()
    keys = {index.assign(parse(t)) for t in [
        "TaylorMade 2019 P790 Irons",
        "TaylorMade 2021 P790 Irons",
        "TaylorMade 2023 P790 Irons",
        "TaylorMade 2025 P790 Irons",
    ]}
    assert len(keys) == 4, f"expected 4 generations, got {len(keys)}"


@pytest.mark.parametrize("a,b", [
    ("TaylorMade Qi35 Driver 10.5 Stiff RH",
     "2025 TaylorMade Qi35 Driver 10.5 Stiff RH"),
    ("Vokey SM10 Wedge 56 RH", "2025 Vokey SM10 Wedge 56 RH"),
])
def test_year_does_not_split_non_iron_products(a, b):
    """
    Drivers and wedges get a new NAME each generation (Qi10 -> Qi35, SM9 ->
    SM10), so the name already separates them. Adding the year there would
    split one product in two for nothing.
    """
    index = ProductIndex()
    assert index.assign(parse(a)) == index.assign(parse(b))


@pytest.mark.parametrize("title,year", [
    ("Taylormade P790 '23 Forged Iron Set 4-P", 2023),
    ("Taylormade P790 '25 Forged Iron Set 5-P", 2025),
    ("TaylorMade 2023 P790 Iron Set", 2023),
    ("TaylorMade P790 Iron Set", None),
])
def test_two_digit_years(title, year):
    assert parse(title).year == year


@pytest.mark.parametrize("title,comp", [
    ("Taylormade P790 Forged Iron Set 4-P", "4-PW"),
    ("Taylormade P790 Iron Set 5-G", "5-GW"),
    ("TaylorMade P790 Iron Set 4-PW", "4-PW"),
    ("TaylorMade P790 #3-PW Iron Set", "3-PW"),
])
def test_single_letter_set_composition(title, comp):
    """Sellers write "4-P" as often as "4-PW"."""
    assert parse(title).set_composition == comp


def test_model_year_does_not_split_a_product():
    a = parse("TaylorMade Qi35 Driver 10.5 Stiff RH")
    b = parse("2025 TaylorMade Qi35 Driver 10.5 Stiff RH")
    assert a.match_key == b.match_key


# --------------------------------------------------------------------------
# GTIN
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Splits found while chasing "there are clubs missing". Each of these turned
# one real club into two or three products, which reads on the site as a club
# with a single seller and no comparison — indistinguishable from absent.
# --------------------------------------------------------------------------

def test_whole_number_loft_written_with_a_decimal_does_not_split():
    """
    "10.0" and "10" are the same loft. The stripper used to iterate a set, so
    depending on the run it removed "10" and left ".0" welded to the model.
    Non-deterministic: the same listing could land on a different product from
    one refresh to the next.
    """
    index = ProductIndex()
    keys = {index.assign(parse(t)) for t in [
        "Titleist TSR2 Driver 10.0 Stiff RH",
        "Titleist TSR2 Driver 10 Stiff RH",
        "Titleist TSR2 Driver 10 Degree Stiff Right Handed",
    ]}
    assert len(keys) == 1, keys


def test_the_decimal_loft_fix_is_deterministic():
    """Parse repeatedly: the answer must not depend on hash order."""
    keys = {parse("Titleist TSR2 Driver 10.0 Stiff RH").match_key
            for _ in range(50)}
    assert len(keys) == 1
    assert ".0" not in parse("Titleist TSR2 Driver 10.0 Stiff RH").model


@pytest.mark.parametrize("title", [
    "Titleist TSR2 Fairway Wood 15 Degree Regular RH",
    "Titleist TSR2 Fairway 15 Regular RH",
    "Titleist TSR2 3 Wood 15 Regular RH",
])
def test_fairway_wood_wording_does_not_split(title):
    """A bare "Wood" used to survive into the model string."""
    base = parse("Titleist TSR2 Fairway Wood 15 Degree Regular RH")
    assert parse(title).match_key == base.match_key


def test_tiger_woods_is_not_a_fairway_wood():
    """The obvious cost of accepting a bare "wood"."""
    assert parse("Tiger Woods Signature Putter 35 RH").club_type == "putter"


def test_parent_brand_does_not_survive_in_a_sub_brand_model():
    """
    Removing "vokey" before "titleist vokey" left an orphan "titleist" in the
    model, so one seller's wedge never met another's.
    """
    index = ProductIndex()
    keys = {index.assign(parse(t)) for t in [
        "Titleist Vokey SM10 Wedge 56 RH",
        "Vokey SM10 Wedge 56 Degrees RH",
        "Titleist Vokey Design SM10 Wedge 56.0 RH",
    ]}
    assert len(keys) == 1, keys


def test_pxg_listings_are_kept_and_merged():
    """PXG had seed queries but no brand entry, so every listing was dropped."""
    index = ProductIndex()
    parsed = [parse(t) for t in [
        "PXG 0311 Gen8 P Irons 5-PW Stiff RH",
        "Parsons Xtreme Golf PXG 0311 Gen8 P Irons 5-PW Stiff RH",
    ]]
    assert all(p.brand == "PXG" and p.club_type == "iron_set" for p in parsed)
    assert len({index.assign(p) for p in parsed}) == 1


def test_scotty_cameron_keeps_its_parent_brand_out_of_the_model():
    index = ProductIndex()
    keys = {index.assign(parse(t)) for t in [
        "Scotty Cameron Phantom 11 Putter 34 RH",
        "Titleist Scotty Cameron Phantom 11 Putter 34in RH",
    ]}
    assert len(keys) == 1, keys


@pytest.mark.parametrize("title", [
    "Scotty Cameron Phantom 11 Putter 34 RH",
    "Scotty Cameron Phantom 11 Putter 34in RH",
    'Scotty Cameron Phantom 11 Putter 34" Right Handed',
    "Scotty Cameron Phantom 11 Putter 34 inch RH",
])
def test_putter_length_without_a_unit_is_read_as_length(title):
    """
    Half of all putter listings write "34" with no unit. It used to be read as
    part of the model name instead, so the same putter split by how each seller
    punctuated its length.
    """
    p = parse(title)
    assert p.length == 34.0
    assert "34" not in p.model


def test_putter_length_still_separates_real_variants():
    """34in and 35in are different products, and must stay that way."""
    a = parse("Scotty Cameron Phantom 11 Putter 34 RH")
    b = parse("Scotty Cameron Phantom 11 Putter 35 RH")
    assert a.match_key != b.match_key


def test_putter_model_numbers_are_not_mistaken_for_length():
    """Phantom 5 and Phantom 11 sit outside the length range on purpose."""
    a = parse("Scotty Cameron Phantom 5 Putter 34 RH")
    b = parse("Scotty Cameron Phantom 11 Putter 34 RH")
    assert a.match_key != b.match_key
    assert a.length == 34.0 and b.length == 34.0


# --------------------------------------------------------------------------
# Handedness.
#
# A right-handed club is not a cheaper version of a left-handed one, it is
# useless to the buyer — so this is the one spec where a wrong answer sends
# someone to buy a club they cannot swing. 63% of listings were parsing as
# "not stated" because only three spellings were known.
# --------------------------------------------------------------------------

@pytest.mark.parametrize("title,expected", [
    ("TaylorMade Qi35 Driver LH", "LH"),
    ("TaylorMade Qi35 Driver Left Hand", "LH"),
    ("TaylorMade Qi35 Driver Left-Handed", "LH"),
    ("TaylorMade Qi35 Driver Lefty", "LH"),
    ("TaylorMade Qi35 Driver for Lefties", "LH"),
    # The men's/women's/ladies' prefixes golf retail uses on every listing.
    ("TaylorMade Qi35 Driver MLH", "LH"),
    ("TaylorMade Qi35 Driver WLH", "LH"),
    ("TaylorMade Qi35 Driver MRH", "RH"),
    ("TaylorMade Qi35 Driver RH", "RH"),
    ("TaylorMade Qi35 Driver Right Hand", "RH"),
    ("TaylorMade Qi35 Driver, Dexterity: Left", "LH"),
    ("TaylorMade Qi35 Driver, Hand: Right", "RH"),
    # A bare side, inside a spec list.
    ("TaylorMade Qi35 Driver / 10.5 / Left / Stiff", "LH"),
    ("TaylorMade Qi35 Driver (Right)", "RH"),
    ("TaylorMade Qi35 Driver, Left, Stiff", "LH"),
])
def test_handedness_is_read_from_the_shapes_shops_use(title, expected):
    assert parse(title).dexterity == expected


@pytest.mark.parametrize("title", [
    "TaylorMade Qi35 Driver",
    "the right club for your swing",
    "Delivered right to your door",
    "Wright Golf Driver",
    "Bright Yellow Golf Balls",
    "Right out of the box performance",
    "Cleveland RTZ Wedge",
])
def test_an_ordinary_word_is_not_a_handedness(title):
    """
    "Right" in a sentence is an adjective. Reading it as a spec would hand a
    left-handed golfer a club they cannot use, which is worse than not knowing.
    """
    assert parse(title).dexterity is None


def test_left_wins_when_a_title_says_both():
    """Shops call out left and leave right implied, so left is the signal."""
    assert parse("Left Handed Driver — right out of the box").dexterity == "LH"


def test_handedness_still_separates_products():
    a = parse("TaylorMade Qi35 Driver 10.5 Stiff MRH")
    b = parse("TaylorMade Qi35 Driver 10.5 Stiff MLH")
    assert a.match_key != b.match_key


# --------------------------------------------------------------------------
# Names people actually read.
#
# 22% of club names on the live site had junk in them: a putter filed under
# golf balls because its title said both, shaft makers and club lengths
# wedged into the model, stock numbers surviving as if they were model
# numbers. None of it stops the site working; all of it makes it look like
# nobody is home.
# --------------------------------------------------------------------------

def test_a_club_is_not_filed_as_balls_because_its_title_says_ball():
    """
    "Odyssey White Hot OG 2 Putter Golf Balls" is a putter under a careless
    title. Balls used to be matched first, so any club whose title mentioned
    one was categorised as balls and carried the words in its name.
    """
    p = parse("Odyssey White Hot OG 2 Putter Golf Balls")
    assert p.club_type == "putter"
    assert "ball" not in build_display_name(p).lower()


@pytest.mark.parametrize("title", [
    "Titleist Pro V1 Golf Balls",
    "Titleist Pro V1x Golf Balls 1 Dozen",
    "Callaway Chrome Soft Golf Balls",
])
def test_actual_golf_balls_are_still_golf_balls(title):
    assert parse(title).club_type == "golf_balls"


@pytest.mark.parametrize("title,gone", [
    ("TaylorMade Qi10 Max 5 40g 212161 Fairway Wood", ["212161", "40g"]),
    ("Cobra DS-Adapt 60 45.75in Driver", ["45.75"]),
    ("Titleist GT2 4 Mitsubishi 1K Blue 40.0in Hybrid", ["mitsubishi", "40.0"]),
])
def test_stock_numbers_lengths_and_shaft_makers_leave_the_name(title, gone):
    name = build_display_name(parse(title)).lower()
    for token in gone:
        assert token.lower() not in name, f"{token!r} survived in {name!r}"


@pytest.mark.parametrize("title,expected", [
    ("TaylorMade P790 Irons 4-PW Stiff RH", "TaylorMade P790 Irons — 4-PW, Stiff, RH"),
    ("PING i230 Irons 5-PW Regular", "PING I230 Irons — 5-PW, Regular"),
    ("TaylorMade Qi35 Driver 10.5 Stiff RH", "TaylorMade Qi35 Driver — 10.5°, Stiff, RH"),
])
def test_the_names_that_were_already_right_stay_right(title, expected):
    """The cleanup must not take the model with it."""
    assert build_display_name(parse(title)) == expected


def test_a_short_model_number_is_not_mistaken_for_a_stock_number():
    """P790 and i230 are models. Only a long bare run of digits is a SKU."""
    assert "790" in build_display_name(parse("TaylorMade P790 Irons"))
    assert "11" in build_display_name(parse("Scotty Cameron Phantom 11 Putter"))


def test_gtin_normalization_pads_upc_to_13():
    assert normalize_gtin("012345678905") == "0012345678905"
    assert normalize_gtin("0012345678905") == "0012345678905"
    assert normalize_gtin("012-345-678-905") == "0012345678905"
    assert normalize_gtin("nonsense") is None
    assert normalize_gtin(None) is None


def test_gtin_beats_title_parsing():
    """Two differently-worded listings with one GTIN are one product."""
    index = ProductIndex()
    a = index.assign(parse("TaylorMade Qi35 Driver 10.5 S RH", gtin="012345678905"))
    b = index.assign(parse("TM Qi35 Dr 10.5 Stiff Right", gtin="0012345678905"))
    assert a == b


# --------------------------------------------------------------------------
# Display
# --------------------------------------------------------------------------

def test_display_name_is_rebuilt_cleanly():
    name = parse("2025 TaylorMade Qi35 Men's Driver 10.5* S-Flex RH - NEW!").display_name
    assert "TaylorMade" in name
    assert "Qi35" in name
    assert "Driver" in name
    assert "10.5°" in name
    assert "Stiff" in name
    assert "NEW!" not in name


def test_display_name_omits_shaft():
    name = parse("TaylorMade Qi35 Driver w/ Ventus Blue 10.5 Stiff RH").display_name
    assert "Ventus" not in name


# --------------------------------------------------------------------------
# Standalone runner, for environments without pytest
# --------------------------------------------------------------------------

def _run_standalone() -> int:
    tests = [
        (name, fn) for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    passed = failed = 0
    failures: list[str] = []

    for name, fn in tests:
        params = getattr(fn, "_params", None)
        cases = (
            [dict(zip(params[0], v if isinstance(v, tuple) else (v,)))
             for v in params[1]]
            if params else [{}]
        )
        for kwargs in cases:
            label = f"{name}{tuple(kwargs.values()) if kwargs else ''}"
            try:
                fn(**kwargs)
                passed += 1
            except AssertionError as exc:
                failed += 1
                failures.append(f"FAIL {label}\n      {exc}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                failures.append(f"ERROR {label}\n      {type(exc).__name__}: {exc}")

    for line in failures:
        print(line)
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run_standalone())
