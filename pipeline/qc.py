"""Plate-level quality control.

Z-prime factor (Zhang, Chung & Oldenburg 1999):

    Z' = 1 - 3 * (sd_vehicle + sd_kill) / |mean_vehicle - mean_kill|

It asks whether the separation between the two controls is large compared
with their scatter, so it measures whether the plate could detect an effect
at all. Conventionally > 0.5 is an excellent assay, 0 to 0.5 marginal.

The threshold and rule version live in config/mappings.yaml and are stored
with every verdict, so a stored result can always be traced to the rule that
judged it. This lab has already changed its own threshold once (v1.2 passed
at Z' >= 0.3, v1.4 requires >= 0.5), which is exactly why the version is
recorded rather than assumed.

QC is computed AFTER exclusions (decision): Z' then describes the data
actually used to produce results. The well counts behind each metric are
stored so that choice stays visible.
"""

from __future__ import annotations

import logging
import statistics as st
from dataclasses import dataclass

from pipeline import config
from pipeline.transform import PlateData

log = logging.getLogger(__name__)


@dataclass
class PlateQC:
    plate_barcode: str
    rule_version: str
    z_prime: float | None
    vehicle_mean_rlu: float | None
    vehicle_sd_rlu: float | None
    vehicle_cv_pct: float | None
    kill_mean_rlu: float | None
    kill_sd_rlu: float | None
    kill_cv_pct: float | None
    n_vehicle: int
    n_kill: int
    n_excluded_wells: int
    signal_window: float | None       # vehicle mean / kill mean (S/B)
    pct_unreadable: float | None      # wells the instrument could not measure
    pct_above_100: float | None       # treatment wells brighter than vehicle
    worst_replicate_gap_pct: float | None
    worst_replicate_compound: str | None
    qc_status: str                    # PASS | FAIL | INDETERMINATE
    qc_reasons: list[str]


def _stats(values: list[float]) -> tuple[float | None, float | None, float | None]:
    if len(values) < 2:
        return (values[0] if values else None), None, None
    mean = st.fmean(values)
    sd = st.stdev(values)
    cv = (sd / mean * 100.0) if mean else None
    return mean, sd, cv


def _replicate_disagreement(plate: PlateData) -> tuple[float | None, str | None]:
    """Largest disagreement between row pairs dosed identically.

    Each compound occupies a PAIR of plate rows at the same concentrations, so
    the two rows are replicates of each other. Comparing their median
    viability isolates a row-level dispensing problem that a plate-wide
    metric like Z\' cannot see, because Z\' only looks at the control columns.

    Returns (worst gap in percentage points, which compound).
    """
    by_compound: dict[str, dict[str, list[float]]] = {}
    for well in plate.wells:
        if well.well_type != "treatment" or well.is_excluded:
            continue
        if well.viability_pct is None or well.compound is None:
            continue
        by_compound.setdefault(well.compound, {}).setdefault(
            well.well_row, []).append(well.viability_pct)

    worst_gap, worst_compound = None, None
    for compound, rows in by_compound.items():
        medians = [st.median(v) for v in rows.values() if v]
        if len(medians) < 2:
            continue
        gap = max(medians) - min(medians)
        if worst_gap is None or gap > worst_gap:
            worst_gap, worst_compound = gap, compound
    return worst_gap, worst_compound


