"""The logging requirements of the brief, each checked against a real run.

The brief asks the log to record, at minimum: each input file processed;
row/well counts in AND out of each step; every data correction; every QC
decision; errors with enough context (file, plate, well) to act on.
test_logging_completeness.py checks corrections and QC decisions against the
database. This file checks the rest, plus two properties added after a
review found them missing:

  * every line says which run wrote it (run_id, run_kind), so two builds can
    never be read as one;
  * an app PREVIEW -- a build whose result is thrown away -- writes one
    summary line and nothing else. Before this, a cancelled preview left a
    "data correction" line in the log for a change that was never made.

Each test runs the pipeline into a scratch folder, never the real logs/.
"""

from __future__ import annotations

import json
import logging

import pytest

from pipeline import logging_setup, paths, run

INPUT_FILES = {
    "model_registry.csv", "plate_layouts.xlsx", "run_sheet.csv",
    "bench_notes.md", "annotations.yaml",
    "LS9_20261106_1402.txt", "LS9_20261107_1015.txt", "LS9_20261107_1048.txt",
}
STAGES = {"parse_registry", "parse_layouts", "parse_reader", "parse_run_sheet",
          "replay_ledger", "resolve_reads", "transform", "qc", "fit", "load"}


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PIPELINE_LOG", tmp_path / "pipeline.jsonl")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    root = logging.getLogger()
    saved, level = list(root.handlers), root.level
    yield tmp_path
    for handler in list(root.handlers):
        if handler not in saved:
            root.removeHandler(handler)
            handler.close()
    for handler in saved:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(level)


def _log() -> list[dict]:
    return [json.loads(line) for line in
            paths.PIPELINE_LOG.read_text(encoding="utf-8").splitlines()
            if line.strip()]


@pytest.fixture
def pipeline_log(scratch):
    assert run.main() == 0
    return _log()


def test_every_input_file_has_its_own_line(pipeline_log):
    seen = {r["file"] for r in pipeline_log if r.get("event") == "input_file"}
    assert seen == INPUT_FILES


def test_every_input_file_line_counts_what_came_in_and_out(pipeline_log):
    for row in (r for r in pipeline_log if r.get("event") == "input_file"):
        keys = set(row)
        assert any(k.endswith("_in") for k in keys), row["file"]
        assert any(k.endswith("_out") for k in keys) or "lines_flagged" in keys, \
            row["file"]


def test_every_stage_logs_counts_in_and_out(pipeline_log):
    stages = {r["stage"]: r for r in pipeline_log
              if r["message"] == "stage complete"}
    assert set(stages) == STAGES
    for name, row in stages.items():
        assert any(k.endswith("_in") for k in row), f"{name}: no 'in' count"
        assert any(k.endswith("_out") or k in ("events_applied",
                                               "reads_counted", "passed")
                   for k in row), f"{name}: no 'out' count"


def test_every_correction_names_its_plate_and_file_as_fields(pipeline_log):
    corrections = [r for r in pipeline_log if r.get("event") == "data_correction"]
    assert len(corrections) == 51
    for row in corrections:
        assert row["plate"].startswith("MC384-"), row["entity_key"]
        assert row["file"] in INPUT_FILES, row["citation"]
        if row["entity"] == "well":
            assert f"{row['plate']}:{row['well']}" == row["entity_key"]


def _stage(log, name):
    return next(r for r in log
                if r["message"] == "stage complete" and r["stage"] == name)


def test_wells_in_and_out_of_transform_agree(pipeline_log):
    transform = _stage(pipeline_log, "transform")
    assert transform["wells_in"] == transform["wells_out"] == 2688


def test_load_writes_every_row_it_is_given(pipeline_log):
    load = _stage(pipeline_log, "load")
    assert load["rows_in"] == load["rows_out"] > 0


def test_context_is_in_fields_not_only_in_the_message(pipeline_log):
    """A reader filtering on plate or file must find these lines."""
    parsed = [r for r in pipeline_log if r["message"] == "parsed plate"]
    assert len(parsed) == 7
    assert all(r.get("file") and r.get("plate") for r in parsed)
    tokens = [r for r in pipeline_log if r["message"] == "token well"]
    assert tokens and all(r.get("plate") and r.get("well") for r in tokens)
    # No line still carries printf-style context in its text.
    assert not [r["message"] for r in pipeline_log
                if "%s" in r["message"] or "%d" in r["message"]
                or "=%" in r["message"]]


def test_every_line_names_the_run_that_wrote_it(pipeline_log):
    ids = {r.get("run_id") for r in pipeline_log}
    assert len(ids) == 1 and None not in ids
    assert {r.get("run_kind") for r in pipeline_log} == {"pipeline"}


def test_a_preview_writes_one_line_and_no_corrections(scratch):
    from app import engine
    saved = engine._configured
    engine._configured = False
    try:
        engine.rebuild()                          # a real build: fresh log
        before = _log()
        engine.build()                            # the "before" half of a preview
        engine.build(extra_exclusions=[{          # the "after" half, then Cancel
            "event": "exclude_well", "plate_barcode": "MC384-10233",
            "well": "G5", "reason": "bubble in well", "operator": "QA"}])
        after = _log()
    finally:
        engine._configured = saved

    added = after[len(before):]
    assert len(added) == 1, [r["message"] for r in added]
    assert added[0]["run_kind"] == "preview" and added[0]["preview_summary"]
    corrections = [r for r in after if r.get("event") == "data_correction"]
    assert len(corrections) == len(
        [r for r in before if r.get("event") == "data_correction"])
    assert not [r for r in after if r.get("rule") == "manual_exclude_well"], \
        "a cancelled preview left a correction in the log"


def test_an_app_rebuild_starts_a_fresh_log(scratch):
    from app import engine
    saved = engine._configured
    engine._configured = False
    try:
        engine.rebuild()
        first = {r["run_id"] for r in _log()}
        engine.rebuild()
        second = _log()
    finally:
        engine._configured = saved
    assert {r["run_id"] for r in second}.isdisjoint(first)
    assert {r["run_kind"] for r in second} == {"app_rebuild"}


def test_opening_the_app_does_not_wipe_the_pipeline_log(scratch):
    """The app appends; only a real build starts the file afresh."""
    assert run.main() == 0
    n = len(_log())
    logging_setup.configure(level=logging.INFO, file_mode="a")
    logging.getLogger("x").info("app opened")
    assert len(_log()) == n + 1
