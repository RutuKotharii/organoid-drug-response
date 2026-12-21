"""Flagging a well: doubt recorded, nothing dropped.

The brief asks that a technician can "flag or exclude individual wells". A
flag is for the well a scientist is unsure about but not prepared to drop --
before flagging existed, that doubt simply went unrecorded.

The contract pinned here:
  * a flag changes NO reported number: the well stays in normalization, QC
    and every fit;
  * flags and exclusions are separate histories: flagging an excluded well
    never hides its exclusion, and clearing a flag never restores a well;
  * the same rules as everything else -- a person, a reason, all or nothing,
    append-only, survives a rebuild.
"""

from __future__ import annotations

import duckdb
import pytest

from pipeline import database, ledger, paths, run, validation

PLATE = "MC384-10233"
WELLS_ON_PLATE = [f"{r}{c}" for r in "ABCDEFGHIJKLMNOP" for c in range(1, 25)]


def _flags(wells, **over):
    kwargs = dict(plate_barcode=PLATE, wells=wells,
                  reason="meniscus looked odd", initials="QA",
                  known_plates=[PLATE], wells_on_plate=WELLS_ON_PLATE,
                  currently_flagged=["A1"], batch_id="f1234567")
    kwargs.update(over)
    return validation.validate_flags(**kwargs)


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def test_a_flag_batch_is_one_flag_event_per_well():
    result = _flags(["G5", "G6"])
    assert result.ok, result.messages()
    assert [e["event"] for e in result.value["events"]] == ["flag_well"] * 2
    assert {e["batch_id"] for e in result.value["events"]} == {"f1234567"}


def test_a_flag_needs_a_reason_and_initials():
    assert not _flags(["G5"], reason="").ok
    assert not _flags(["G5"], initials="").ok


def test_flagging_an_already_flagged_well_refuses_the_batch():
    result = _flags(["G5", "A1"])
    assert not result.ok and result.value == {}
    assert any("A1" in m for m in result.messages())


def test_clearing_a_flag_that_is_not_there_is_refused():
    result = validation.validate_unflags(
        items=[(PLATE, "G5")], reason="looks fine on re-read",
        initials="QA", known_plates=[PLATE],
        currently_flagged={PLATE: ["A1"]})
    assert not result.ok


# --------------------------------------------------------------------------
# replay and pipeline
# --------------------------------------------------------------------------

@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    return tmp_path


def _append(event, well, reason="meniscus looked odd"):
    return ledger.append({"event": event, "plate_barcode": PLATE,
                          "well": well, "reason": reason, "operator": "QA"})


def _numbers(built):
    return ({(c.model_id, c.compound): (c.ic50_um, c.emax_viability_pct, c.auc)
             for c in built.curves},
            {(p.plate_barcode, str(p.read.read_time)): q.z_prime
             for p, q in built.qc_results})


def test_a_flag_changes_no_reported_number(scratch):
    """The defining property: flag a vehicle well -- the most consequential
    well there is, since excluding one moves eight curves -- and nothing
    moves."""
    baseline = _numbers(run.build())
    _append("flag_well", "A1")          # a vehicle well on LAYOUT-A
    built = run.build()
    assert _numbers(built) == baseline
    plate = next(p for p in built.plates if p.plate_barcode == PLATE)
    assert not next(w for w in plate.wells if w.well == "A1").is_excluded


def test_flags_and_exclusions_are_separate_histories(scratch):
    _append("exclude_well", "G5", "bubble in well")
    _append("flag_well", "G5")
    state = ledger.replay()
    assert "G5" in state.excluded_wells(PLATE)
    assert "G5" in state.well_flags[PLATE]

    _append("unflag_well", "G5", "looks fine on re-read")
    state = ledger.replay()
    assert "G5" in state.excluded_wells(PLATE), \
        "clearing a flag must not restore an excluded well"
    assert PLATE not in state.well_flags


def test_a_later_flag_does_not_hide_an_exclusion_in_the_database(scratch):
    """The trap: both views rank 'latest event per well'. If they ranked
    across both kinds, a flag recorded after an exclusion would make the
    exclusion disappear from manual_exclusions_current."""
    _append("exclude_well", "G5", "bubble in well")
    _append("flag_well", "G5")
    built = run.build()
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay)
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        assert con.execute("SELECT well FROM manual_exclusions_current"
                           ).fetchall() == [("G5",)]
        assert con.execute("SELECT well, reason FROM well_flags_current"
                           ).fetchall() == [("G5", "meniscus looked odd")]
        assert con.execute(
            "SELECT new_value FROM audit_log WHERE action = 'flag_well'"
        ).fetchall() == [("flagged",)]
    finally:
        con.close()


def test_a_flag_never_enters_the_corrections_table(scratch):
    """Corrections are changes to data. A flag is not one."""
    baseline = len(run.build().corrections)
    _append("flag_well", "G5")
    assert len(run.build().corrections) == baseline
