"""Run the whole ETL locally (no Airflow):  python -m etl.run_etl data/raw/products_2026-10-15.json [--source-id 1]"""
import argparse

from etl.clean import validate_raw, run_cleaning
from etl.dedup import run_dedup
from etl.load import run_load

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("raw_path")
    ap.add_argument("--source-id", type=int, default=None, help="attach the products to a source")
    args = ap.parse_args()
    tag = f"s{args.source_id}" if args.source_id else None
    validate_raw(args.raw_path)
    clean_path, rejected_path = run_cleaning(args.raw_path, tag=tag)
    dedup_path = run_dedup(clean_path, tag=tag)
    print(f"Loaded {run_load(dedup_path, source_id=args.source_id)} rows")
