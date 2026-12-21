"""Dose-response fitting: IC50, Emax and AUC per model x compound.

Model: 4-parameter log-logistic, fitted on log10(concentration).

    viability(x) = top + (bottom - top) / (1 + 10 ** ((log_midpoint - x) * hill))

    top    = upper plateau, the fitted viability at LOW concentration (~100%)
    bottom = lower plateau, the fitted viability at HIGH concentration. A drug
             that only ever kills half the cells has bottom ~ 50 no matter how
             potent it is. NOT the reported Emax: `emax_viability_pct` is the
             OBSERVED median at the top dose, and the two part company exactly
             where `plateau_observed` is false, because a 4PL always returns a
             bottom whether or not the wells ever reached one (D18). Calling
             this "the fitted Emax" is how a 21.7% extrapolation once got
             reported for wells that never read below 83.0%.

TWO DIFFERENT IC50s, AND THIS PIPELINE REPORTS THE ABSOLUTE ONE.

  * ABSOLUTE IC50 (`ic50_um`): the concentration at which the fitted curve
    crosses 50% of vehicle viability. This is what the pipeline reports.
  * RELATIVE IC50 (`ic50_relative_um`): the curve's inflection point,
    10 ** log_midpoint -- halfway between `top` and `bottom`, wherever those
    happen to be. Stored alongside, never reported as "the" IC50.

They coincide only when a drug kills completely (bottom = 0). When it
plateaus they diverge sharply: on this screen they differ by more than 15%
on 27 of the 29 curves with a measurable IC50. The clearest case is
ORG-CR-031 / trametinib, whose relative IC50 of 0.32 uM reads as a potent
drug -- while its Emax is 51.7%, the curve never crosses 50% inside the
tested range, and the absolute IC50 is censored at >1 uM. Reporting the
relative IC50 would make a drug that never kills more than half the cells
look as potent as one that wipes them out, which is exactly the error that
matters in a screen whose purpose is picking compounds.

The absolute IC50 is reported ONLY when the fitted curve genuinely crosses
50% inside the tested concentration range. Outside it the value would be an
extrapolation beyond the data, so it is censored ('>' or '<') instead.

REPLICATES ARE NOT AVERAGED BEFORE FITTING. Every usable well enters the fit
as its own observation, so a concentration with four well-behaved replicates
genuinely carries more weight than one where three wells were excluded.
Collapsing replicates to a mean first would throw that away, hide the spread
from the optimiser, and let a single outlier move the curve as much as a
whole consistent group. Per-concentration summaries are still computed, but
only for plotting and for the replicate-spread diagnostic.

Where one value per concentration is unavoidable -- the trapezoid for AUC,
and Emax at the top dose -- the MEDIAN of the replicate wells is used, not
the mean, so one bad well cannot drag the summary.

QC GATE: a plate whose QC verdict is FAIL does not contribute to any curve.
Its model x compound combinations are still written to the database with
fit_status 'excluded_plate_failed' and empty IC50/Emax/AUC, so a failed
assay stays distinguishable from one that was never run.

HONESTY RULES:

* IC50 is reported only when the observed data actually crosses 50%
  viability inside the tested range; otherwise it is censored as '>' the top
  dose or '<' the bottom dose, never extrapolated. Several compounds here
  genuinely never reach 50% inhibition.
* Emax is the OBSERVED median viability at the highest tested concentration,
  not the fitted asymptote, so a bad fit cannot invent it.
* AUC is computed from observed points, so it survives a failed fit.

AUC definition: trapezoidal area under viability-vs-log10(concentration),
using the MEDIAN viability at each tested concentration clipped to [0, 100],
divided by the width of the tested log range, giving 0-1 where 1 means no
effect anywhere. The clip guards against noise-driven values above 100% at
the inert end of a series; it is one-sided, so it biases AUC marginally
upward. Normalising makes compounds comparable only when their tested ranges
match, so the range is stored alongside. See D20 in DECISIONS.md.
"""

from __future__ import annotations

import logging
import math
import statistics as st
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import curve_fit

from pipeline.transform import PlateData

log = logging.getLogger(__name__)

# How close the observed Emax must come to the fitted lower plateau before
# that plateau counts as something the experiment actually saw.
PLATEAU_TOLERANCE_PP = 10.0


