"""Evidence behind the MC384-10237 uneven-dispensing flag.

The bench note for MC384-10237 says the multichannel was sticking while CTG
was added. That is a CLAIM. `replicate_rows_disagree` is what checks it
against the data, and these tests pin three separate things:

1. the check computes the replicate gap correctly, against arithmetic
   written out longhand here from the raw grid;
2. it reports honestly that the gap is BELOW the configured gate, rather
   than returning a bare False that reads as "the note was wrong";
3. the flag is raised anyway, carrying that evidence.

Point 3 is the design decision worth protecting. A Correction CHANGES data
and is applied only when the data confirms it. A Flag changes nothing and
only warns, so it is NOT gated on the check: suppressing a caveat a
technician wrote down, because a threshold happened not to trip, would lose
information. What the check decides is what the evidence SAYS, never whether
the reader is told.

This check also used to be a stub that returned True unconditionally with no
numbers, and the flag path never called it at all, so `flags.verification`
was empty for every note-driven flag. These tests exist so neither can come
back silently.
"""

from __future__ import annotations

import copy
import statistics as st

import pytest

from pipeline import config, parse_layouts, parse_reader, paths, verification

PLATE = "MC384-10237"          # LAYOUT-B, not rotated, fails QC on Z'
GATE = 25.0                    # qc.replicate_row_max_gap_pct


@pytest.fixture(scope="module")
def plate_10237():
    reads = []
    for f in sorted((paths.RAW / "reader_exports").glob("*.txt")):
        reads += parse_reader.parse_file(f)
    read = next(r for r in reads if PLATE in r.plate_barcode)
    layout = parse_layouts.parse_workbook(
        paths.RAW / "plate_layouts.xlsx")[0]["LAYOUT-B"]
    return read, layout


def _check(read, layout):
    return verification.run_check(
        "replicate_rows_disagree",
        verification.VerificationContext(
            plate_barcode=PLATE, layout=layout, read=read))


def _row_median_viability(read, layout, row: str, compound: str) -> float:
    """Longhand: normalise this row's wells for one compound, take the median.

    Deliberately independent of transform.py and of the check itself.
    """
    raw = {(w.well_row, w.well_col): w.raw_rlu
           for w in read.wells if w.raw_rlu is not None}
    vehicle = st.median([v for (r, c), v in raw.items()
                         if layout.wells[(r, c)].well_type == "vehicle"])
    kill = st.median([v for (r, c), v in raw.items()
                      if layout.wells[(r, c)].well_type == "positive_control"])
    span = vehicle - kill
    return st.median([
        100.0 * (v - kill) / span for (r, c), v in raw.items()
        if r == row and layout.wells[(r, c)].compound == compound])


# --------------------------------------------------------------------------
# the arithmetic
# --------------------------------------------------------------------------

def test_the_gap_matches_longhand_arithmetic(plate_10237):
    """SN-38's two rows, normalised by hand, differ by 23.6 points."""
    read, layout = plate_10237
    row_e = _row_median_viability(read, layout, "E", "SN-38")
    row_f = _row_median_viability(read, layout, "F", "SN-38")

    assert row_e == pytest.approx(64.8, abs=0.1)
    assert row_f == pytest.approx(41.2, abs=0.1)

    result = _check(read, layout)
    assert result.values["worst_replicate_compound"] == "SN-38"
    assert result.values["worst_replicate_gap_pct"] == pytest.approx(
        row_e - row_f, abs=0.05)


def test_the_check_agrees_with_the_qc_stage(plate_10237):
    """Two independently written normalisations must land on the same number.

    `qc.py::_replicate_disagreement` works from transformed wells;
    this check re-derives everything from the raw grid. They are separate
    code paths on purpose, so agreement is a real cross-check.
    """
    duckdb = pytest.importorskip("duckdb")
    db = paths.OUTPUTS / "organoid.duckdb"
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")

    read, layout = plate_10237
    result = _check(read, layout)
    with duckdb.connect(str(db), read_only=True) as con:
        stored, compound = con.execute(
            "SELECT worst_replicate_gap_pct, worst_replicate_compound "
            "FROM plate_qc WHERE plate_barcode = ?", [PLATE]).fetchone()

    assert compound == result.values["worst_replicate_compound"]
    assert stored == pytest.approx(result.values["worst_replicate_gap_pct"],
                                   abs=0.05)


def test_the_configured_gate_is_the_one_reported(plate_10237):
    """The evidence must quote the live threshold, not a copy of it."""
    read, layout = plate_10237
    result = _check(read, layout)
    gate = config.load()["qc"]["replicate_row_max_gap_pct"]
    assert result.values["replicate_row_max_gap_pct"] == gate
    assert str(gate) in result.evidence


# --------------------------------------------------------------------------
# honest reporting of a near miss
# --------------------------------------------------------------------------

def test_a_gap_under_the_gate_does_not_claim_confirmation(plate_10237):
    """23.6 < 25, so the rule does not fire -- and the evidence says which."""
    read, layout = plate_10237
    result = _check(read, layout)

    assert result.values["worst_replicate_gap_pct"] < GATE
    assert result.passed is False
    assert "BELOW" in result.evidence
    # It must not read as "the technician was wrong".
    assert "confirmed by the data" not in result.evidence
    # The number and both rows travel with the verdict.
    assert "23.6" in result.evidence and "SN-38" in result.evidence
    assert "row E" in result.evidence and "row F" in result.evidence


def test_a_gap_over_the_gate_is_confirmed(plate_10237):
    """The same check must fire when the disagreement is genuinely large."""
    read, layout = plate_10237
    worse = copy.deepcopy(read)
    for well in worse.wells:
        spec = layout.wells[(well.well_row, well.well_col)]
        if well.well_row == "F" and spec.compound == "SN-38" \
                and well.raw_rlu is not None:
            well.raw_rlu *= 0.25

    result = _check(worse, layout)
    assert result.passed is True
    assert result.values["worst_replicate_gap_pct"] > GATE
    assert "confirmed by the data" in result.evidence


# --------------------------------------------------------------------------
# what reaches the database
# --------------------------------------------------------------------------

def _flags():
    duckdb = pytest.importorskip("duckdb")
    db = paths.OUTPUTS / "organoid.duckdb"
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")
    with duckdb.connect(str(db), read_only=True) as con:
        return {code: (ver or "") for code, ver in con.execute(
            "SELECT code, verification FROM flags").fetchall()}


def test_the_flag_is_raised_even_though_the_check_did_not_fire():
    """A flag warns; it is not gated on the check the way a correction is."""
    assert "uneven_reagent_dispense" in _flags()


def test_the_flag_carries_its_numbers():
    """The regression that motivated all of this: an empty evidence field."""
    evidence = _flags()["uneven_reagent_dispense"]
    assert evidence.strip(), "note-driven flag reached the database with no evidence"
    assert "23.6" in evidence
    assert "25.0" in evidence


def test_a_flag_with_nothing_to_check_has_no_invented_evidence():
    """The pending mycoplasma result has no `verified_by`, and must stay bare.

    Nothing in this packet can settle it, so an evidence string here would be
    the pipeline inventing support it does not have.
    """
    assert _flags()["contamination_unresolved"] == ""
