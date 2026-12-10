"""pipeline_run_log: success row, failed row, and idempotent upsert (feeds the Pipeline Health page)."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from sqlalchemy import text

from etl.run_log import build_row, write_run_log


class FakeTI:
    def __init__(self, values):
        self.values = values

    def xcom_pull(self, task_ids=None, key=None):
        return self.values.get((task_ids, key))


def _files(tmp_path):
    raw = tmp_path / "raw.json"
    pd.DataFrame({"a": range(10)}).to_json(raw, orient="records")
    rej = tmp_path / "rej.csv"
    pd.DataFrame({"a": [1, 2]}).to_csv(rej, index=False)
    return str(raw), str(rej)


def _ti(tmp_path, loaded=8):
    raw, rej = _files(tmp_path)
    return FakeTI({("scrape", "raw_path"): raw, ("clean", "rejected_path"): rej,
                   ("load", "rows_loaded"): loaded})


def _dag_run(run_id="manual__1"):
    return SimpleNamespace(run_id=run_id,
                           start_date=datetime(2026, 11, 15, 15, 20, tzinfo=timezone.utc))


def test_build_row_counts_and_duration(tmp_path):
    now = datetime(2026, 11, 15, 15, 50, tzinfo=timezone.utc)
    row = build_row(_ti(tmp_path), _dag_run(), "success", now=now)
    assert (row["rows_scraped"], row["rows_loaded"], row["rows_rejected"]) == (10, 8, 2)
    assert row["duration_sec"] == 30 * 60
    assert row["status"] == "success"


def test_success_then_failure_keeps_one_row_per_run(test_engine, tmp_path):
    with test_engine.begin() as c:
        c.execute(text("DELETE FROM pipeline_run_log"))
    ti, run = _ti(tmp_path), _dag_run("run_A")

    write_run_log(ti, run, "success", engine=test_engine)
    write_run_log(ti, run, "success", engine=test_engine)          # same run again: no new row
    write_run_log(ti, _dag_run("run_B"), "failed", failed_task="load", engine=test_engine)

    with test_engine.connect() as c:
        rows = {r.dag_run_id: r for r in c.execute(text("SELECT * FROM pipeline_run_log"))}
    assert set(rows) == {"run_A", "run_B"}
    assert rows["run_A"].status == "success" and rows["run_A"].failed_task is None
    assert rows["run_B"].status == "failed" and rows["run_B"].failed_task == "load"


def test_write_run_log_never_raises():
    class BrokenEngine:
        def begin(self):
            raise RuntimeError("db down")
    assert write_run_log(FakeTI({}), _dag_run(), "success", engine=BrokenEngine()) is None
