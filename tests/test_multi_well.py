"""Excluding and restoring several wells in one action.

The case that motivated it is in this dataset: row P of MC384-10234 is 24
wells with one physical cause. Recording that as 24 separate actions invites
24 slightly different reasons and a missed well.

Agreed rules, each pinned here:
  * one reason, one preview, one confirmation for the whole batch;
  * ALL OR NOTHING: if any well in the batch is invalid nothing is recorded,
    and the message names every offending well;
  * each well is still its own ledger event, sharing a batch_id, so replay,
    the audit trail and single-well restore work as they always did.
"""

from __future__ import annotations

import duckdb
import pytest

from pipeline import database, ledger, paths, run, validation

PLATE = "MC384-10233"
WELLS_ON_PLATE = [f"{r}{c}" for r in "ABCDEFGHIJKLMNOP" for c in range(1, 25)]


def _exclude(wells, **over):
    kwargs = dict(plate_barcode=PLATE, wells=wells,
                  reason="bubble or meniscus", initials="QA",
                  known_plates=[PLATE], wells_on_plate=WELLS_ON_PLATE,
                  already_excluded=["A1"], batch_id="b1234567")
    kwargs.update(over)
    return validation.validate_exclusions(**kwargs)


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def test_a_batch_becomes_one_event_per_well_sharing_a_batch_id():
    result = _exclude(["G5", "G6", "G7"])
    assert result.ok, result.messages()
    events = result.value["events"]
    assert [e["well"] for e in events] == ["G5", "G6", "G7"]
    assert {e["batch_id"] for e in events} == {"b1234567"}
    assert {e["reason"] for e in events} == {"bubble or meniscus"}
    assert {e["event"] for e in events} == {"exclude_well"}


def test_a_single_well_carries_no_batch_id():
    """A batch of one is just an exclusion; nothing to restore together."""
    events = _exclude(["G5"]).value["events"]
    assert len(events) == 1 and "batch_id" not in events[0]


def test_one_bad_well_refuses_the_whole_batch_and_is_named():
    result = _exclude(["G5", "A1", "Z99", "G6"])
    assert not result.ok
    assert result.value == {}, "nothing may be recorded from a refused batch"
    messages = " ".join(result.messages())
    assert "A1" in messages and "Z99" in messages
    assert "G5:" not in messages and "G6:" not in messages


def test_a_missing_reason_is_reported_once_not_once_per_well():
    result = _exclude(["G5", "G6", "G7"], reason="")
    reason_problems = [p for p in result.problems if p.field == "reason"]
    assert len(reason_problems) == 1


def test_an_empty_selection_is_refused():
    assert not _exclude([]).ok


def test_picking_the_same_well_twice_records_it_once():
    events = _exclude(["G5", "G5", "G6"]).value["events"]
    assert [e["well"] for e in events] == ["G5", "G6"]


def test_restore_can_span_plates_and_refuses_wells_not_excluded():
    excluded = {PLATE: ["G5", "G6"], "MC384-10235": ["B2"]}
    ok = validation.validate_unexclusions(
        items=[(PLATE, "G5"), ("MC384-10235", "B2")],
        reason="re-checked, the wells are clean", initials="QA",
        known_plates=[PLATE, "MC384-10235"], currently_excluded=excluded,
        batch_id="r7654321")
    assert ok.ok, ok.messages()
    assert {e["batch_id"] for e in ok.value["events"]} == {"r7654321"}

    bad = validation.validate_unexclusions(
        items=[(PLATE, "G5"), (PLATE, "H9")],
        reason="re-checked, the wells are clean", initials="QA",
        known_plates=[PLATE], currently_excluded=excluded)
    assert not bad.ok
    assert any("H9" in m for m in bad.messages())


# --------------------------------------------------------------------------
# through the pipeline
# --------------------------------------------------------------------------

@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    return tmp_path


def _load(built):
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay)
    return duckdb.connect(str(paths.CURATED_DB), read_only=True)


def test_a_whole_row_excluded_in_one_batch_is_applied_and_restorable(scratch):
    row_g = [f"G{c}" for c in range(1, 25)]
    for event in _exclude(row_g, already_excluded=[]).value["events"]:
        ledger.append(event)

    built = run.build()
    plate = next(p for p in built.plates if p.plate_barcode == PLATE)
    assert all(w.is_excluded for w in plate.wells if w.well_row == "G")

    con = _load(built)
    try:
        batches = con.execute(
            "SELECT batch_id, count(*) FROM manual_exclusions_current "
            "GROUP BY batch_id").fetchall()
        assert batches == [("b1234567", 24)]
    finally:
        con.close()

    # Restore the batch, one event per well, as the app does.
    restore = validation.validate_unexclusions(
        items=[(PLATE, w) for w in row_g],
        reason="re-checked, the wells are clean", initials="QA",
        known_plates=[PLATE], currently_excluded={PLATE: row_g},
        batch_id="r7654321")
    for event in restore.value["events"]:
        ledger.append(event)
    built = run.build()
    plate = next(p for p in built.plates if p.plate_barcode == PLATE)
    assert not any(w.is_excluded for w in plate.wells if w.well_row == "G")

    con = _load(built)
    try:
        assert con.execute("SELECT count(*) FROM manual_exclusions_current"
                           ).fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM audit_log"
                           ).fetchone()[0] == 48, "both batches stay in history"
    finally:
        con.close()


def test_one_well_of_a_batch_can_still_be_restored_on_its_own(scratch):
    for event in _exclude(["G5", "G6", "G7"],
                          already_excluded=[]).value["events"]:
        ledger.append(event)
    ledger.append({"event": "unexclude_well", "plate_barcode": PLATE,
                   "well": "G6", "reason": "re-checked, this one is clean",
                   "operator": "QA"})
    assert set(ledger.replay().excluded_wells(PLATE)) == {"G5", "G7"}
