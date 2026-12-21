"""fit_curve, end to end, on the curves that are hardest to report honestly.

test_censoring.py checks the censoring helpers one at a time. These tests
hand whole synthetic dose series to fit_curve -- the function the pipeline
actually calls -- and check what it would publish. The failure they exist to
catch is a curve that does not support a number getting one anyway: an IC50
extrapolated past the tested range, an Emax read off a fitted plateau the
wells never reached, or a crash on a series with too little in it.

The plate is a stand-in carrying only what fit_curve reads (barcode, QC
verdict, flags, wells). The wells are the real `Well` class, so a renamed
field breaks these tests rather than passing them by accident.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from pipeline.fit import fit_curve
from pipeline.transform import Well

# A ten-point, three-fold dilution series, 0.0005 to 9.84 uM: the shape of the
# series on this screen's layouts.
CONCS = [0.0005 * 3 ** i for i in range(10)]
TOP = CONCS[-1]


def _plate(viabilities_per_dose: list[list[float]], qc_status: str = "PASS"):
    wells = []
    for dose_index, (conc, values) in enumerate(zip(CONCS, viabilities_per_dose)):
        for replicate, value in enumerate(values):
            wells.append(Well(
                plate_barcode="MC384-99999", read_time=None,
                well_row="ABCD"[replicate], well_col=dose_index + 1,
                well_type="treatment", compound="Testinib",
                concentration_um=conc, dose_index=dose_index, block=1,
                raw_rlu=1.0, token=None, is_excluded=False,
                exclusion_reason=None, viability_pct=value))
    return SimpleNamespace(plate_barcode="MC384-99999", flags=[],
                           qc_status=qc_status, qc_reasons=[], wells=wells)


def _fit(series, **kwargs):
    return fit_curve("ORG-XX-001", "Testinib", [_plate(series, **kwargs)])


def _noise(seed: int):
    return np.random.default_rng(seed)


# --------------------------------------------------------------------------
# a compound with no effect
# --------------------------------------------------------------------------

def test_a_compound_with_no_effect_reports_a_censored_ic50_not_a_number():
    """Every well at 100%: there is no IC50 to report, only a bound."""
    curve = _fit([[100.0, 100.0, 100.0]] * 10)
    assert curve.fit_status == "censored"
    assert curve.ic50_qualifier == ">"
    # The bound is the top tested dose, never an extrapolation beyond it.
    assert curve.ic50_um == pytest.approx(TOP)


def test_no_effect_gives_auc_of_one_and_emax_of_100_exactly():
    """Hand-computed: a flat line at 100% integrates to the whole range."""
    curve = _fit([[100.0, 100.0, 100.0]] * 10)
    assert curve.auc == pytest.approx(1.0)
    assert curve.emax_viability_pct == pytest.approx(100.0)


def test_noisy_inert_compound_is_censored_whatever_the_noise():
    """Replicate scatter of +/-8 points must not manufacture a crossing.

    Checked over several noise draws, because a fit that only behaves for
    one lucky seed is the bug this guards against.
    """
    for seed in range(5):
        rng = _noise(seed)
        series = [list(100.0 + rng.normal(0, 8, 3)) for _ in CONCS]
        curve = _fit(series)
        assert curve.ic50_qualifier == ">", f"seed {seed}: {curve.fit_note}"
        assert curve.ic50_um == pytest.approx(TOP)


# --------------------------------------------------------------------------
# a compound with a weak effect
# --------------------------------------------------------------------------

def test_a_weak_compound_reports_its_observed_emax_not_the_fitted_floor():
    """Falls from 100% to ~85% and never further.

    A 4PL will happily fit a lower plateau far below anything measured. The
    published Emax must be what the wells read at the top dose, and the
    fitted floor must be labelled as unobserved.
    """
    rng = _noise(1)
    series = [list(100.0 - 15.0 * i / 9 + rng.normal(0, 2, 3))
              for i in range(10)]
    curve = _fit(series)

    assert curve.ic50_qualifier == ">"
    top_dose_median = float(np.median(series[-1]))
    assert curve.emax_viability_pct == pytest.approx(top_dose_median)
    assert curve.emax_viability_pct > 80.0
    if curve.fit_bottom is not None and curve.fit_bottom < 80.0:
        assert not curve.plateau_observed, (
            "a fitted floor the wells never reached was reported as observed")


# --------------------------------------------------------------------------
# a compound that kills everything
# --------------------------------------------------------------------------

def test_a_compound_that_kills_at_every_dose_is_censored_below():
    curve = _fit([[5.0, 4.0, 6.0]] * 10)
    assert curve.ic50_qualifier == "<"
    assert curve.ic50_um == pytest.approx(CONCS[0])
    # Hand-computed: a flat line at 5% integrates to 0.05 of the range.
    assert curve.auc == pytest.approx(0.05)


# --------------------------------------------------------------------------
# a clean sigmoid, so the edge cases are not the only thing that passes
# --------------------------------------------------------------------------

def test_a_complete_sigmoid_reports_an_ic50_inside_the_range():
    """100% -> 0% with its midpoint at 0.1 uM. Absolute IC50 = midpoint here
    because the curve kills completely (bottom = 0)."""
    def viability(conc):
        return 100.0 / (1.0 + (conc / 0.1) ** 1.0)

    curve = _fit([[viability(c)] * 3 for c in CONCS])
    assert curve.fit_status == "ok"
    assert curve.ic50_qualifier == "="
    assert curve.ic50_um == pytest.approx(0.1, rel=0.05)


# --------------------------------------------------------------------------
# too little to fit
# --------------------------------------------------------------------------

def test_three_concentrations_are_too_few_to_fit_and_nothing_is_invented():
    plate = _plate([[100.0, 98.0, 99.0]] * 3)
    curve = fit_curve("ORG-XX-001", "Testinib", [plate])
    assert curve.fit_status == "insufficient_points"
    assert curve.ic50_um is None
    assert curve.ic50_qualifier == "undetermined"
    assert curve.emax_viability_pct is None
    assert curve.auc is None


def test_excluded_wells_do_not_count_towards_the_minimum():
    """Ten doses on paper, but only three with a usable well."""
    plate = _plate([[100.0, 99.0, 98.0]] * 10)
    for well in plate.wells:
        if well.dose_index >= 3:
            well.is_excluded = True
    curve = fit_curve("ORG-XX-001", "Testinib", [plate])
    assert curve.fit_status == "insufficient_points"


def test_a_failed_plate_contributes_no_numbers():
    curve = _fit([[100.0, 100.0, 100.0]] * 10, qc_status="FAIL")
    assert curve.fit_status == "excluded_plate_failed"
    assert curve.ic50_um is None and curve.auc is None
    assert curve.emax_viability_pct is None


def test_no_reported_value_is_ever_nan():
    """NaN would print as a number in a CSV and sort unpredictably."""
    rng = _noise(7)
    for series in ([[100.0] * 3] * 10,
                   [list(100.0 + rng.normal(0, 15, 3)) for _ in CONCS],
                   [[5.0] * 3] * 10):
        curve = _fit(series)
        for name in ("ic50_um", "emax_viability_pct", "auc"):
            value = getattr(curve, name)
            assert value is None or not math.isnan(value), name