@dataclass
class DosePoint:
    """Summary of the replicate wells at one concentration (display only)."""
    concentration_um: float
    log10_conc: float
    median_viability_pct: float
    mean_viability_pct: float
    sd_viability_pct: float | None
    n_wells: int


@dataclass
class DoseResponse:
    model_id: str
    compound: str
    plate_barcodes: list[str]
    n_points: int                 # distinct concentrations
    n_wells: int                  # individual observations fitted
    min_conc_um: float | None
    max_conc_um: float | None
    # ABSOLUTE IC50: concentration where the fitted curve crosses 50% of
    # vehicle viability. This is the headline number.
    ic50_um: float | None
    ic50_qualifier: str           # '=' | '>' | '<' | 'undetermined'
    emax_viability_pct: float | None
    auc: float | None
    # --- fitted 4PL parameters, kept so any curve can be redrawn or any
    # --- other summary recomputed without refitting ---
    hill_slope: float | None      # steepness; positive for a working drug
    fit_top: float | None         # upper plateau, viability at LOW dose
    fit_bottom: float | None      # lower plateau, viability at HIGH dose
    # RELATIVE IC50: the curve's inflection point, halfway between fit_top
    # and fit_bottom. NOT the reported IC50 -- see the module docstring.
    ic50_relative_um: float | None
    fit_status: str               # ok | censored | failed | insufficient_points
                                  # | excluded_plate_failed
    fit_note: str
    qc_status: str
    # Largest coefficient of variation among replicate wells at any single
    # concentration. Answers "how noisy were the replicates?", which no
    # plate-level control metric can: Z' only looks at the control columns.
    worst_point_cv_pct: float | None = None
    # Replicate wells far from their own dose group. Flagged, KEPT in the
    # fit; see _flag_outliers for why they are not rejected.
    outlier_wells: list[str] = field(default_factory=list)
    # True when the wells actually reached the fitted lower plateau. False
    # means fit_bottom_pct is extrapolation, not a measurement.
    plateau_observed: bool = False
    # Fold-change in IC50 if the single most deviant well were dropped.
    # 1.0 = no single well is carrying the result.
    ic50_stability_ratio: float | None = None
    # Open caveats carried from the contributing plates, so a flagged but
    # passing plate (e.g. the unresolved mycoplasma on MC384-10238) travels
    # with every results row rather than being left behind in another table.
    flags: list[str] = field(default_factory=list)
    points: list[DosePoint] = field(default_factory=list)


def four_param_logistic(x, top, bottom, log_midpoint, hill):
    """4PL in the conventional orientation: `top` at low dose, `bottom` at high.

    With `hill` constrained positive the curve runs from `top` at x -> -inf
    down to `bottom` at x -> +inf, so for a drug that works `bottom < top`.
    """
    return top + (bottom - top) / (1.0 + 10.0 ** ((log_midpoint - x) * hill))


def _absolute_ic50(top: float, bottom: float, log_midpoint: float,
                   hill: float) -> float | None:
    """Solve the fitted curve for viability == 50%, in log10(uM).

    Rearranging  top + (bottom - top) / (1 + 10**((L - x)*hill)) == 50:

        10 ** ((L - x) * hill) == (bottom - top) / (50 - top) - 1
        x == L - log10(ratio) / hill

    Returns None when the curve never reaches 50% -- i.e. when it plateaus
    above it (bottom >= 50) or starts below it (top <= 50). Those are real
    outcomes, not failures, and the caller censors them.
    """
    if hill == 0 or top <= 50.0 or bottom >= 50.0:
        return None
    ratio = (bottom - top) / (50.0 - top) - 1.0
    if ratio <= 0:
        return None
    return log_midpoint - math.log10(ratio) / hill


def _observations(wells) -> list[tuple[float, float]]:
    """Every usable treatment well as its own (log10 conc, viability) point."""
    return [
        (math.log10(w.concentration_um), w.viability_pct)
        for w in wells
        if w.well_type == "treatment" and not w.is_excluded
        and w.viability_pct is not None and w.concentration_um
    ]


def _summarise(wells) -> list[DosePoint]:
    by_conc: dict[float, list[float]] = {}
    for w in wells:
        if (w.well_type != "treatment" or w.is_excluded
                or w.viability_pct is None or not w.concentration_um):
            continue
        by_conc.setdefault(w.concentration_um, []).append(w.viability_pct)

    return [
        DosePoint(
            concentration_um=conc, log10_conc=math.log10(conc),
            median_viability_pct=st.median(values),
            mean_viability_pct=st.fmean(values),
            sd_viability_pct=st.stdev(values) if len(values) > 1 else None,
            n_wells=len(values),
        )
        for conc, values in sorted(by_conc.items())
    ]


