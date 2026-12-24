"""Independent data checks that confirm or refute what the bench notes claim.

A bench note is a CLAIM, not an instruction. Every annotation in
config/annotations.yaml names a check here via `verified_by`, and the
pipeline applies the change only when that check passes against the data.

The point is that the data, not the prose, decides:

  * a note that is right gets its change applied, with the evidence recorded
  * a note that is wrong (or describes a different plate) is refused, loudly
  * a plate that is rotated but was never written down is still caught,
    because the same checks run regardless of whether a note exists

Checks return a result rather than raising, so the caller can record the
outcome either way. A claim nobody can check (a pending mycoplasma test)
has no `verified_by` and becomes a Flag requiring human confirmation.
"""

from __future__ import annotations

import logging
import statistics as st
from dataclasses import dataclass, field
from typing import Callable

from pipeline import config

log = logging.getLogger(__name__)

ROW_LETTERS = "ABCDEFGHIJKLMNOP"


@dataclass
class VerificationResult:
    check: str
    passed: bool
    evidence: str
    # The actual numbers the verdict rests on, as structured fields rather
    # than prose, so the JSONL log can be queried and a reader can redo the
    # arithmetic instead of taking the sentence on trust.
    values: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.passed


@dataclass
class VerificationContext:
    plate_barcode: str
    layout: object | None = None
    read: object | None = None
    reads_for_plate: list = field(default_factory=list)
    known_models: set[str] = field(default_factory=set)
    model_id: str | None = None
    rows: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)


def _raw_by_well(read) -> dict[tuple[str, int], float]:
    return {(w.well_row, w.well_col): w.raw_rlu
            for w in read.wells if w.raw_rlu is not None}


def _rotate(row: str, col: int, n_cols: int, degrees: int = 180) -> tuple[str, int]:
    if degrees != 180:
        raise ValueError(f"unsupported rotation {degrees} for a 16x24 plate")
    return ROW_LETTERS[len(ROW_LETTERS) - 1 - ROW_LETTERS.index(row)], n_cols + 1 - col


def _control_medians(read, layout, *, rotated: bool) -> tuple[float | None, float | None]:
    values = _raw_by_well(read)
    n_cols = config.load()["reader"]["grid_cols"]

    def median_for(kind: str) -> float | None:
        points = []
        for (row, col), spec in layout.wells.items():
            if spec.well_type != kind:
                continue
            key = _rotate(row, col, n_cols) if rotated else (row, col)
            if key in values:
                points.append(values[key])
        return st.median(points) if points else None

    return median_for("vehicle"), median_for("positive_control")


def _is_rotated(read, layout) -> bool:
    """Is this read 180 degrees out relative to its layout?

    Decided the same way `controls_inverted` decides it -- vehicle wells must
    read brighter than kill wells -- so a check that normalizes a plate uses
    the orientation the pipeline will use. Returns False when neither
    orientation is sane, leaving the caller to refuse on the control medians.
    """
    vehicle, kill = _control_medians(read, layout, rotated=False)
    if vehicle is not None and kill is not None and vehicle > kill:
        return False
    rot_vehicle, rot_kill = _control_medians(read, layout, rotated=True)
    return (rot_vehicle is not None and rot_kill is not None
            and rot_vehicle > rot_kill)


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def controls_inverted(ctx: VerificationContext) -> VerificationResult:
    """Vehicle wells read dimmer than kill wells: the plate is misoriented.

    Vehicle wells hold untreated cells and kill wells hold cells poisoned
    with staurosporine, so vehicle must be brighter. The reverse is
    physically impossible and means the plate is not in the orientation the
    layout assumes.
    """
    vehicle, kill = _control_medians(ctx.read, ctx.layout, rotated=False)
    if vehicle is None or kill is None:
        return VerificationResult("controls_inverted", False,
                                  "control wells not found in this read")

    rot_vehicle, rot_kill = _control_medians(ctx.read, ctx.layout, rotated=True)
    values = {
        "vehicle_median_as_read": round(vehicle, 1),
        "kill_median_as_read": round(kill, 1),
        "vehicle_over_kill_as_read": (round(vehicle / kill, 2) if kill else None),
        "vehicle_median_if_rotated": (round(rot_vehicle, 1)
                                      if rot_vehicle is not None else None),
        "kill_median_if_rotated": (round(rot_kill, 1)
                                   if rot_kill is not None else None),
        "vehicle_over_kill_if_rotated": (round(rot_vehicle / rot_kill, 2)
                                         if rot_vehicle and rot_kill else None),
    }

    if vehicle > kill:
        return VerificationResult(
            "controls_inverted", False,
            f"controls are in the expected order as read: vehicle "
            f"{vehicle:,.0f} RLU > kill {kill:,.0f} RLU "
            f"({vehicle / kill:.0f}x window); no rotation needed",
            values)

    if rot_vehicle is None or rot_kill is None or rot_vehicle <= rot_kill:
        return VerificationResult(
            "controls_inverted", False,
            f"controls are inverted as read (vehicle {vehicle:,.0f} < kill "
            f"{kill:,.0f}) but rotating does NOT fix it; the cause is not "
            f"rotation and the plate must not be silently transformed",
            values)

    return VerificationResult(
        "controls_inverted", True,
        f"as read, vehicle {vehicle:,.0f} RLU < kill {kill:,.0f} RLU, which is "
        f"physically impossible because vehicle wells hold untreated cells; "
        f"after a 180 degree rotation vehicle {rot_vehicle:,.0f} > kill "
        f"{rot_kill:,.0f} ({rot_vehicle / rot_kill:.0f}x window), restoring "
        f"the expected order",
        values)


