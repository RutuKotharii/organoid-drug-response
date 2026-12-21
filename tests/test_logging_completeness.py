"""Every correction in the database must also appear in the log.

Challenge 1 requires every data correction to be logged and warns that
silent fixes count against you even when the result is correct. That is an
easy requirement to satisfy on the corrections you happen to think about and
quietly fail on the rest: at one point 48 of 51 corrections reached the
database with no log line, because only the narratively interesting ones had
a hand-written log call beside them.

Counting both sides and comparing is the only check that cannot be fooled by
good intentions.
"""

from __future__ import annotations

import json

import pytest

from pipeline import paths

LOG = paths.LOGS / "pipeline.jsonl"
DB = paths.OUTPUTS / "organoid.duckdb"


def _require_artifacts():
    if not LOG.exists() or not DB.exists():
        pytest.skip("pipeline has not been run in this container")


def _log_rows() -> list[dict]:
    rows = []
    for line in LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pytest.fail(f"log line is not valid JSON: {line[:120]}")
    return rows


def test_log_is_machine_readable_json_lines():
    _require_artifacts()
    rows = _log_rows()
    assert rows, "the log is empty"
    for row in rows:
        assert "ts" in row and "level" in row and "message" in row


def test_every_database_correction_was_logged():
    _require_artifacts()
    duckdb = pytest.importorskip("duckdb")

    con = duckdb.connect(str(DB), read_only=True)
    in_db = con.execute("select count(*) from corrections").fetchone()[0]
    logged = [r for r in _log_rows() if r.get("event") == "data_correction"]

    assert in_db > 0, "no corrections were made at all; this test is vacuous"
    assert len(logged) == in_db, (
        f"{in_db} corrections in the database but {len(logged)} logged — "
        f"{in_db - len(logged)} silent fixes")


def test_logged_corrections_carry_enough_context_to_act_on():
    """A log line nobody can act on is not a record of anything."""
    _require_artifacts()
    logged = [r for r in _log_rows() if r.get("event") == "data_correction"]
    assert logged

    for row in logged:
        for field in ("entity", "entity_key", "field", "old_value",
                      "new_value", "rule", "reason"):
            assert field in row, f"{field} missing from {row.get('rule')}"
        assert row["entity_key"], "a correction with no subject"
        assert row["reason"], f"{row['rule']} gives no reason"


def test_unverified_corrections_are_logged_louder_than_verified_ones():
    """Use log levels sensibly: an unconfirmed change must stand out."""
    _require_artifacts()
    logged = [r for r in _log_rows() if r.get("event") == "data_correction"]

    for row in logged:
        expected = "INFO" if row.get("verified", True) else "WARNING"
        assert row["level"] == expected, (
            f"{row['entity_key']} verified={row.get('verified')} "
            f"logged at {row['level']}")


def test_each_reader_export_and_pipeline_stage_is_logged():
    """The spec asks for each input file and counts in/out of each step."""
    _require_artifacts()
    rows = _log_rows()
    text = " ".join(r.get("message", "") + " " + str(r.get("file", ""))
                    for r in rows)
    for name in ("LS9_20261106_1402.txt", "LS9_20261107_1015.txt",
                 "LS9_20261107_1048.txt"):
        assert name in text, f"{name} was processed but never logged"

    stages = {r.get("stage") for r in rows if r.get("message") == "stage complete"}
    for stage in ("parse_run_sheet", "transform", "fit"):
        assert stage in stages, f"stage {stage} logged no completion"


def test_every_plate_gets_a_logged_qc_decision():
    _require_artifacts()
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(str(DB), read_only=True)
    n_reads = con.execute("select count(*) from plate_qc").fetchone()[0]

    decisions = [r for r in _log_rows()
                 if r.get("message", "").startswith("plate QC decision")]
    assert len(decisions) == n_reads, (
        f"{n_reads} QC verdicts stored but {len(decisions)} logged")
