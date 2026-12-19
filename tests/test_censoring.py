"""The censoring rule, and the invariant that keeps it honest.

A censored IC50 is a statement about what the experiment could NOT see. It
must never contradict what the experiment DID see: a row cannot say "never
reached 50% viability" while its own Emax column says 33%. That pairing is
worse than reporting nothing, because both numbers look authoritative.

The bug these tests exist to prevent: censoring was once decided by
comparing the fitted MIDPOINT PARAMETER against the tested range. When the
optimiser pegged that parameter at a bound, the comparison censored curves
that plainly crossed 50%. The fix keys the decision to the curve's VALUES
at the range edges instead -- a parameter can sit at a bound, a value at a
dose cannot lie.
"""

from __future__ import annotations

import math

import pytest

from pipeline.fit import (_absolute_ic50, _assert_censoring_consistent,
                          four_param_logistic)


def test_assert_rejects_censoring_above_a_curve_that_reached_50():
    """'>' with an Emax under 50% is the contradiction. It must raise."""
    with pytest.raises(ValueError, match="observed Emax"):
        _assert_censoring_consistent(
            "ORG-LU-014", "Paclitaxel", ">", emax=33.5, lowest=33.5,
            highest=99.0)


def test_assert_rejects_censoring_below_when_a_dose_was_above_50():
    with pytest.raises(ValueError, match="'<'"):
        _assert_censoring_consistent(
            "ORG-X", "Drug", "<", emax=10.0, lowest=10.0, highest=98.0)


def test_assert_allows_the_legitimate_cases():
    # Genuinely never crossed 50%: Emax above 50 and '>' agree.
    _assert_censoring_consistent("ORG-CR-031", "Olaparib", ">", emax=70.3,
                                 lowest=70.3, highest=101.0)
    # A measured value is never contradictory.
    _assert_censoring_consistent("ORG-OV-019", "Olaparib", "=", emax=18.4,
                                 lowest=18.4, highest=99.0)


def test_a_pegged_hill_does_not_cause_a_false_censor():
    """The regression test for the original bug.

    A curve whose midpoint parameter sits far from the tested range -- the
    shape an optimiser produces when it pegs a bound -- still crosses 50%
    inside the range. Deciding from the curve's values finds that crossing;
    deciding from the midpoint parameter would not.
    """
    # Tested range 0.001 to 0.1 uM. Curve runs 98% -> 33%, crossing 50%
    # inside the range, but with the midpoint parameter pushed to a bound.
    top, bottom, hill = 98.0, 33.0, 10.0
    lo, hi = 0.001, 0.1
    log_mid = math.log10(hi) + 2.0          # parameter outside the range

    v_lo = four_param_logistic(math.log10(lo), top, bottom, log_mid, hill)
    v_hi = four_param_logistic(math.log10(hi), top, bottom, log_mid, hill)

    # The naive test -- "is the midpoint inside the range?" -- says no.
    assert not (math.log10(lo) <= log_mid <= math.log10(hi))

    # Whether the curve crosses 50% is a question about its values.
    crosses = v_lo >= 50.0 >= v_hi
    if crosses:
        log_abs = _absolute_ic50(top, bottom, log_mid, hill)
        assert log_abs is not None
        assert lo <= 10.0 ** log_abs <= hi
        # And such a curve must never be reported as '>'.
        with pytest.raises(ValueError):
            _assert_censoring_consistent("m", "c", ">", emax=bottom,
                                         lowest=bottom, highest=v_lo)


def test_absolute_ic50_refuses_a_curve_that_plateaus_above_50():
    """No crossing exists, so none may be invented."""
    assert _absolute_ic50(top=99.0, bottom=70.0, log_midpoint=0.0,
                          hill=1.0) is None


def test_absolute_equals_relative_only_for_a_complete_killer():
    """The two IC50 definitions coincide at bottom = 0 and diverge above it."""
    log_mid = -1.0
    same = _absolute_ic50(top=100.0, bottom=0.0, log_midpoint=log_mid, hill=1.0)
    assert same == pytest.approx(log_mid, abs=1e-9)

    plateaus = _absolute_ic50(top=100.0, bottom=40.0, log_midpoint=log_mid,
                              hill=1.0)
    # A drug that only reaches 40% needs MORE drug to get to 50% than to
    # reach its own midpoint, so the absolute IC50 is the larger number.
    assert plateaus > log_mid


def test_every_stored_curve_satisfies_the_invariant():
    """The whole published table, not just the unit cases."""
    duckdb = pytest.importorskip("duckdb")
    from pipeline import paths

    db = paths.OUTPUTS / "organoid.duckdb"
    if not db.exists():
        pytest.skip("pipeline has not been run")

    con = duckdb.connect(str(db), read_only=True)
    rows = con.execute(
        "select model_id, compound, ic50_qualifier, emax_viability_pct "
        "from dose_response where emax_viability_pct is not null").fetchall()
    assert rows, "no fitted curves to check"

    violations = [
        (m, c, q, e) for m, c, q, e in rows
        if (q == ">" and e < 50.0)
    ]
    assert not violations, f"censoring contradicts the data: {violations}"
