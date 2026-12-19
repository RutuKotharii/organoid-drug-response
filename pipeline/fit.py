"""Dose-response fitting: IC50, Emax and AUC per model x compound.

Model: 4-parameter log-logistic, fitted on log10(concentration).

    viability(x) = bottom + (top - bottom) / (1 + 10 ** ((log_ic50 - x) * hill))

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
divided by the width of the tested log range, giving 0-1 where 1 means no
effect anywhere. Normalising makes compounds comparable only when their
tested ranges match, so the range is stored alongside.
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
    ic50_um: float | None
    ic50_qualifier: str           # '=' | '>' | '<' | 'undetermined'
    emax_viability_pct: float | None
    auc: float | None
    hill_slope: float | None
    fit_top: float | None
    fit_bottom: float | None
    fit_status: str               # ok | censored | failed | insufficient_points
                                  # | excluded_plate_failed
    fit_note: str
    qc_status: str
    # Largest coefficient of variation among replicate wells at any single
    # concentration. Answers "how noisy were the replicates?", which no
    # plate-level control metric can: Z' only looks at the control columns.
    worst_point_cv_pct: float | None = None
    # Open caveats carried from the contributing plates, so a flagged but
    # passing plate (e.g. the unresolved mycoplasma on MC384-10238) travels
    # with every results row rather than being left behind in another table.
    flags: list[str] = field(default_factory=list)
    points: list[DosePoint] = field(default_factory=list)


def four_param_logistic(x, bottom, top, log_ic50, hill):
    return bottom + (top - bottom) / (1.0 + 10.0 ** ((log_ic50 - x) * hill))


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
        fit_status=fit_status, fit_note=note, qc_status=qc_status, flags=flags,
    )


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
    bottom = top = log_ic50 = hill = None
    try:
        guess = [max(0.0, lowest), min(100.0, highest), float(np.median(xs)), 1.0]
        bounds = ([-50.0, 0.0, xs.min() - 3.0, 0.1],
                  [100.0, 200.0, xs.max() + 3.0, 10.0])
        popt, _ = curve_fit(four_param_logistic, xs, ys, p0=guess,
                            bounds=bounds, maxfev=20000)
        bottom, top, log_ic50, hill = (float(v) for v in popt)
    except Exception as exc:                    # noqa: BLE001 - report, never crash
        fit_status, note = "failed", f"curve_fit did not converge: {exc}"
        log.warning("curve fit failed",
                    extra={"model": model_id, "compound": compound,
                           "error": str(exc)})

    if lowest > 50.0:
        ic50, qualifier, fit_status = points[-1].concentration_um, ">", "censored"
        note = (f"viability never falls below 50% within the tested range "
                f"(lowest observed {lowest:.1f}% at "
                f"{points[-1].concentration_um:g} uM); IC50 censored, not "
                f"extrapolated")
    elif highest < 50.0:
        ic50, qualifier, fit_status = points[0].concentration_um, "<", "censored"
        note = (f"viability is already below 50% at the lowest tested "
                f"concentration ({highest:.1f}%); IC50 censored")
    elif fit_status == "failed":
        ic50, qualifier = None, "undetermined"
    else:
        ic50, qualifier = 10.0 ** log_ic50, "="
        if not (points[0].concentration_um <= ic50 <= points[-1].concentration_um):
            ic50, qualifier, fit_status = points[-1].concentration_um, ">", "censored"
            note = ("fitted IC50 fell outside the tested range, so it is "
                    "reported as censored rather than extrapolated")

    result = DoseResponse(
        model_id=model_id, compound=compound, plate_barcodes=barcodes,
        n_points=len(points), n_wells=len(observations),
        min_conc_um=points[0].concentration_um,
        max_conc_um=points[-1].concentration_um,
        ic50_um=ic50, ic50_qualifier=qualifier, emax_viability_pct=emax,
        auc=auc, hill_slope=hill, fit_top=top, fit_bottom=bottom,
        fit_status=fit_status, fit_note=note, qc_status=qc_status,
        worst_point_cv_pct=_worst_point_cv(points), flags=flags, points=points,
    )

    log.info(
        "fitted dose response",
        extra={
            "model": model_id, "compound": compound,
            "plates": ",".join(barcodes),
            "n_points": len(points), "n_wells_fitted": len(observations),
            "ic50_um": round(ic50, 6) if ic50 else None,
            "ic50_qualifier": qualifier,
            "emax_viability_pct": round(emax, 2),
            "auc": round(auc, 4) if auc is not None else None,
            "hill_slope": round(hill, 3) if hill else None,
            "worst_point_cv_pct": (round(result.worst_point_cv_pct, 1)
                                   if result.worst_point_cv_pct else None),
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