def row_vehicle_depressed(ctx: VerificationContext) -> VerificationResult:
    """A row's OWN vehicle wells are depressed: a physical artifact, not a drug.

    This is the discriminator that separates the dried row P of MC384-10234
    from row O of the same plate, which is low because osimertinib genuinely
    works on an EGFR-mutant line. A drug cannot dim its own vehicle controls.
    """
    fraction = config.load()["qc"]["row_vehicle_artifact_fraction"]
    values = _raw_by_well(ctx.read)
    layout = ctx.layout

    all_vehicle = [values[(r, c)] for (r, c), spec in layout.wells.items()
                   if spec.well_type == "vehicle" and (r, c) in values]
    if not all_vehicle:
        return VerificationResult("row_vehicle_depressed", False,
                                  "no vehicle wells found on this plate")
    plate_median = st.median(all_vehicle)

    details, confirmed = [], []
    # NB: a separate name from `values` above, which holds the raw wells.
    numbers: dict = {"plate_vehicle_median": round(plate_median, 1)}
    for row in ctx.rows:
        row_vehicle = [values[(r, c)] for (r, c), spec in layout.wells.items()
                       if spec.well_type == "vehicle" and r == row and (r, c) in values]
        if not row_vehicle:
            details.append(f"row {row}: no vehicle wells on this row, cannot verify")
            numbers[f"row_{row}_vehicle_median"] = None
            continue
        row_median = st.median(row_vehicle)
        ratio = row_median / plate_median if plate_median else 0.0
        ok = ratio < fraction
        confirmed.append(ok)
        numbers[f"row_{row}_vehicle_median"] = round(row_median, 1)
        numbers[f"row_{row}_vehicle_fraction_of_plate"] = round(ratio, 3)
        numbers[f"row_{row}_n_vehicle_wells"] = len(row_vehicle)
        numbers["artifact_threshold_fraction"] = fraction
        details.append(
            f"row {row}: own vehicle wells median {row_median:,.0f} vs plate "
            f"vehicle median {plate_median:,.0f} ({ratio:.0%}, n={len(row_vehicle)}) "
            f"-> {'depressed, artifact confirmed' if ok else 'NORMAL, not an artifact'}"
        )

    return VerificationResult(
        "row_vehicle_depressed",
        bool(confirmed) and all(confirmed),
        "; ".join(details),
        numbers,
    )


