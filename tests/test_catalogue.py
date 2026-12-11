"""
Tests for the model reference list (data/club_models.csv) and the labels it
gives the site: release year, family, who a club is made for, tidy names.

    pytest tests/
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pytest  # noqa: E402

from app import catalogue  # noqa: E402
from export_prices import group_into_clubs  # noqa: E402


def year_of(brand, club_type, model, title_years=()):
    ident = catalogue.identify(brand, club_type, model, set(title_years))
    return (ident.year, ident.years) if ident else None


def test_the_reference_list_loads_and_covers_the_big_brands():
    refs = catalogue.load()
    assert len(refs) > 250
    brands = {r.brand for r in refs}
    for b in ["Titleist", "TaylorMade", "Callaway", "PING", "Cobra", "Mizuno",
              "Srixon", "Cleveland", "Wilson", "Tour Edge", "PXG", "Odyssey",
              "Scotty Cameron"]:
        assert b in brands, b
    assert all(2019 <= r.year <= 2026 for r in refs)


@pytest.mark.parametrize("brand,club_type,model,year", [
    ("PING", "driver", "g430 max", 2023),
    ("PING", "driver", "g440 k hl", 2026),          # the longer name wins
    ("TaylorMade", "driver", "stealth 2 plus", 2023),
    ("TaylorMade", "driver", "stealth", 2022),
    ("TaylorMade", "fairway_wood", "qi4d max lite", 2026),
    ("Titleist", "driver", "gts3", 2026),
    ("Titleist", "driver", "tsr3", 2022),
    ("Callaway", "iron_set", "apex mb 24", 2024),
    ("Callaway", "iron_set", "apex dcb 21", 2021),
    ("Srixon", "iron_set", "zxir hl", 2026),
    ("Mizuno", "iron_set", "jpx 925 hot metal", 2024),
    ("Mizuno", "iron_set", "jpx925 hot metal", 2024),   # spacing doesn't matter
    ("Vokey", "wedge", "sm10 black vapor", 2024),
    ("Titleist", "wedge", "sm9 vokey", 2022),           # parent brand counts too
    ("Odyssey", "putter", "ai dual 7 db", 2026),
    ("Callaway", "putter", "odyssey white hot og", 2021),
    ("Cobra", "putter", "limit3d pista 60 3d printed", 2024),  # first word leads
    ("L.A.B. Golf", "putter", "link 2.1", 2026),
    ("Cleveland", "wedge", "smart sole 4.0", 2020),
])
def test_known_models_get_their_release_year(brand, club_type, model, year):
    assert year_of(brand, club_type, model) == (year, [year])


def test_a_reused_name_lists_every_generation_until_a_seller_says_which():
    assert year_of("TaylorMade", "iron_set", "p790") == (None, [2019, 2021, 2023, 2025])
    assert year_of("TaylorMade", "iron_set", "p790", [2023]) == (2023, [2023])


def test_an_autumn_launch_sold_as_next_years_model_keeps_its_real_year():
    assert year_of("Srixon", "iron_set", "zxi7", [2027]) == (2026, [2026])


def test_a_model_of_another_type_or_brand_is_not_matched():
    assert year_of("PING", "putter", "g430") is None        # G430 has no putter
    assert year_of("Cobra", "driver", "gt2") is None          # GT2 is Titleist's
    assert year_of("TaylorMade", "driver", "m6") is None      # 2019, not listed


def test_womens_lines_are_marked():
    ident = catalogue.identify("TaylorMade", "driver", "kalea gold")
    assert ident.audience == "women"


@pytest.mark.parametrize("raw,clean", [
    ("zx5 evenflow riptide 60", "zx5"),
    ("optm max mitsubishi kai li dark waves", "optm max"),
    ("qi4d mitsubishi chemical reax fw", "qi4d"),
    ("apex tcb 207224", "apex tcb"),
    ("g le4 9239330", "g le4"),
    ("st max adjustable major direct lin q red 60g", "st max"),
    ("g15 std length", "g15"),
    ("razr value condition", "razr value"),
    ("link 2.1", "link 2.1"),            # a version number is not a shaft
    ("smart sole 4.0", "smart sole 4.0"),
    ("phantom 11", "phantom 11"),
])
def test_clean_model_drops_shafts_and_stock_numbers(raw, clean):
    assert catalogue.clean_model(raw) == clean


def test_clean_model_never_returns_nothing():
    assert catalogue.clean_model("mitsubishi") == "mitsubishi"


@pytest.mark.parametrize("titles,who", [
    (["Ping G440 Max Driver Women's 12°"], "women"),
    (["Callaway Reva Ladies Hybrid"], "women"),
    (["PING Prodi G Junior Driver"], "junior"),
    (["Titleist GT2 Driver 10°"], None),
])
def test_audience_from_titles(titles, who):
    assert catalogue.audience(titles) == who


def test_years_in_titles():
    assert catalogue.years_in(["2023 TaylorMade P790", "P790 '25 irons"]) == {2023, 2025}
    assert catalogue.years_in(["Qi35 Driver 10.5"]) == set()


def _variant(model, **kw):
    v = {"id": kw.pop("id", 1), "brand": kw.pop("brand", "Srixon"),
         "type": kw.pop("type", "driver"), "model": model, "year": None,
         "label": "", "image": None, "currency": "USD", "best": 300.0,
         "spread": 0.0, "spread_pct": 0.0, "new_from": 300.0, "used_from": None,
         "suspect_count": 0, "is_low": False, "lowest_90d": None, "flex": None,
         "offers": [{"retailer": kw.pop("retailer", "A"), "total": 300.0,
                     "suspect": False, "condition": "new"}]}
    v.update(kw)
    return v


def test_a_shaft_name_in_the_model_no_longer_makes_a_separate_club():
    clubs = group_into_clubs([
        _variant("zx5", id=1, retailer="A"),
        _variant("zx5 evenflow riptide 60", id=2, retailer="B"),
    ])
    assert len(clubs) == 1
    assert clubs[0]["name"] == "Srixon ZX5 Driver"
    assert clubs[0]["sellers"] == 2


def test_clubs_carry_release_year_family_and_audience():
    [club] = group_into_clubs([_variant("zxi max", brand="Srixon")])
    assert club["release_year"] == 2024
    assert club["release_years"] == [2024]
    assert club["family"] == "ZXi"
    assert club["audience"] is None and club["has_womens"] is False


def test_a_ladies_flex_fitting_means_a_womens_version_not_a_womens_club():
    [club] = group_into_clubs([
        _variant("g440 max", brand="PING", id=1, flex="S"),
        _variant("g440 max", brand="PING", id=2, flex="L", retailer="B"),
    ])
    assert club["audience"] is None
    assert club["has_womens"] is True


def test_a_club_off_the_list_uses_the_year_sellers_wrote():
    [club] = group_into_clubs([_variant("mystery 9000", brand="Srixon",
                                        title_years=[2022])])
    assert club["family"] is None
    assert club["release_year"] == 2022


# --------------------------------------------------------------------------
# Wedges: loft, bounce and grind
# --------------------------------------------------------------------------

def test_wedge_specs_load_for_current_models():
    for brand, family in [("Vokey", "Vokey SM11"), ("Titleist", "Vokey SM10"),
                          ("TaylorMade", "Milled Grind 5"), ("PING", "s259"),
                          ("Cleveland", "RTZ 2"), ("Callaway", "Opus"),
                          ("Mizuno", "T24")]:
        spec = catalogue.wedge_spec(brand, family)
        assert spec and spec["lofts"] and spec["grinds"], family
        for g in spec["grinds"]:
            assert set(g["bounce"]) <= {"low", "mid", "high"}
            assert g["suits"] and "," not in g["code"]


def test_every_wedge_family_is_on_the_model_list():
    models = {(catalogue.brand_group(r.brand), r.model.lower())
              for r in catalogue.load() if "wedge" in r.types}
    for key in catalogue.load_wedges():
        assert key in models, key


@pytest.mark.parametrize("title,grind", [
    ("Titleist Vokey SM10 Wedge 56.10 S RH", "S"),
    ("Vokey SM10 58-08M Wedge", "M"),
    ("Vokey SM10 Wedge M Grind 60", "M"),
    ("Vokey SM10 Raw 60/04 T", "T"),
    ("Vokey SM10 60 Degree Wedge", None),       # no grind named
    ("Vokey SM10 Wedge 56.10 Q", None),          # not a real SM10 grind
])
def test_grind_is_read_from_titles(title, grind):
    codes = [g["code"] for g in catalogue.wedge_spec("Vokey", "Vokey SM10")["grinds"]]
    assert catalogue.grind_in([title], codes) == grind


def test_titles_that_disagree_give_no_grind():
    assert catalogue.grind_in(["SM10 56.10 S", "SM10 56.08 M"], ["S", "M"]) is None


@pytest.mark.parametrize("deg,cls", [(4, "low"), (6, "low"), (8, "mid"), (10, "mid"),
                                     (12, "high"), (None, None)])
def test_bounce_class(deg, cls):
    assert catalogue.bounce_class(deg) == cls


def test_wedge_clubs_carry_lofts_and_grinds():
    [club] = group_into_clubs([
        _variant("sm10", brand="Vokey", type="wedge", id=1, loft=56.0,
                 grind="S", bounce_deg=10.0),
        _variant("sm10", brand="Vokey", type="wedge", id=2, loft=60.0,
                 grind="M", bounce_deg=8.0, retailer="B"),
    ])
    w = club["wedge"]
    assert w["lofts"] == [46, 62]
    assert w["listed_lofts"] == [56.0, 60.0]
    assert w["listed_grinds"] == ["M", "S"]
    assert w["listed_bounce"] == ["mid"]


def test_non_wedges_have_no_wedge_block():
    [club] = group_into_clubs([_variant("zxi max")])
    assert club["wedge"] is None


# QA round, Dec 11: checked against the makers' own spec pages.

def test_sm10_has_no_l_grind_and_s259_bounce_matches_ping():
    sm10 = {g["code"] for g in catalogue.wedge_spec("Vokey", "Vokey SM10")["grinds"]}
    assert sm10 == {"F", "S", "M", "D", "K", "T"}
    s259 = {g["code"]: g["bounce"] for g in catalogue.wedge_spec("PING", "s259")["grinds"]}
    assert s259["E"] == ["mid"] and s259["B"] == ["mid"] and s259["W"] == ["high"]
    opus = {g["code"] for g in catalogue.wedge_spec("Callaway", "Opus")["grinds"]}
    assert opus == {"S", "W", "C", "T"}


@pytest.mark.parametrize("brand,model,split", [
    ("TaylorMade", "milled grind 4 tw", ("milled grind 4", "TW")),
    ("Vokey", "sm10 m", ("sm10", "M")),
    ("Vokey", "sm10 tour chrome", ("sm10 tour chrome", None)),
    ("Callaway", "opus brushed 10", ("opus brushed 10", None)),
])
def test_a_grind_at_the_end_of_a_wedge_name_is_a_fitting_not_a_club(brand, model, split):
    assert catalogue.split_wedge_grind(brand, model) == split


def test_tw_grind_groups_under_its_wedge():
    clubs = group_into_clubs([
        _variant("milled grind 4", brand="TaylorMade", type="wedge", id=1),
        _variant("milled grind 4 tw", brand="TaylorMade", type="wedge", id=2,
                 retailer="B"),
    ])
    assert len(clubs) == 1


def test_a_shaft_word_is_not_read_as_a_grind():
    assert catalogue.grind_in(["RTZ Tour Rack True Temper S400 Mid Wedge"],
                              ["Mid", "Full", "Low", "Adapt"]) is None
    assert catalogue.grind_in(["TaylorMade MG4 Wedge 56 TW RH"],
                              ["SB", "LB", "HB", "TW"]) == "TW"


@pytest.mark.parametrize("raw,deg", [("56/10", 10.0), ("60/0", None),
                                     ("34/25", None), ("58/4", 4.0)])
def test_only_real_wedge_bounce_is_shown(raw, deg):
    from export_prices import bounce_degrees
    assert bounce_degrees(raw) == deg
