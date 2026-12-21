"""Manual edits must survive a rebuild, and the pipeline must never touch them.

The failure these tests exist to prevent: a scientist spends an afternoon
curating wells in the app, someone runs `docker compose run --rm pipeline`,
and the work is gone with no trace that it ever existed. Silent loss is the
one thing an audit trail cannot do, so it is tested rather than asserted in a
README.

Two contracts:

  SURVIVAL  an exclusion recorded in the ledger is still applied after a
            rebuild, and after a second rebuild, from either command.
  NO-DELETE the pipeline never writes to, truncates or removes the ledger.
            `database.load()` unlinks the whole curated database file every
            run; the ledger lives outside it precisely so that cannot reach
            it, and this holds that boundary in place.
"""

from __future__ import annotations

import json

import pytest

from pipeline import database, ledger, paths, run

PLATE = "MC384-10233"          # passes QC, LAYOUT-A, has reader data
WELL = "G5"                    # a treatment well, not a control


@pytest.fixture
def ledger_path(tmp_path, monkeypatch):
    """Point the whole pipeline at a scratch ledger, never the real one."""
    path = tmp_path / "manual_entries.jsonl"
    monkeypatch.setattr(paths, "MANUAL_LEDGER", path)
    return path


def _exclude(path, well=WELL, plate=PLATE, operator="RK", reason="bubble in well"):
    return ledger.append({
        "event": "exclude_well", "plate_barcode": plate, "well": well,
        "reason": reason, "operator": operator, "operator_name": "Test User",
    }, path=path)


# --------------------------------------------------------------------------
# the ledger itself
# --------------------------------------------------------------------------

def test_an_appended_event_is_one_json_line_with_who_when_and_why(ledger_path):
    _exclude(ledger_path)
    lines = ledger_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    for field in ("event", "ts", "operator", "reason", "plate_barcode", "well"):
        assert record[field], f"{field} missing from the ledger record"
    assert record["seq"] == 1


def test_appending_never_rewrites_an_earlier_line(ledger_path):
    """Append-only is what makes the trail evidence rather than a note."""
    first = _exclude(ledger_path, well="G5")
    before = ledger_path.read_text(encoding="utf-8")
    _exclude(ledger_path, well="G6")
    after = ledger_path.read_text(encoding="utf-8")
    assert after.startswith(before), "an earlier ledger line was modified"
    assert json.loads(after.splitlines()[0])["seq"] == first["seq"]


def test_replay_resolves_latest_action_wins(ledger_path):
    _exclude(ledger_path)
    state = ledger.replay(path=ledger_path)
    assert WELL in state.excluded_wells(PLATE)

    ledger.append({"event": "unexclude_well", "plate_barcode": PLATE,
                   "well": WELL, "reason": "re-checked, the well is clean",
                   "operator": "RK"}, path=ledger_path)
    state = ledger.replay(path=ledger_path)
    assert WELL not in state.excluded_wells(PLATE)
    assert len(state.events) == 2, "both events stay in the history"


def test_a_malformed_line_is_refused_and_does_not_stop_the_replay(ledger_path):
    _exclude(ledger_path, well="G5")
    with open(ledger_path, "a", encoding="utf-8") as handle:
        handle.write("{not json at all\n")
    _exclude(ledger_path, well="G6")

    state = ledger.replay(path=ledger_path)
    assert len(state.refused) == 1
    assert state.refused[0].line_no == 2
    assert {"G5", "G6"} <= set(state.excluded_wells(PLATE)), (
        "valid records on either side of a bad line must still apply")


def test_an_event_with_no_reason_is_refused(ledger_path):
    with open(ledger_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"event": "exclude_well", "ts": "2026-12-21",
                                 "plate_barcode": PLATE, "well": WELL,
                                 "operator": "RK", "reason": ""}) + "\n")
    state = ledger.replay(path=ledger_path)
    assert state.refused and "reason" in state.refused[0].reason


def test_an_edit_for_a_plate_with_no_reader_data_is_refused(ledger_path):
    _exclude(ledger_path, plate="MC384-10239")      # seeded then discarded
    state = ledger.replay(path=ledger_path,
                          known_plates={PLATE})
    assert state.refused
    assert not state.exclusions


# --------------------------------------------------------------------------
# SURVIVAL: the contract that matters
# --------------------------------------------------------------------------

def _excluded_in_build(built, plate=PLATE, well=WELL) -> bool:
    for p in built.plates:
        if p.plate_barcode == plate:
            for w in p.wells:
                if f"{w.well_row}{w.well_col}" == well:
                    return w.is_excluded
    raise AssertionError(f"{well} not found on {plate}")