def colder_read_is_dimmer(ctx: VerificationContext) -> VerificationResult:
    """The superseded read really was colder AND dimmer than the kept one."""
    wanted_keep = str(ctx.payload.get("keep_read_time", ""))
    wanted_drop = str(ctx.payload.get("supersede_read_time", ""))

    def find(stamp: str):
        return next((r for r in ctx.reads_for_plate
                     if r.read_time and str(r.read_time) == stamp), None)

    keep, drop = find(wanted_keep), find(wanted_drop)
    if keep is None or drop is None:
        return VerificationResult(
            "colder_read_is_dimmer", False,
            f"could not find both reads named in the annotation "
            f"(keep={wanted_keep!r}, supersede={wanted_drop!r})")

    def median(read):
        return st.median([w.raw_rlu for w in read.wells if w.raw_rlu is not None])

    keep_median, drop_median = median(keep), median(drop)
    colder = (drop.chamber_temp_c is not None and keep.chamber_temp_c is not None
              and drop.chamber_temp_c < keep.chamber_temp_c)
    dimmer = drop_median < keep_median
    ratio = drop_median / keep_median if keep_median else 0.0

    return VerificationResult(
        "colder_read_is_dimmer", bool(colder and dimmer),
        f"superseded read at {drop.chamber_temp_c}C median {drop_median:,.0f}; "
        f"kept read at {keep.chamber_temp_c}C median {keep_median:,.0f} "
        f"({ratio:.0%} of the kept read) -> "
        f"{'colder and dimmer, consistent with a pre-equilibration read'
           if colder and dimmer else 'does NOT match the claimed pattern'}",
        {
            "superseded_read_time": str(drop.read_time),
            "superseded_chamber_temp_c": drop.chamber_temp_c,
            "superseded_median_rlu": round(drop_median, 1),
            "kept_read_time": str(keep.read_time),
            "kept_chamber_temp_c": keep.chamber_temp_c,
            "kept_median_rlu": round(keep_median, 1),
            "superseded_over_kept": round(ratio, 3),
            "is_colder": colder,
            "is_dimmer": dimmer,
        })


def model_absent_from_registry(ctx: VerificationContext) -> VerificationResult:
    """The model ID being corrected really is absent, and its replacement present."""
    claimed_from = ctx.payload.get("from")
    claimed_to = ctx.payload.get("to")
    from_present = config.canonical_model(claimed_from) in ctx.known_models
    to_present = config.canonical_model(claimed_to) in ctx.known_models
    return VerificationResult(
        "model_absent_from_registry",
        (not from_present) and to_present,
        f"{claimed_from} in model_registry.csv: {from_present}; "
        f"{claimed_to} in model_registry.csv: {to_present} -> "
        f"{'correction targets a real model and replaces a non-existent one'
           if (not from_present) and to_present
           else 'the registry does NOT support this correction'}",
        {
            "claimed_from": str(claimed_from),
            "claimed_to": str(claimed_to),
            "from_in_registry": from_present,
            "to_in_registry": to_present,
        })


def no_reader_data_exists(ctx: VerificationContext) -> VerificationResult:
    """A run claimed to be discarded really has no reader data."""
    found = len(ctx.reads_for_plate)
    return VerificationResult(
        "no_reader_data_exists", found == 0,
        f"{found} reader export(s) found for {ctx.plate_barcode} -> "
        f"{'none, consistent with a discarded run' if found == 0
           else 'data EXISTS, so the run was not discarded'}",
        {"n_reader_exports_found": found})


