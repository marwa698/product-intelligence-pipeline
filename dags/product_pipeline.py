"""
product_intelligence_pipeline : runs every day (schedule from PIPELINE_SCHEDULE, default @daily).

The 7 steps are the same as before:
    scrape > validate > clean > dedup > load > run_analysis > quality_check

Multi-source: `scrape` reads the ACTIVE rows of the `sources` table (managed from the dashboard
"Sources" page) and scrapes each one. validate / clean / dedup / load are *mapped* tasks: Airflow
creates one task instance per source ("dynamic task mapping"), so one failing source does not stop
the others and the Airflow UI shows every source separately.
"""
import os
import sys
import logging
from datetime import datetime, timedelta

from airflow import DAG
from airflow.providers.standard.operators.python import PythonOperator

sys.path.append("/opt/airflow")  # so Airflow can find the scraper and etl folders

log = logging.getLogger(__name__)


def _task_failure_alert(context):
    from etl.alerts import task_failure_alert
    task_failure_alert(context)


default_args = {
    "owner": "team",
    "retries": 3,
    "retry_delay": timedelta(minutes=2),
    "on_failure_callback": _task_failure_alert,
}


def _tag(info):
    """File-name tag of a source ('s3'); None for the legacy single-source mode."""
    return f"s{info['source_id']}" if info.get("source_id") else None


def _wrap(info):                       # used with .map(): one dict per mapped task instance
    return {"info": info}


# ---------------------------------------------------------------- tasks
def task_scrape(**context):
    from etl.sources import get_active_sources, source_tag, update_source_status
    from scraper.generic_scraper import scrape_source
    from etl.blob_storage import upload_raw

    # SCRAPE_LIMIT=0 (default) = no extra limit (each source has its own max_products).
    # Set e.g. SCRAPE_LIMIT=20 in .env for a fast test run.
    limit = int(os.getenv("SCRAPE_LIMIT", "0") or 0) or None
    results, failed = [], []
    for s in get_active_sources():
        try:
            raw = scrape_source(s, limit=limit, tag=source_tag(s))
            upload_raw(raw)                         # copy of the raw JSON in Azure Blob Storage (skipped if not set)
            results.append({"source_id": s["source_id"], "name": s["name"], "raw_path": raw})
        except Exception as e:                      # one broken website must not stop the others
            log.error("Source '%s' failed: %s", s["name"], e)
            failed.append({"source_id": s["source_id"], "name": s["name"], "error": str(e)[:300]})
            update_source_status(s["source_id"], "failed", str(e))
    ti = context["ti"]
    ti.xcom_push(key="raw_paths", value=[r["raw_path"] for r in results])
    ti.xcom_push(key="failed_sources", value=failed)
    if not results:
        raise RuntimeError(f"No source could be scraped: {failed}")
    return results                                  # -> one mapped task instance per source below


def task_validate(info):
    from etl.clean import validate_raw
    validate_raw(info["raw_path"])
    return info


def task_clean(info):
    from etl.clean import run_cleaning
    clean_path, rejected_path = run_cleaning(info["raw_path"], tag=_tag(info))
    return {**info, "clean_path": clean_path, "rejected_path": rejected_path}


def task_dedup(info):
    from etl.dedup import run_dedup
    return {**info, "dedup_path": run_dedup(info["clean_path"], tag=_tag(info))}


def task_load(info):
    from etl.load import run_load
    n = run_load(info["dedup_path"], source_id=info["source_id"])
    log.info("Source '%s': loaded %s rows", info["name"], n)
    return {**info, "rows_loaded": n}


def task_run_analysis(**context):
    from sqlalchemy import text
    from etl.db import get_engine
    from etl.alerts import check_price_alerts

    engine = get_engine()
    with engine.connect() as conn:
        for view in ["v_price_changes", "v_new_products",
                     "v_removed_products", "v_category_changes"]:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {view}")).scalar()
            log.info("%s: %s rows", view, n)
    check_price_alerts(engine)


def task_quality_check(loaded=None, **context):
    from etl.quality_checks import run_quality_checks
    from etl.run_log import write_run_log, _count_rows
    from etl.sources import update_source_status

    ti = context["ti"]
    loaded = [x for x in (loaded or []) if x]                  # sources that reached the end
    scraped = ti.xcom_pull(task_ids="scrape", key="raw_paths") or []
    failed_sources = ti.xcom_pull(task_ids="scrape", key="failed_sources") or []

    errors, totals = [], {"rows_scraped": 0, "rows_loaded": 0, "rows_rejected": 0}
    for info in loaded:
        try:
            run_quality_checks(info["raw_path"], info["clean_path"], info["rejected_path"],
                               source_id=info["source_id"], tag=_tag(info))
            update_source_status(info["source_id"], "success")
        except Exception as e:                                 # a FAIL check: keep checking the others
            errors.append(f"{info['name']}: {e}")
            update_source_status(info["source_id"], "failed", str(e))
        totals["rows_scraped"] += _count_rows(info["raw_path"], is_json=True) or 0
        totals["rows_rejected"] += _count_rows(info["rejected_path"]) or 0
        totals["rows_loaded"] += info.get("rows_loaded") or 0
    if errors:
        raise Exception("Data quality failed for: " + " | ".join(errors))

    # success = every active source went all the way; otherwise the run is 'partial'
    missing = len(scraped) - len(loaded)
    if failed_sources or missing > 0:
        names = [f["name"] for f in failed_sources] or ["load/clean step"]
        write_run_log(ti, context["dag_run"], "partial",
                      failed_task=("sources: " + ", ".join(names))[:100], totals=totals)
    else:
        write_run_log(ti, context["dag_run"], "success", totals=totals)


# ---------------------------------------------------------------- DAG
with DAG(
    dag_id="product_intelligence_pipeline",
    default_args=default_args,
    description="Scrape (all active sources) -> Clean -> Dedup -> Load -> Analyze -> Quality Check",
    start_date=datetime(2026, 10, 1),
    schedule=os.getenv("PIPELINE_SCHEDULE", "@daily"),
    catchup=False,
    tags=["capstone", "etl"],
) as dag:
    scrape = PythonOperator(task_id="scrape", python_callable=task_scrape)

    validate = PythonOperator.partial(task_id="validate", python_callable=task_validate) \
        .expand(op_kwargs=scrape.output.map(_wrap))
    clean = PythonOperator.partial(task_id="clean", python_callable=task_clean) \
        .expand(op_kwargs=validate.output.map(_wrap))
    dedup = PythonOperator.partial(task_id="dedup", python_callable=task_dedup) \
        .expand(op_kwargs=clean.output.map(_wrap))
    # the staging table is shared: only one load at a time (the code also takes a MySQL lock)
    load = PythonOperator.partial(task_id="load", python_callable=task_load,
                                  max_active_tis_per_dag=1) \
        .expand(op_kwargs=dedup.output.map(_wrap))

    run_analysis = PythonOperator(task_id="run_analysis", python_callable=task_run_analysis,
                                  trigger_rule="all_done")
    quality_check = PythonOperator(task_id="quality_check", python_callable=task_quality_check,
                                   op_kwargs={"loaded": load.output}, trigger_rule="all_done")

    load >> run_analysis >> quality_check