def assess(plate: PlateData) -> PlateQC:
    settings = config.load()["qc"]
    rule_version = settings["rule_version"]
    z_min = settings["z_prime_min"]
    cv_max = settings["control_cv_max_pct"]

    vehicle = [w.raw_rlu for w in plate.wells
               if w.well_type == "vehicle" and not w.is_excluded and w.raw_rlu is not None]
    kill = [w.raw_rlu for w in plate.wells
            if w.well_type == "positive_control" and not w.is_excluded
            and w.raw_rlu is not None]

    v_mean, v_sd, v_cv = _stats(vehicle)
    k_mean, k_sd, k_cv = _stats(kill)

    reasons: list[str] = []
    z_prime = None

    # --- diagnostics on the read as a whole ---
    n_wells = len(plate.wells) or 1
    pct_unreadable = 100.0 * sum(1 for w in plate.wells if w.raw_rlu is None) / n_wells
    treatment = [w for w in plate.wells
                 if w.well_type == "treatment" and w.viability_pct is not None]
    pct_above_100 = (100.0 * sum(1 for w in treatment if w.viability_pct > 100.0)
                     / len(treatment)) if treatment else None
    if pct_unreadable > settings.get("max_unreadable_pct", 5.0):
        reasons.append(
            f"{pct_unreadable:.1f}% of wells were unreadable, above the "
            f"{settings['max_unreadable_pct']}% limit")
    if (pct_above_100 is not None
            and pct_above_100 > settings.get("max_above_100_pct", 20.0)):
        reasons.append(
            f"{pct_above_100:.1f}% of treatment wells read above 100% viability, "
            f"above the {settings['max_above_100_pct']}% limit; suggests the "
            f"vehicle controls are not representative of the plate")

    # --- minimum usable controls per side ---
    min_controls = settings.get("min_control_wells_per_side", 3)
    enough_controls = len(vehicle) >= min_controls and len(kill) >= min_controls
    if not enough_controls:
        reasons.append(
            f"only {len(vehicle)} vehicle and {len(kill)} usable kill wells "
            f"remain after exclusions; at least {min_controls} per side are "
            f"needed for Z' to mean anything")

    # --- control sanity: vehicle MUST be brighter than kill ---
    # Vehicle wells hold untreated cells; kill wells hold cells poisoned with
    # staurosporine. The reverse ordering is physically impossible, so the
    # plate is mislabelled, misoriented or the controls were swapped, and no
    # viability derived from it means anything. Checked explicitly so the
    # failure is reported rather than only surfacing as a strange curve.
    control_order_ok = True
    if settings.get("vehicle_must_exceed_kill", True):
        if v_mean is None or k_mean is None:
            control_order_ok = False
        elif v_mean <= k_mean:
            control_order_ok = False
            reasons.append(
                f"vehicle controls ({v_mean:,.0f} RLU) are not brighter than "
                f"kill controls ({k_mean:,.0f} RLU), which is physically "
                f"impossible; the plate is misoriented, mislabelled or its "
                f"controls were swapped"
            )

    min_window = settings.get("min_signal_window")
    if (min_window and v_mean and k_mean and k_mean > 0
            and v_mean > k_mean and (v_mean / k_mean) < min_window):
        reasons.append(
            f"signal window {v_mean / k_mean:.1f}x is below the required "
            f"{min_window}x; too little dynamic range to measure a dose response"
        )
        control_order_ok = False

    # --- replicate agreement: row pairs of the same compound must match ---
    worst_gap, worst_compound = _replicate_disagreement(plate)
    max_gap = settings.get("replicate_row_max_gap_pct")
    replicates_ok = True
    if max_gap is not None and worst_gap is not None and worst_gap > max_gap:
        replicates_ok = False
        reasons.append(
            f"replicate rows for {worst_compound} differ by {worst_gap:.0f}% "
            f"(limit {max_gap}%); the two rows receive identical doses, so a "
            f"systematic gap points at uneven dispensing rather than biology"
        )

    if None in (v_mean, v_sd, k_mean, k_sd):
        status = "INDETERMINATE"
        reasons.append(
            f"not enough control wells to assess (vehicle n={len(vehicle)}, "
            f"kill n={len(kill)})"
        )
    else:
        separation = abs(v_mean - k_mean)
        if separation == 0:
            status = "FAIL"
            reasons.append("vehicle and kill controls have the same mean signal")
        else:
            z_prime = 1.0 - 3.0 * (v_sd + k_sd) / separation
            status = ("PASS" if (control_order_ok and replicates_ok
                                 and enough_controls) else "FAIL")
            if z_prime < z_min:
                status = "FAIL"
                reasons.append(
                    f"Z' {z_prime:.3f} is below the {rule_version} threshold of {z_min}"
                )
            if v_cv is not None and v_cv > cv_max:
                status = "FAIL"
                reasons.append(
                    f"vehicle control CV {v_cv:.1f}% exceeds {cv_max}%"
                )
            if k_cv is not None and k_cv > cv_max:
                # The kill controls sit near the detector floor, where a high
                # CV on a tiny mean is expected and harmless. Noted, not fatal.
                reasons.append(
                    f"kill control CV {k_cv:.1f}% exceeds {cv_max}% (noted only: "
                    f"these wells sit near the detector floor, where a large "
                    f"relative spread on a small mean is expected)"
                )

    signal_window = (v_mean / k_mean) if (v_mean and k_mean) else None

    qc = PlateQC(
        plate_barcode=plate.plate_barcode, rule_version=rule_version,
        z_prime=z_prime,
        vehicle_mean_rlu=v_mean, vehicle_sd_rlu=v_sd, vehicle_cv_pct=v_cv,
        kill_mean_rlu=k_mean, kill_sd_rlu=k_sd, kill_cv_pct=k_cv,
        n_vehicle=len(vehicle), n_kill=len(kill),
        n_excluded_wells=sum(1 for w in plate.wells if w.is_excluded),
        signal_window=signal_window,
        pct_unreadable=pct_unreadable,
        pct_above_100=pct_above_100,
        worst_replicate_gap_pct=worst_gap,
        worst_replicate_compound=worst_compound,
        qc_status=status, qc_reasons=reasons,
    )

    # Stamp the verdict onto the plate so downstream fitting cannot lose it.
    plate.qc_status = status
    plate.qc_reasons = list(reasons)

    log.log(
        logging.WARNING if status != "PASS" else logging.INFO,
        "plate QC decision",
        extra={
            "plate": plate.plate_barcode,
            "qc_status": status,
            "rule_version": rule_version,
            "z_prime": round(z_prime, 4) if z_prime is not None else None,
            "z_prime_threshold": z_min,
            "vehicle_cv_pct": round(v_cv, 2) if v_cv is not None else None,
            "kill_cv_pct": round(k_cv, 2) if k_cv is not None else None,
            "n_vehicle": len(vehicle),
            "n_kill": len(kill),
            "signal_window": round(signal_window, 1) if signal_window else None,
            "control_order_ok": control_order_ok,
            "enough_controls": enough_controls,
            "pct_unreadable": round(pct_unreadable, 2),
            "pct_above_100": (round(pct_above_100, 2)
                              if pct_above_100 is not None else None),
            "worst_replicate_gap_pct": (round(worst_gap, 1)
                                        if worst_gap is not None else None),
            "worst_replicate_compound": worst_compound,
            "reasons": reasons,
        },
    )
    return qc
