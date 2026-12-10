"""
etl/run_log.py - writes one row per DAG run into pipeline_run_log (feeds the Pipeline Health page).

write_run_log(ti, dag_run, status, failed_task=None)
    Called from the Airflow DAG:
      * status="success" at the end of the last task (quality_check)
      * status="failed"  from the on_failure_callback of whichever task failed
    The table has UNIQUE(dag_run_id) and we use ON DUPLICATE KEY UPDATE, so writing twice for
    the same run is safe (idempotent). Failures here are logged and never crash the pipeline.
"""
import logging
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import text

from etl.db import get_engine

log = logging.getLogger(__name__)

UPSERT = text("""
    INSERT INTO pipeline_run_log
        (dag_run_id, start_time, end_time, duration_sec, status, failed_task,
         rows_scraped, rows_loaded, rows_rejected)
    VALUES
        (:dag_run_id, :start_time, :end_time, :duration_sec, :status, :failed_task,
         :rows_scraped, :rows_loaded, :rows_rejected)
    ON DUPLICATE KEY UPDATE
        end_time = VALUES(end_time), duration_sec = VALUES(duration_sec),
        status = VALUES(status), failed_task = VALUES(failed_task),
        rows_scraped = VALUES(rows_scraped), rows_loaded = VALUES(rows_loaded),
        rows_rejected = VALUES(rows_rejected)
""")


def _count_rows(path, is_json=False):
    try:
        return len(pd.read_json(path, dtype=False, convert_dates=False)) if is_json else len(pd.read_csv(path))
    except Exception:
        return None


def _utc_naive(dt):
    """MySQL DATETIME has no timezone: store everything as naive UTC."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def build_row(ti, dag_run, status, failed_task=None, now=None, totals=None):
    now = _utc_naive(now) or datetime.now(timezone.utc).replace(tzinfo=None)
    start = _utc_naive(getattr(dag_run, "start_date", None)) or now

    def pull(task_id, key):
        try:
            return ti.xcom_pull(task_ids=task_id, key=key)
        except Exception:
            return None

    raw, rejected = pull("scrape", "raw_path"), pull("clean", "rejected_path")
    raw_paths = pull("scrape", "raw_paths")          # multi-source: one raw file per source
    if raw is None and raw_paths:
        counts = [_count_rows(p, is_json=True) for p in raw_paths]
        raw_rows = sum(c for c in counts if c) if any(c is not None for c in counts) else None
    else:
        raw_rows = _count_rows(raw, is_json=True) if raw else None
    row = {
        "dag_run_id": dag_run.run_id,
        "start_time": start,
        "end_time": now,
        "duration_sec": max(0, int((now - start).total_seconds())),
        "status": status,
        "failed_task": failed_task,
        "rows_scraped": raw_rows,
        "rows_loaded": pull("load", "rows_loaded"),
        "rows_rejected": _count_rows(rejected) if rejected else None,
    }
    if totals:                                       # the final task knows the exact totals
        row.update({k: totals[k] for k in ("rows_scraped", "rows_loaded", "rows_rejected") if k in totals})
    return row


def write_run_log(ti, dag_run, status="success", failed_task=None, engine=None, totals=None):
    try:
        row = build_row(ti, dag_run, status, failed_task, totals=totals)
        with (engine or get_engine()).begin() as conn:
            conn.execute(UPSERT, row)
        return row
    except Exception as e:
        log.error("Could not write pipeline_run_log: %s", e)
        return None


# kept for backward compatibility with the old DAG name
def write_run_log_from_task(ti, dag_run, status="success"):
    return write_run_log(ti, dag_run, status)