def replicate_rows_disagree(ctx: VerificationContext) -> VerificationResult:
    """Row pairs dosed with the same compound disagree beyond tolerance.

    Each compound occupies a PAIR of plate rows at identical concentrations,
    so the two rows are replicates of each other. A large systematic gap
    between their median viabilities points at uneven dispensing rather than
    biology, which is what the MC384-10237 note claims.

    Computed here from the read and the layout alone, deliberately NOT read
    back from `plate_qc`: these checks exist to be independent of the
    pipeline stage they corroborate, so this one repeats the normalization
    rather than trusting transform's copy of it. It uses the same tolerance
    (`qc.replicate_row_max_gap_pct`) so the two cannot drift apart.

    `passed` answers only "does the gap clear the configured gate?". On
    MC384-10237 it does NOT -- the gap is real and far above the rest of the
    batch, but sits under the gate -- and the evidence says so in those words
    rather than reporting a bare False. A flag changes no data, so it is
    raised either way; what this supplies is the number behind it.
    """
    gate = config.load()["qc"]["replicate_row_max_gap_pct"]
    read, layout = ctx.read, ctx.layout
    if read is None or layout is None:
        return VerificationResult(
            "replicate_rows_disagree", False,
            "no read or layout available to compute replicate agreement",
            {"replicate_row_max_gap_pct": gate})

    rotated = _is_rotated(read, layout)
    vehicle, kill = _control_medians(read, layout, rotated=rotated)
    if vehicle is None or kill is None or vehicle <= kill:
        return VerificationResult(
            "replicate_rows_disagree", False,
            "controls will not support normalization, so replicate rows "
            "cannot be compared on this read",
            {"replicate_row_max_gap_pct": gate})

    span = vehicle - kill
    raw = _raw_by_well(read)
    n_cols = config.load()["reader"]["grid_cols"]

    # compound -> layout row -> viabilities of its treatment wells
    by_compound: dict[str, dict[str, list[float]]] = {}
    for (row, col), spec in layout.wells.items():
        if spec.well_type != "treatment" or not spec.compound:
            continue
        key = _rotate(row, col, n_cols) if rotated else (row, col)
        if key not in raw:
            continue
        viability = 100.0 * (raw[key] - kill) / span
        by_compound.setdefault(spec.compound, {}).setdefault(row, []).append(
            viability)

    worst_gap, worst_compound, worst_rows = None, None, {}
    for compound, rows in by_compound.items():
        medians = {r: st.median(v) for r, v in rows.items() if v}
        if len(medians) < 2:
            continue
        gap = max(medians.values()) - min(medians.values())
        if worst_gap is None or gap > worst_gap:
            worst_gap, worst_compound, worst_rows = gap, compound, medians

    if worst_gap is None:
        return VerificationResult(
            "replicate_rows_disagree", False,
            "no compound on this layout occupies more than one row, so there "
            "are no replicate rows to compare",
            {"replicate_row_max_gap_pct": gate})

    detail = ", ".join(f"row {r} {m:.1f}%"
                       for r, m in sorted(worst_rows.items()))
    values = {
        "worst_replicate_gap_pct": round(worst_gap, 2),
        "worst_replicate_compound": worst_compound,
        "replicate_row_max_gap_pct": gate,
        "rotation_applied": rotated,
        "vehicle_median_rlu": round(vehicle, 1),
        "kill_median_rlu": round(kill, 1),
    }
    for row, median in worst_rows.items():
        values[f"row_{row}_median_viability_pct"] = round(median, 2)

    if worst_gap > gate:
        return VerificationResult(
            "replicate_rows_disagree", True,
            f"replicate rows for {worst_compound} ({detail}) differ by "
            f"{worst_gap:.1f} points of viability, above the {gate}-point "
            f"gate; the rows receive identical doses, so a gap this size is "
            f"uneven dispensing rather than biology -- the note is confirmed "
            f"by the data",
            values)

    return VerificationResult(
        "replicate_rows_disagree", False,
        f"the largest replicate-row disagreement is {worst_gap:.1f} points of "
        f"viability for {worst_compound} ({detail}), which is BELOW the "
        f"{gate}-point gate in config/mappings.yaml, so the QC rule does not "
        f"fire on it. The gap is still the largest in the batch and the note "
        f"is recorded as a caveat; this plate's QC verdict rests on Z' "
        f"instead. See 'Problems found but not fixed' in DECISIONS.md",
        values)


CHECKS: dict[str, Callable[[VerificationContext], VerificationResult]] = {
    "controls_inverted": controls_inverted,
    "row_vehicle_depressed": row_vehicle_depressed,
    "colder_read_is_dimmer": colder_read_is_dimmer,
    "model_absent_from_registry": model_absent_from_registry,
    "no_reader_data_exists": no_reader_data_exists,
    "replicate_rows_disagree": replicate_rows_disagree,
}


def run_check(name: str, ctx: VerificationContext) -> VerificationResult:
    if name not in CHECKS:
        raise KeyError(
            f"annotation names verified_by={name!r}, which is not a known "
            f"check. Known checks: {sorted(CHECKS)}"
        )
    result = CHECKS[name](ctx)
    # Always INFO here. A check returning False is not inherently a problem:
    # for `controls_inverted`, False means the plate is correctly oriented,
    # which is the GOOD outcome. Only the caller knows whether a particular
    # result is bad news, so escalating to WARNING/ERROR is the caller's job.
    log.info(
        "verification check",
        extra={
            "plate": ctx.plate_barcode,
            "check": name,
            "passed": result.passed,
            "evidence": result.evidence,
            # The numbers the verdict rests on, as queryable fields.
            **{f"value_{k}": v for k, v in result.values.items()},
        },
    )
    return result
