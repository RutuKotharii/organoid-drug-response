"""The row P / MC384-10234 exclusion, pinned to hand-computed numbers.

This exclusion is the single most consequential judgement call in the
pipeline: it drops 24 wells and moves the 100% anchor. D10 in DECISIONS.md
argues for it from four independent lines of evidence. These tests pin the
three that are numerical, so that if the discriminator ever silently stops
working the suite fails instead of the results quietly changing.

That is not hypothetical. An earlier version of `row_vehicle_depressed` had
a variable-shadowing bug that made the well lookup always come up empty, so
the check returned `passed=False` for every plate and row P was never
excluded. Nothing failed; the numbers just moved.
"""

from __future__ import annotations

import statistics as st

import pytest

from pipeline import parse_layouts, parse_reader, paths, verification


@pytest.fixture(scope="module")
def plate_10234():
    reads = []
    for f in sorted((paths.RAW / "reader_exports").glob("*.txt")):
        reads += parse_reader.parse_file(f)
    read = next(r for r in reads if "10234" in r.plate_barcode)
    layout = parse_layouts.parse_workbook(paths.RAW / "plate_layouts.xlsx")[0]["LAYOUT-A"]
    values = {(w.well_row, w.well_col): w.raw_rlu
              for w in read.wells if w.raw_rlu is not None}
    return read, layout, values


def _vehicle(layout, values, *, row=None, exclude_row=None):
    return [v for (r, c), v in values.items()
            if layout.wells[(r, c)].well_type == "vehicle"
            and (row is None or r == row)
            and (exclude_row is None or r != exclude_row)]


def test_row_p_vehicle_is_depressed_and_no_other_row_is(plate_10234):
    """The discriminator fires on exactly one row, and not marginally.

    A drug cannot dim its own vehicle controls, so a depressed vehicle median
    means a physical cause. If this fired on several rows it would be
    measuring something else (a gradient, a normalisation error).
    """
    _, layout, values = plate_10234
    plate_median = st.median(_vehicle(layout, values))
    assert plate_median == pytest.approx(222_903, abs=1)

    ratios = {row: st.median(_vehicle(layout, values, row=row)) / plate_median
              for row in "ABCDEFGHIJKLMNOP"}

    assert ratios["P"] == pytest.approx(0.708, abs=0.002)
    # Every other row is within +/-15% of the plate median.
    others = [r for row, r in ratios.items() if row != "P"]
    assert min(others) > 0.85, f"a second row looks depressed: {ratios}"
    # And the call is not borderline against the 0.80 configured threshold.
    assert ratios["P"] < 0.75


def test_row_p_reads_lower_than_its_replicate_row_at_every_dose(plate_10234):
    """Rows O and P are matched osimertinib replicates.

    Replicate rows are exchangeable, so scatter should change sign across
    doses. A one-sided deficit at every single dose is an artifact
    signature. This is the evidence that separates row P (dried) from row O
    (a genuine EGFR-mutant response) -- both rows are low, only one is wrong.
    """
    _, layout, values = plate_10234
    kill = st.median([v for k, v in values.items()
                      if layout.wells[k].well_type == "positive_control"])
    anchor = st.median(_vehicle(layout, values, exclude_row="P"))

    def row_doses(row):
        return {layout.wells[(row, c)].concentration_um: values[(row, c)]
                for (r, c) in values
                if r == row and layout.wells[(row, c)].well_type == "treatment"}

    o, p = row_doses("O"), row_doses("P")
    shared = sorted(set(o) & set(p))
    assert len(shared) == 10

    pct = lambda x: 100.0 * (x - kill) / (anchor - kill)
    deltas = [pct(o[c]) - pct(p[c]) for c in shared]

    assert all(d > 0 for d in deltas), f"row P is not uniformly lower: {deltas}"
    assert st.mean(deltas) == pytest.approx(23.0, abs=0.5)
    assert max(deltas) == pytest.approx(42.8, abs=0.5)


def test_dry_row_p_excluded_from_control_stats(plate_10234):
    """Dropping row P tightens the plate's control statistics.

    If the exclusion were removing good data this would go the other way.
    """
    _, layout, values = plate_10234
    kill = [v for k, v in values.items()
            if layout.wells[k].well_type == "positive_control"]

    def cv(xs):
        return 100.0 * st.stdev(xs) / st.mean(xs)

    def z_prime(vehicle):
        return 1 - 3 * (st.stdev(vehicle) + st.stdev(kill)) / abs(
            st.mean(vehicle) - st.mean(kill))

    with_p = _vehicle(layout, values)
    without_p = _vehicle(layout, values, exclude_row="P")

    assert cv(with_p) == pytest.approx(11.0, abs=0.3)
    assert cv(without_p) == pytest.approx(8.2, abs=0.3)
    assert cv(without_p) < cv(with_p)
    assert z_prime(without_p) > z_prime(with_p)


def test_normalization_anchors_exclude_dried_controls(plate_10234):
    """The 100% anchor is computed from healthy vehicle wells only.

    Including the dried wells deflates the anchor, which inflates every
    viability on the plate. The effect here is small (~2%), but it is
    one-directional and it lands on the anchor that defines 100%.
    """
    _, layout, values = plate_10234
    all_controls = st.median(_vehicle(layout, values))
    healthy = st.median(_vehicle(layout, values, exclude_row="P"))

    assert healthy > all_controls
    assert healthy - all_controls > 1_000
    assert healthy == pytest.approx(227_480, abs=1)
    # Honest about the size: this is a real bias, not a large one.
    assert (healthy - all_controls) / healthy < 0.05


def test_verification_check_confirms_the_bench_note(plate_10234):
    """End to end: the check the annotation names returns passed=True.

    The bench note is a claim; this is the data agreeing with it. The
    structured `values` are what the JSONL log publishes so a reader can redo
    the arithmetic rather than trust the sentence.
    """
    read, layout, _ = plate_10234
    ctx = verification.VerificationContext(
        plate_barcode=read.plate_barcode, layout=layout, read=read, rows=["P"])

    result = verification.row_vehicle_depressed(ctx)

    assert result.passed is True
    assert result.values["row_P_vehicle_fraction_of_plate"] == pytest.approx(0.708, abs=0.002)
    assert result.values["row_P_n_vehicle_wells"] == 2
    assert "artifact confirmed" in result.evidence


def test_the_check_refuses_a_healthy_row(plate_10234):
    """The same check on row O must NOT confirm an artifact.

    This is the test that would have caught the shadowing bug from the other
    side: a check that always says False passes the row-P test only by
    accident of how it is asserted, but can never pass this one.
    """
    read, layout, _ = plate_10234
    ctx = verification.VerificationContext(
        plate_barcode=read.plate_barcode, layout=layout, read=read, rows=["O"])

    result = verification.row_vehicle_depressed(ctx)

    assert result.passed is False
    assert "NORMAL, not an artifact" in result.evidence