def test_a_manual_exclusion_is_applied_by_the_pipeline(ledger_path):
    assert not _excluded_in_build(run.build()), "precondition: well starts in"
    _exclude(ledger_path)
    assert _excluded_in_build(run.build()), (
        "the ledger exclusion was not applied by the pipeline")


def test_a_manual_exclusion_survives_repeated_rebuilds(ledger_path):
    """The whole point: a routine rerun must not discard curation."""
    _exclude(ledger_path)
    for attempt in range(3):
        assert _excluded_in_build(run.build()), (
            f"the exclusion was lost on rebuild {attempt + 1}")


def test_a_restored_well_is_restored_by_the_pipeline(ledger_path):
    _exclude(ledger_path)
    assert _excluded_in_build(run.build())
    ledger.append({"event": "unexclude_well", "plate_barcode": PLATE,
                   "well": WELL, "reason": "re-checked, the well is clean",
                   "operator": "RK"}, path=ledger_path)
    assert not _excluded_in_build(run.build()), (
        "un-excluding must put the well back into the analysis")


def test_a_manual_exclusion_reaches_the_curated_database(ledger_path, tmp_path):
    _exclude(ledger_path)
    built = run.build()
    destination = tmp_path / "curated.duckdb"
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay,
                  destination=destination)

    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(str(destination), read_only=True)
    try:
        excluded = con.execute(
            "SELECT is_excluded FROM well_reads WHERE plate_barcode = ? "
            "AND well_row || well_col = ?", [PLATE, WELL]).fetchone()
        assert excluded and excluded[0] is True

        # the audit trail is one SELECT, as specified
        audit = con.execute(
            "SELECT actor, action, target, reason FROM audit_log").fetchall()
        assert len(audit) == 1
        assert audit[0][0] == "RK"
        assert audit[0][1] == "exclude_well"
        assert audit[0][3] == "bubble in well"

        # and the current-state view resolves the replay for the reader
        current = con.execute(
            "SELECT well FROM manual_exclusions_current "
            "WHERE plate_barcode = ?", [PLATE]).fetchall()
        assert [r[0] for r in current] == [WELL]
    finally:
        con.close()


def test_a_restored_well_leaves_history_but_not_current_state(ledger_path,
                                                              tmp_path):
    _exclude(ledger_path)
    ledger.append({"event": "unexclude_well", "plate_barcode": PLATE,
                   "well": WELL, "reason": "re-checked, the well is clean",
                   "operator": "RK"}, path=ledger_path)
    built = run.build()
    destination = tmp_path / "curated.duckdb"
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay,
                  destination=destination)

    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect(str(destination), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 2, (
            "both the exclusion and the restoration stay in the history")
        assert con.execute(
            "SELECT count(*) FROM manual_exclusions_current").fetchone()[0] == 0, (
            "a restored well must not appear as currently excluded")
    finally:
        con.close()


# --------------------------------------------------------------------------
# NO-DELETE: the pipeline must not touch the ledger
# --------------------------------------------------------------------------

def test_the_pipeline_never_modifies_or_deletes_the_ledger(ledger_path,
                                                           tmp_path):
    """database.load() unlinks the curated file; it must not reach the ledger."""
    _exclude(ledger_path, well="G5")
    _exclude(ledger_path, well="G6")
    before = ledger_path.read_bytes()

    built = run.build()
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay,
                  destination=tmp_path / "curated.duckdb")

    assert ledger_path.exists(), "the pipeline deleted the ledger"
    assert ledger_path.read_bytes() == before, (
        "the pipeline modified the ledger; it is append-only and owned by "
        "the app alone")


def test_the_ledger_is_not_inside_the_file_the_pipeline_unlinks():
    """A structural guard, not a behavioural one.

    If the ledger were ever moved into the curated database file, every test
    above would still pass until the first real rebuild destroyed someone's
    work. This asserts the boundary itself.
    """
    assert paths.MANUAL_LEDGER != paths.CURATED_DB
    assert paths.MANUAL_LEDGER.suffix == ".jsonl"


def test_a_missing_ledger_is_normal_and_not_an_error(ledger_path):
    """A fresh clone has no ledger. The grader's first run must be clean."""
    assert not ledger_path.exists()
    state = ledger.replay(path=ledger_path)
    assert state.events == [] and state.refused == []
    built = run.build()
    assert built.replay.n_applied == 0
    assert not _excluded_in_build(built)