def _flag_outliers(points: list[DosePoint], wells) -> list[str]:
    """Name replicate wells that sit far from their own dose group.

    They are NOT removed. With 2-4 replicates any rejection rule estimates
    its scale from the same handful of points it is testing, which is
    circular and throws away real data. Flagging says "look here" without
    deciding; `ic50_stability_ratio` then says whether it mattered.
    """
    by_conc: dict[float, list] = {}
    for w in wells:
        if (w.well_type == "treatment" and not w.is_excluded
                and w.viability_pct is not None and w.concentration_um):
            by_conc.setdefault(w.concentration_um, []).append(w)

    flagged = []
    for conc, group in by_conc.items():
        if len(group) < 3:
            continue
        vals = [w.viability_pct for w in group]
        med = st.median(vals)
        spread = st.median([abs(v - med) for v in vals])
        if spread <= 0:
            continue
        for w in group:
            if abs(w.viability_pct - med) > 5.0 * 1.4826 * spread:
                flagged.append(f"{w.well_row}{w.well_col}")
    return sorted(flagged)


def _stability(observations, fitter) -> float | None:
    """How much the IC50 moves if the single most deviant well is dropped.

    Reported, not acted on. A ratio near 1.0 means no one well is carrying
    the result; a large ratio means the curve should not be trusted even
    though every well is legitimate.
    """
    if len(observations) < 6:
        return None
    base = fitter(observations)
    if base is None:
        return None
    by_x: dict[float, list[float]] = {}
    for x, y in observations:
        by_x.setdefault(x, []).append(y)
    med = {x: st.median(ys) for x, ys in by_x.items()}
    i = max(range(len(observations)),
            key=lambda j: abs(observations[j][1] - med[observations[j][0]]))
    alt = fitter([o for j, o in enumerate(observations) if j != i])
    if alt is None or base <= 0 or alt <= 0:
        return None
    return max(alt / base, base / alt)


def _worst_point_cv(points: list[DosePoint]) -> float | None:
    cvs = [
        abs(p.sd_viability_pct / p.mean_viability_pct) * 100.0
        for p in points
        if p.sd_viability_pct is not None and abs(p.mean_viability_pct) > 1.0
    ]
    return max(cvs) if cvs else None


def _auc(points: list[DosePoint]) -> float | None:
    """Trapezoid over log10(concentration), normalised to the tested range."""
    if len(points) < 2:
        return None
    xs = [p.log10_conc for p in points]
    ys = [max(0.0, min(p.median_viability_pct, 100.0)) / 100.0 for p in points]
    span = xs[-1] - xs[0]
    if span <= 0:
        return None
    trapezoid = getattr(np, "trapezoid", None) or np.trapz
    return float(trapezoid(ys, xs)) / span


def _empty(model_id: str, compound: str, plates: list[PlateData],
           *, fit_status: str, note: str, qc_status: str,
           flags: list[str]) -> DoseResponse:
    return DoseResponse(
        model_id=model_id, compound=compound,
        plate_barcodes=sorted({p.plate_barcode for p in plates}),
        n_points=0, n_wells=0, min_conc_um=None, max_conc_um=None,
        ic50_um=None, ic50_qualifier="undetermined", emax_viability_pct=None,
        auc=None, hill_slope=None, fit_top=None, fit_bottom=None,
        ic50_relative_um=None,
        fit_status=fit_status, fit_note=note, qc_status=qc_status, flags=flags,
    )


def _assert_censoring_consistent(model_id: str, compound: str, qualifier: str,
                                 emax: float, lowest: float,
                                 highest: float) -> None:
    """A reported qualifier may never contradict the observed viabilities.

    Two things cannot both be true, and a results table that claims them is
    worse than one that admits ignorance:

      * '>' says "we never got viability down to 50%". If the observed Emax
        is below 50%, we plainly did.
      * '<' says "we were already under 50% at the weakest dose". If any
        dose was observed above 50%, we were not.

    This is the structural guard. The censoring logic above is written so
    that neither can occur; this makes that a checked property rather than
    a thing that happens to hold, so a future change to the rule cannot
    quietly reintroduce the contradiction.
    """
    if qualifier == ">" and emax < 50.0:
        raise ValueError(
            f"{model_id}/{compound}: reported IC50 as '>' (never reached 50% "
            f"viability) while the observed Emax is {emax:.1f}% -- the data "
            f"did reach 50%. The censoring rule and the data disagree.")
    if qualifier == "<" and highest > 50.0:
        raise ValueError(
            f"{model_id}/{compound}: reported IC50 as '<' (already below 50% "
            f"at the weakest dose) while a dose was observed at "
            f"{highest:.1f}% viability.")


