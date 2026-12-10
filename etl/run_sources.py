"""
Run the full pipeline for the saved sources WITHOUT Airflow.

    python -m etl.run_sources                    # every active source
    python -m etl.run_sources --source-id 3      # one source
    python -m etl.run_sources --limit 20         # at most 20 products per source (quick test)

The dashboard "Scrape now" button uses run_one(). Airflow runs the same steps as separate tasks.
"""
import argparse
import sys

import pandas as pd

from etl.clean import run_cleaning, validate_raw
from etl.dedup import run_dedup
from etl.load import run_load
from etl.quality_checks import run_quality_checks
from etl.sources import get_active_sources, list_sources, source_tag, update_source_status
from scraper.generic_scraper import scrape_source


def run_one(source, limit=None):
    """scrape -> validate -> clean -> dedup -> load -> quality for ONE source. Returns a summary dict."""
    sid, tag = source.get("source_id"), source_tag(source)
    try:
        raw = scrape_source(source, limit=limit, tag=tag)
        validate_raw(raw)
        clean_path, rejected_path = run_cleaning(raw, tag=tag)
        dedup_path = run_dedup(clean_path, tag=tag)
        loaded = run_load(dedup_path, source_id=sid)
        run_quality_checks(raw, clean_path, rejected_path, source_id=sid, tag=tag)
    except Exception as e:
        update_source_status(sid, "failed", str(e))
        raise
    update_source_status(sid, "success")
    return {"source_id": sid, "name": source["name"], "raw_path": raw,
            "rows_scraped": len(pd.read_json(raw, dtype=False, convert_dates=False)),
            "rows_rejected": len(pd.read_csv(rejected_path)), "rows_loaded": loaded}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-id", type=int)
    ap.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    sources = [s for s in list_sources() if s["source_id"] == args.source_id] if args.source_id else get_active_sources()
    failed = 0
    for s in sources:
        try:
            print("OK  ", run_one(s, limit=args.limit))
        except Exception as e:
            failed += 1
            print(f"FAIL {s['name']}: {e}")
    return 1 if failed or not sources else 0


if __name__ == "__main__":
    sys.exit(main())
