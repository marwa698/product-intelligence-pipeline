"""Data-quality checks: each rule, the FAIL gate and the log file/table."""
import pandas as pd
import pytest
from sqlalchemy import text

import etl.db
from etl import quality_checks as qc

COLS = ["product_name", "category", "price", "currency", "rating", "availability",
        "product_url", "scraped_at"]


def _clean(n=20, **override):
    df = pd.DataFrame({"product_name": [f"B{i}" for i in range(n)], "category": "Fiction",
                       "price": 10.0, "currency": "GBP", "rating": 3, "availability": "In stock",
                       "product_url": [f"u{i}" for i in range(n)], "scraped_at": "2026-10-14 10:00:00"})
    for k, v in override.items():
        df[k] = v
    return df[COLS]


def test_row_count_thresholds():
    assert qc.check_row_count(100, 95)[1] == "PASS"
    assert qc.check_row_count(100, 80)[1] == "FAIL"


def test_rejected_ratio_pass_warn_fail():
    assert qc.check_rejected_ratio(98, 2)[1] == "PASS"
    assert qc.check_rejected_ratio(93, 7)[1] == "WARN"
    assert qc.check_rejected_ratio(80, 20)[1] == "FAIL"


def test_individual_rules_catch_bad_data():
    assert qc.check_no_negative_prices(_clean(price=-1))[1] == "FAIL"
    assert qc.check_rating_range(_clean(rating=9))[1] == "FAIL"
    assert qc.check_no_duplicates(_clean(product_url="same"))[1] == "FAIL"
    assert qc.check_null_pct(_clean(price=None))[1] == "FAIL"
    assert qc.check_null_pct(_clean())[1] == "PASS"


def test_currency_check():
    assert qc.check_currency(_clean())[1] == "PASS"
    assert qc.check_currency(_clean(currency="EGP"), "egp")[1] == "PASS"
    assert qc.check_currency(_clean(currency="GBP"), "EGP")[1] == "FAIL"      # wrong currency for this warehouse
    mixed = _clean(4)
    mixed.loc[0, "currency"] = "EGP"
    assert qc.check_currency(mixed)[1] == "FAIL"                              # two currencies in one file


@pytest.fixture()
def files(tmp_path, monkeypatch, test_engine):
    monkeypatch.chdir(tmp_path)                           # logs/ goes to the temp folder
    monkeypatch.setattr(etl.db, "get_engine", lambda: test_engine)
    with test_engine.begin() as c:
        c.execute(text("DELETE FROM etl_quality_log"))
    raw = tmp_path / "raw.json"
    _clean(20).to_json(raw, orient="records")
    rej = tmp_path / "rej.csv"
    pd.DataFrame(columns=COLS).to_csv(rej, index=False)
    return raw, tmp_path / "clean.csv", rej


def test_run_quality_checks_all_pass_and_logged(files, test_engine):
    raw, clean, rej = files
    _clean(20).to_csv(clean, index=False)
    results = qc.run_quality_checks(str(raw), str(clean), str(rej))
    assert [r[1] for r in results] == ["PASS"] * 7
    with test_engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM etl_quality_log")).scalar() == 7


def test_run_quality_checks_raises_on_fail(files):
    raw, clean, rej = files
    _clean(20, price=0).to_csv(clean, index=False)
    with pytest.raises(Exception, match="Data quality failed"):
        qc.run_quality_checks(str(raw), str(clean), str(rej))
