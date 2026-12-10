"""Tests for etl/text.py - the cases come from the real Samsung Egypt data."""
import pandas as pd

from etl import clean as C
from etl.text import clean_text, normalize_product_name

LRM = "\u200e"


def test_html_entity_lrm_and_size():
    raw = '&lrm;98"&lrm; Crystal UHD U9000H 4K Samsung Vision AI Smart TV (2026)'
    assert normalize_product_name(raw) == "98 بوصة Crystal UHD U9000H 4K Samsung Vision AI Smart TV (2026)"


def test_real_invisible_characters_one_or_many():
    assert normalize_product_name(f'{LRM}55"{LRM} Neo QLED QN70H 4K') == "55 بوصة Neo QLED QN70H 4K"
    assert normalize_product_name(f'{LRM}{LRM}65"{LRM}{LRM} OLED S95H 4K') == "65 بوصة OLED S95H 4K"
    assert normalize_product_name(f'{LRM}{LRM}{LRM}85"{LRM}{LRM}{LRM} Mini LED M70H') == "85 بوصة Mini LED M70H"
    assert normalize_product_name(f'{LRM}85" Crystal UHD U8000H') == "85 بوصة Crystal UHD U8000H"


def test_question_marks_that_stand_for_lost_marks():
    assert normalize_product_name('?55"? Neo QLED QN70H') == "55 بوصة Neo QLED QN70H"
    assert normalize_product_name('??65"?? OLED S95H') == "65 بوصة OLED S95H"


def test_several_sizes_glued_together_keep_the_first_number():
    assert normalize_product_name(f'{LRM}43"{LRM} 98"{LRM} Mini LED M60H') == "43 بوصة Mini LED M60H"


def test_other_size_spellings():
    assert normalize_product_name("85 inch Crystal UHD") == "85 بوصة Crystal UHD"
    assert normalize_product_name("75″ QLED") == "75 بوصة QLED"
    assert normalize_product_name("85 بوصة QLED") == "85 بوصة QLED"


def test_normal_names_are_not_touched():
    assert normalize_product_name("A Light in the Attic") == "A Light in the Attic"
    assert normalize_product_name("  Tom &amp; Jerry  ") == "Tom & Jerry"
    assert normalize_product_name("AT&T Phone &copy test") == "AT&T Phone &copy test"   # only "&name;" is decoded


def test_missing_values():
    assert normalize_product_name(None) is None
    assert normalize_product_name(pd.NA) is None
    assert clean_text("   ") is None


def test_clean_keeps_acronyms_in_category_and_fixes_name():
    df = pd.DataFrame([{
        "product_name": '&lrm;43"&lrm; Mini LED M60H Full HD Smart TV (2026)', "category": "TVs",
        "price": "EGP 34,999.00", "rating": None, "availability": "In stock",
        "product_url": "https://www.samsung.com/eg/tvs/x/", "scraped_at": "2026-12-09T10:00:00"}])
    out = C.clean(df)
    assert out.loc[0, "category"] == "TVs"
    assert out.loc[0, "product_name"] == "43 بوصة Mini LED M60H Full HD Smart TV (2026)"


def test_category_case_rules():
    assert C._title_case("poetry") == "Poetry"
    assert C._title_case("TVs") == "TVs"
    assert C._title_case("historical fiction") == "Historical Fiction"
    assert C._title_case("OLED TVs") == "OLED TVs"