def fit_curve(model_id: str, compound: str,
              plates: list[PlateData]) -> DoseResponse:
    barcodes = sorted({p.plate_barcode for p in plates})
    flags = sorted({f.code for p in plates for f in p.flags if f.is_open})

    verdicts = [p.qc_status or "NOT_ASSESSED" for p in plates]
    if "FAIL" in verdicts:
        qc_status = "FAIL"
    elif "NOT_ASSESSED" in verdicts or "INDETERMINATE" in verdicts:
        qc_status = "INDETERMINATE"
    else:
        qc_status = "PASS"

    # --- QC gate: a failed plate contributes no numbers ---
    if qc_status == "FAIL":
        log.warning(
            "plate_failed_excluded_from_curves",
            extra={"event": "plate_failed_excluded_from_curves",
                   "model": model_id, "compound": compound,
                   "plates": ",".join(barcodes), "qc_status": qc_status,
                   "qc_reasons": " | ".join(
                       r for p in plates for r in (p.qc_reasons or [])),
                   "recommendation": (
                       f"re-screen {model_id} against {compound} on a fresh "
                       f"plate; the failure is a plate-level QC failure, not "
                       f"a property of the model or the compound")},
        )
        return _empty(
            model_id, compound, plates, fit_status="excluded_plate_failed",
            note=("every contributing plate failed QC, so no IC50, Emax or AUC "
                  "is reported; the row exists so a failed assay stays "
                  "distinguishable from one that was never run"),
            qc_status=qc_status, flags=flags)

    wells = [w for p in plates for w in p.wells if w.compound == compound]
    points = _summarise(wells)
    observations = _observations(wells)

    if len(points) < 4:
        return _empty(
            model_id, compound, plates, fit_status="insufficient_points",
            note=f"only {len(points)} distinct concentrations with usable wells",
            qc_status=qc_status, flags=flags)

    emax = points[-1].median_viability_pct
    auc = _auc(points)
    lowest = min(p.median_viability_pct for p in points)
    highest = max(p.median_viability_pct for p in points)

    # Fit on INDIVIDUAL wells, not per-concentration means.
    xs = np.array([x for x, _ in observations], dtype=float)
    ys = np.array([y for _, y in observations], dtype=float)

    fit_status, note = "ok", ""
    top = bottom = log_midpoint = hill = None
    ic50_relative = None
    params_at_bound: list[str] = []
    try:
        # Seed in the parameterisation's own orientation: `top` is the
        # viability at LOW dose (the highest value), `bottom` at HIGH dose.
        guess = [min(100.0, highest), max(0.0, lowest), float(np.median(xs)), 1.0]
        # Hill is bounded at 5, not 10. A slope above ~5 on a 3-fold
        # dilution series is steeper than the dose spacing can resolve, so a
        # fit that wants one is describing noise. The looser bound of 10 let
        # ORG-CR-031 / osimertinib peg exactly at it -- a degenerate fit whose
        # shape is not identified by the data. Tightening alone does not fix
        # that (it would simply peg at 5 instead), which is why every bound is
        # checked below and a pinned parameter is reported.
        bounds = ([0.0, -50.0, xs.min() - 3.0, 0.1],
                  [200.0, 100.0, xs.max() + 3.0, 5.0])
        popt, _ = curve_fit(four_param_logistic, xs, ys, p0=guess,
                            bounds=bounds, maxfev=20000)
        top, bottom, log_midpoint, hill = (float(v) for v in popt)
        ic50_relative = 10.0 ** log_midpoint
        # A parameter resting on its bound means the optimiser wanted to go
        # further and was stopped. The number it reports is the bound, not
        # an estimate, so the curve's shape is not identified by the data.
        names = ("fit_top_pct", "fit_bottom_pct", "log_midpoint", "hill_slope")
        params_at_bound = sorted(
            name for name, v, lo, hi in zip(names, popt, bounds[0], bounds[1])
            if math.isclose(v, lo, rel_tol=1e-6, abs_tol=1e-9)
            or math.isclose(v, hi, rel_tol=1e-6, abs_tol=1e-9))
        if params_at_bound:
            note = (f"fit is not fully identified: "
                    f"{', '.join(params_at_bound)} rested on the optimiser "
                    f"bound, so that value is the limit, not an estimate")
            log.warning("fit parameter pinned at bound",
                        extra={"event": "fit_parameter_pinned_at_bound",
                               "model": model_id, "compound": compound,
                               "params_at_bound": ",".join(params_at_bound)})
    except Exception as exc:                    # noqa: BLE001 - report, never crash
        fit_status, note = "failed", f"curve_fit did not converge: {exc}"
        log.warning("curve fit failed",
                    extra={"model": model_id, "compound": compound,
                           "error": str(exc)})

    # --- Absolute IC50, decided from the curve's VALUES, not its parameters ---
    #
    # The censoring decision is keyed to what the fitted curve actually does
    # at the edges of the tested range: evaluate it at the lowest and
    # highest tested dose and see whether 50% falls between them. It is
    # deliberately NOT keyed to log_midpoint.
    #
    # That distinction is not academic. An earlier version compared the
    # midpoint parameter against the range, and when the optimiser pegged
    # that parameter at a bound the comparison censored a curve that plainly
    # crossed 50%: ORG-LU-014 / paclitaxel on MC384-10233 was reported as
    # ">0.1 uM" with an Emax of 33.5%, which is self-contradictory. A
    # parameter can sit at a bound; the curve's value at a dose cannot lie.
    lo_conc, hi_conc = points[0].concentration_um, points[-1].concentration_um

    if fit_status == "failed":
        ic50, qualifier = None, "undetermined"
    else:
        v_lo = four_param_logistic(math.log10(lo_conc), top, bottom,
                                   log_midpoint, hill)
        v_hi = four_param_logistic(math.log10(hi_conc), top, bottom,
                                   log_midpoint, hill)
        if v_hi > 50.0:
            # Still above 50% at the strongest dose tested: the curve does
            # not cross inside the range, so there is nothing to report.
            ic50, qualifier, fit_status = hi_conc, ">", "censored"
            note = (f"the fitted curve is still at {v_hi:.1f}% viability at "
                    f"the highest tested concentration ({hi_conc:g} uM) and "
                    f"never crosses 50% inside the range; absolute IC50 "
                    f"censored, not extrapolated")
        elif v_lo < 50.0:
            ic50, qualifier, fit_status = lo_conc, "<", "censored"
            note = (f"the fitted curve is already at {v_lo:.1f}% viability at "
                    f"the lowest tested concentration ({lo_conc:g} uM); "
                    f"absolute IC50 censored, not extrapolated")
        else:
            # v_lo >= 50 >= v_hi, so a crossing exists inside the range.
            log_abs = _absolute_ic50(top, bottom, log_midpoint, hill)
            if log_abs is None:
                ic50, qualifier, fit_status = None, "undetermined", "failed"
                note = ("the curve brackets 50% across the tested range but "
                        "the crossing could not be solved; no IC50 reported")
            else:
                ic50, qualifier = 10.0 ** log_abs, "="

    _assert_censoring_consistent(model_id, compound, qualifier, emax, lowest,
                                 highest)

    # --- is the fitted lower plateau supported by data, or invented? ---
    #
    # A 4PL always returns a `bottom`, whether or not the experiment went far
    # enough to see one. Where the data never approached the plateau, that
    # number is extrapolation dressed as a measurement: ORG-LU-014 /
    # osimertinib fits a plateau of 21.7% from wells that never read below
    # 83.0%. Across the screen the gap averages 4.4 pp on curves that crossed
    # 50% and 15.8 pp (worst 61.2) on curves that did not.
    #
    # The test is whether the OBSERVED Emax got near the fitted plateau.
    plateau_observed = (
        bottom is not None
        and abs(emax - bottom) <= PLATEAU_TOLERANCE_PP)
    if bottom is not None and not plateau_observed:
        extra_note = (
            f"the fitted lower plateau ({bottom:.1f}%) is EXTRAPOLATED: the "
            f"wells never fell below {emax:.1f}%, so that plateau, and any "
            f"Emax read from the fit rather than from the data, is not "
            f"supported by this experiment")
        note = f"{note}; {extra_note}" if note else extra_note

    # --- replicate diagnostics: flagged, never silently absorbed ---
    outliers = _flag_outliers(points, wells)

    def _refit(obs):
        if len(obs) < 4:
            return None
        axs = np.array([x for x, _ in obs], dtype=float)
        ays = np.array([y for _, y in obs], dtype=float)
        try:
            pp, _ = curve_fit(
                four_param_logistic, axs, ays,
                p0=[min(100.0, ays.max()), max(0.0, ays.min()),
                    float(np.median(axs)), 1.0],
                bounds=([0.0, -50.0, axs.min() - 3.0, 0.1],
                        [200.0, 100.0, axs.max() + 3.0, 5.0]),
                maxfev=20000)
            la = _absolute_ic50(*[float(v) for v in pp])
            return 10.0 ** la if la is not None else None
        except Exception:                       # noqa: BLE001
            return None

    stability = _stability(observations, _refit) if qualifier == "=" else None
    if outliers:
        log.info("replicate outliers flagged but kept in the fit",
                 extra={"event": "replicate_outliers_flagged",
                        "model": model_id, "compound": compound,
                        "outlier_wells": ",".join(outliers),
                        "n_outliers": len(outliers),
                        "ic50_stability_ratio": (round(stability, 3)
                                                 if stability else None)})

    result = DoseResponse(
        model_id=model_id, compound=compound, plate_barcodes=barcodes,
        n_points=len(points), n_wells=len(observations),
        min_conc_um=points[0].concentration_um,
        max_conc_um=points[-1].concentration_um,
        ic50_um=ic50, ic50_qualifier=qualifier, emax_viability_pct=emax,
        auc=auc, hill_slope=hill, fit_top=top, fit_bottom=bottom,
        ic50_relative_um=ic50_relative,
        fit_status=fit_status, fit_note=note, qc_status=qc_status,
        worst_point_cv_pct=_worst_point_cv(points), flags=flags, points=points,
        outlier_wells=outliers, ic50_stability_ratio=stability,
        plateau_observed=plateau_observed,
    )

    log.info(
        "fitted dose response",
        extra={
            "model": model_id, "compound": compound,
            "plates": ",".join(barcodes),
            "n_points": len(points), "n_wells_fitted": len(observations),
            "ic50_um": round(ic50, 6) if ic50 else None,
            "ic50_qualifier": qualifier,
            "ic50_definition": "absolute: fitted curve crosses 50% of vehicle",
            "ic50_relative_um": (round(ic50_relative, 6)
                                 if ic50_relative else None),
            "fit_top_pct": round(top, 2) if top is not None else None,
            "fit_bottom_pct": round(bottom, 2) if bottom is not None else None,
            "emax_viability_pct": round(emax, 2),
            "auc": round(auc, 4) if auc is not None else None,
            "hill_slope": round(hill, 3) if hill else None,
            "worst_point_cv_pct": (round(result.worst_point_cv_pct, 1)
                                   if result.worst_point_cv_pct else None),
            "plateau_observed": plateau_observed,
            "n_outlier_wells": len(outliers),
            "ic50_stability_ratio": (round(stability, 3) if stability else None),
            "params_at_bound": ",".join(params_at_bound),
            "fit_status": fit_status, "fit_note": note,
            "qc_status": qc_status, "flags": flags,
        },
    )
    return result


def fit_all(plates: list[PlateData]) -> list[DoseResponse]:
    """Fit every model x compound, grouping plates of the same model."""
    groups: dict[tuple[str, str], list[PlateData]] = {}
    for plate in plates:
        if plate.is_superseded:
            continue
        for compound in {w.compound for w in plate.wells if w.compound}:
            groups.setdefault((plate.run.model_id, compound), []).append(plate)

    results = [fit_curve(model, compound, group)
               for (model, compound), group in sorted(groups.items())]
    log.info(
        "fitting complete",
        extra={
            "n_curves": len(results),
            "n_censored": sum(1 for r in results if r.fit_status == "censored"),
            "n_failed": sum(1 for r in results if r.fit_status == "failed"),
            "n_excluded_plate_failed": sum(
                1 for r in results if r.fit_status == "excluded_plate_failed"),
        },
    )
    return results
