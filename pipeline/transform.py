"""Turn parsed inputs into one tidy row per well per plate read.

Order of operations matters and is deliberate:

  1. choose which read of a plate counts (a plate read twice must not be
     counted twice)
  2. fix orientation BEFORE joining the layout, because a rotated plate
     assigns every well the wrong compound otherwise
  3. join the layout to get compound, concentration and well type
  4. apply exclusions, but only ones the data confirms
  5. normalize to percent viability using THIS plate's remaining controls

Nothing here trusts a bench note on its own. Every change is checked against
the data by a named check in pipeline/verification.py, and every correction
records both what the note said (citation) and what the data showed
(verification). A claim the data refuses is NOT applied; it becomes a flag.

Normalization (decision):
    viability % = 100 * (well - kill_median) / (vehicle_median - kill_median)

Anchoring 0% to the staurosporine wells rather than to zero RLU removes the
signal that is not live cells (plate glow, residual reagent). On these plates
that floor is roughly 5,000 RLU against a vehicle around 230,000, so ignoring
it would overstate viability at the bottom of every curve and bias Emax.
"""

from __future__ import annotations

import logging
import statistics as st
from dataclasses import dataclass, field

from pipeline import config, verification
from pipeline.annotations import Annotation, for_plate
from pipeline.parse_layouts import Layout
from pipeline.parse_reader import PlateRead
from pipeline.parse_run_sheet import PlateRun
from pipeline.records import Correction, Flag

log = logging.getLogger(__name__)

ROW_LETTERS = "ABCDEFGHIJKLMNOP"


@dataclass
class Well:
    plate_barcode: str
    read_time: str | None
    well_row: str
    well_col: int
    well_type: str
    compound: str | None
    concentration_um: float | None
    dose_index: int | None
    block: int | None
    raw_rlu: float | None
    token: str | None
    is_excluded: bool
    exclusion_reason: str | None
    viability_pct: float | None = None

    @property
    def well(self) -> str:
        return f"{self.well_row}{self.well_col}"


@dataclass
class PlateData:
    plate_barcode: str
    run: PlateRun
    layout: Layout
    read: PlateRead
    rotation_applied: bool
    rotation_degrees: int | None
    is_superseded: bool
    superseded_reason: str | None
    vehicle_median: float | None = None
    kill_median: float | None = None
    # Set by qc.assess() after the plate is built. Fitting reads it so a
    # failed plate's results are marked rather than silently passed off as
    # good. Starts as None so "not yet assessed" is distinguishable from PASS.
    qc_status: str | None = None
    qc_reasons: list[str] = field(default_factory=list)
    wells: list[Well] = field(default_factory=list)
    flags: list[Flag] = field(default_factory=list)


def _rotate(row: str, col: int, n_cols: int, degrees: int = 180) -> tuple[str, int]:
    """Rotate a well position. Only 180 preserves a 16x24 grid."""
    if degrees != 180:
        raise ValueError(
            f"rotation of {degrees} degrees is not supported on a "
            f"{len(ROW_LETTERS)}x{n_cols} plate; 90 and 270 would transpose it"
        )
    return ROW_LETTERS[len(ROW_LETTERS) - 1 - ROW_LETTERS.index(row)], n_cols + 1 - col


def choose_reads(reads: list[PlateRead], annotations: list[Annotation],
                 ) -> tuple[list[tuple[PlateRead, bool, str | None]], list[Correction]]:
    """Decide which read of each plate counts.

    A plate read more than once is resolved from an annotation where the data
    confirms it; otherwise the latest read wins and the fallback is logged, so
    the rule is never invisible.
    """
    by_plate: dict[str, list[PlateRead]] = {}
    for read in reads:
        by_plate.setdefault(read.plate_barcode, []).append(read)

    decided: list[tuple[PlateRead, bool, str | None]] = []
    corrections: list[Correction] = []

    for barcode, group in by_plate.items():
        if len(group) == 1:
            decided.append((group[0], False, None))
            continue

        keep: PlateRead | None = None
        reason = ""
        citation = ""
        evidence = ""

        for annotation in for_plate(annotations, barcode, "prefer_read"):
            result = verification.run_check(
                annotation.payload["verified_by"],
                verification.VerificationContext(
                    plate_barcode=barcode, reads_for_plate=group,
                    payload=annotation.payload,
                ),
            )
            if not result.passed:
                log.error(
                    "annotation claims a read should be superseded but the "
                    "data does not confirm it; falling back to the latest read",
                    extra={"plate": barcode, "evidence": result.evidence},
                )
                continue
            wanted = str(annotation.payload["keep_read_time"])
            keep = next((r for r in group
                         if r.read_time and str(r.read_time) == wanted), None)
            reason = annotation.reason
            citation = f"{annotation.source} — “{annotation.quote}”"
            evidence = result.evidence
            break

        if keep is None:
            keep = max(group, key=lambda r: r.read_time or r.position_in_file)
            reason = ("no verified annotation resolved the duplicate; kept the "
                      "latest read by timestamp")
            evidence = f"{len(group)} reads found; latest is {keep.read_time}"

        for read in group:
            is_superseded = read is not keep
            decided.append((read, is_superseded, reason if is_superseded else None))
            if is_superseded:
                corrections.append(Correction(
                    entity="plate_read",
                    entity_key=f"{barcode}@{read.read_time}",
                    field="is_superseded", old_value="False", new_value="True",
                    reason=reason, rule="resolve_duplicate_read",
                    citation=citation or read.source_file,
                    verification=evidence, verified=True,
                ))
            log.log(
                logging.WARNING if is_superseded else logging.INFO,
                "duplicate plate read resolved",
                extra={
                    "plate": barcode, "source_file": read.source_file,
                    "read_time": str(read.read_time),
                    "chamber_temp_c": read.chamber_temp_c,
                    "decision": "superseded" if is_superseded else "kept",
                    "reason": reason, "citation": citation,
                    "verification": evidence,
                },
            )
    return decided, corrections


def detect_rotation(read: PlateRead, layout: Layout) -> tuple[int | None, str]:
    """Return (degrees, evidence) if the plate needs rotating, else (None, why not).

    Inferred from the DATA, not from the bench notes, so an unrecorded
    rotation is caught too.
    """
    settings = config.load()["reader"]["orientation"]
    if not settings.get("enabled", True):
        return None, "orientation checking disabled in config"

    result = verification.run_check(
        "controls_inverted",
        verification.VerificationContext(
            plate_barcode=read.plate_barcode, layout=layout, read=read),
    )
    if not result.passed:
        return None, result.evidence

    allowed = settings.get("allowed_rotations_deg", [180])
    if 180 not in allowed:
        log.error(
            "plate needs a 180 degree rotation but config does not allow it",
            extra={"plate": read.plate_barcode, "allowed_rotations_deg": allowed},
        )
        return None, "180 degree rotation not permitted by config"
    return 180, result.evidence


def build_plate(read: PlateRead, run: PlateRun, layout: Layout,
                annotations: list[Annotation],
                *, is_superseded: bool, superseded_reason: str | None,
                manual_exclusions: dict[str, dict] | None = None,
                ) -> tuple[PlateData, list[Correction]]:
    """Join one plate read to its layout, apply verified changes, normalize.

    `manual_exclusions` maps a well address ('P13') to the ledger event that
    excluded it, replayed from outputs/manual_entries.jsonl. They are applied
    HERE, in the same place and the same way as every other exclusion, so a
    hand-excluded well flows through normalization, QC and fitting by exactly
    the route a pipeline-excluded one does. The app therefore never needs its
    own copy of any of that arithmetic.

    Addresses are LAYOUT positions, which is what the app displays and what
    `well_reads` stores -- so on a rotated plate (D1) a technician excluding
    the well they see on the heatmap excludes the well they meant.
    """
    corrections: list[Correction] = []
    flags: list[Flag] = list(run.flags)
    n_cols = config.load()["reader"]["grid_cols"]

    degrees, rotation_evidence = detect_rotation(read, layout)
    if degrees:
        # Cite the bench note if one exists, but the change rests on the data.
        notes = [a for a in for_plate(annotations, read.plate_barcode)
                 if a.payload.get("verified_by") == "controls_inverted"]
        citation = (f"{notes[0].source} — “{notes[0].quote}”" if notes
                    else "no bench note; detected from the data alone")
        corrections.append(Correction(
            entity="plate_read", entity_key=read.plate_barcode,
            field="orientation", old_value="as read",
            new_value=f"rotated {degrees} degrees",
            reason=("vehicle control wells read dimmer than kill-control wells, "
                    "which is physically impossible; rotating restores the "
                    "expected order"),
            rule="detect_plate_rotation", citation=citation,
            verification=rotation_evidence, verified=True,
        ))
        log.warning(
            "plate orientation corrected",
            extra={"plate": read.plate_barcode, "rotation_degrees": degrees,
                   "citation": citation, "verification": rotation_evidence},
        )

    plate = PlateData(
        plate_barcode=read.plate_barcode, run=run, layout=layout, read=read,
        rotation_applied=bool(degrees), rotation_degrees=degrees,
        is_superseded=is_superseded, superseded_reason=superseded_reason,
    )

    # --- rows the notes say to drop, applied only if the data agrees ---
    excluded_rows: dict[str, tuple[str, str, str]] = {}
    for annotation in for_plate(annotations, read.plate_barcode, "exclude_rows"):
        rows = [str(r).upper() for r in annotation.payload.get("rows", [])]
        result = verification.run_check(
            annotation.payload["verified_by"],
            verification.VerificationContext(
                plate_barcode=read.plate_barcode, layout=layout, read=read,
                rows=rows, payload=annotation.payload,
            ),
        )
        citation = f"{annotation.source} — “{annotation.quote}”"
        if not result.passed:
            flags.append(Flag(
                plate_barcode=read.plate_barcode, code="exclusion_unverified",
                severity="warning",
                message=(f"the notes ask to exclude row(s) {rows}, but the data "
                         f"does not confirm an artifact, so nothing was excluded"),
                citation=citation, verification=result.evidence,
                requires_confirmation=True,
            ))
            log.error(
                "row exclusion refused: the data does not confirm the claim",
                extra={"plate": read.plate_barcode, "rows": rows,
                       "citation": citation, "verification": result.evidence},
            )
            continue
        for row in rows:
            excluded_rows[row] = (annotation.reason, citation, result.evidence)

    for well_read in read.wells:
        # Rotation maps the physical well to the layout position it really held.
        if degrees:
            layout_row, layout_col = _rotate(
                well_read.well_row, well_read.well_col, n_cols, degrees)
        else:
            layout_row, layout_col = well_read.well_row, well_read.well_col

        spec = layout.wells[(layout_row, layout_col)]

        excluded, reason, citation, evidence = False, None, "", ""
        rule, verified = "exclude_well", True
        if well_read.token:
            tokens = config.load()["reader"]["tokens"]
            excluded = True
            reason = (f"instrument wrote {well_read.token!r} "
                      f"({tokens[well_read.token]['meaning']})")
            citation = f"{read.source_file} grid value"
            evidence = tokens[well_read.token]["note"].strip()
        elif layout_row in excluded_rows:
            excluded = True
            reason, citation, evidence = excluded_rows[layout_row]

        # A well the pipeline already excluded keeps the pipeline's reason:
        # "the instrument reported an overflow" is a fact about the
        # measurement, and a later guess at why should not overwrite it. The
        # manual event still reaches the audit trail through the ledger
        # mirror, so the technician's action is recorded either way.
        manual = (manual_exclusions or {}).get(f"{layout_row}{layout_col}")
        if manual and not excluded:
            excluded = True
            rule, verified = "manual_exclude_well", False
            reason = str(manual.get("reason") or "").strip()
            who = str(manual.get("operator") or "?")
            name = str(manual.get("operator_name") or "").strip()
            citation = (f"app — {who}" + (f" ({name})" if name else "")
                        + f", {manual.get('ts', '')}")
            # NOT verified, and the field says why rather than leaving a bare
            # False. The RLU value of a well with a bubble in it looks like
            # any other well; that is precisely why a person had to say so.
            evidence = ("bench observation; not checkable from the RLU "
                        "values, which is why a person recorded it")

        if excluded:
            corrections.append(Correction(
                entity="well",
                entity_key=f"{read.plate_barcode}:{layout_row}{layout_col}",
                field="is_excluded", old_value="False", new_value="True",
                reason=reason or "", rule=rule,
                citation=citation, verification=evidence, verified=verified,
            ))

        plate.wells.append(Well(
            plate_barcode=read.plate_barcode,
            read_time=str(read.read_time) if read.read_time else None,
            well_row=layout_row, well_col=layout_col,
            well_type=spec.well_type, compound=spec.compound,
            concentration_um=spec.concentration_um, dose_index=spec.dose_index,
            block=spec.block, raw_rlu=well_read.raw_rlu, token=well_read.token,
            is_excluded=excluded, exclusion_reason=reason,
        ))

    _normalize(plate)

    if degrees:
        flags.append(Flag(
            plate_barcode=read.plate_barcode, code="orientation_corrected",
            severity="info",
            message=f"plate was read {degrees} degrees out and was corrected",
            verification=rotation_evidence,
        ))
    if is_superseded:
        flags.append(Flag(
            plate_barcode=read.plate_barcode, code="superseded_read",
            severity="info",
            message=superseded_reason or "superseded by another read of this plate",
        ))

    # --- evidence for note-driven flags ---
    #
    # A `flag` annotation is raised by parse_run_sheet, which runs before the
    # layout is joined and before anything is normalized, so it cannot carry
    # the numbers behind it. Here both are available, so any flag whose
    # annotation names a `verified_by` check gets that check run and its
    # evidence recorded.
    #
    # The flag is NOT gated on the result, and that is the deliberate
    # difference from a Correction. A correction CHANGES data and is applied
    # only when the data confirms it; a flag changes nothing and only warns,
    # so suppressing it when a threshold happens not to trip would delete a
    # caveat a human wrote down. What the check decides is what the evidence
    # SAYS -- confirmed, or "the gap is real but below the gate" -- never
    # whether the reader is told.
    for annotation in for_plate(annotations, read.plate_barcode, "flag"):
        check = annotation.payload.get("verified_by")
        code = annotation.payload.get("code", "unspecified")
        if not check:
            continue
        result = verification.run_check(
            check,
            verification.VerificationContext(
                plate_barcode=read.plate_barcode, layout=layout, read=read,
                payload=annotation.payload,
            ),
        )
        for flag in flags:
            if flag.code == code and not flag.verification:
                flag.verification = result.evidence
        log.log(
            logging.INFO if result.passed else logging.WARNING,
            "flag evidence computed",
            extra={"plate": read.plate_barcode, "code": code,
                   "check": check, "confirmed": result.passed,
                   "verification": result.evidence, **result.values},
        )

    plate.flags = flags
    return plate, corrections


def _usable(wells: list[Well], kind: str) -> list[float]:
    return [
        w.raw_rlu for w in wells
        if w.well_type == kind and not w.is_excluded and w.raw_rlu is not None
    ]


def _normalize(plate: PlateData) -> None:
    """Percent viability from this plate's own controls, after exclusions."""
    vehicle = _usable(plate.wells, "vehicle")
    kill = _usable(plate.wells, "positive_control")

    if not vehicle or not kill:
        log.error(
            "cannot normalize: a control group is empty after exclusions",
            extra={"plate": plate.plate_barcode,
                   "n_vehicle": len(vehicle), "n_kill": len(kill)},
        )
        return

    plate.vehicle_median = st.median(vehicle)
    plate.kill_median = st.median(kill)
    span = plate.vehicle_median - plate.kill_median

    if span <= 0:
        # QC reports this as a failure too; normalization simply refuses.
        log.error(
            "cannot normalize: vehicle median is not above kill median",
            extra={"plate": plate.plate_barcode,
                   "vehicle_median": plate.vehicle_median,
                   "kill_median": plate.kill_median},
        )
        return

    for well in plate.wells:
        if well.raw_rlu is not None:
            well.viability_pct = 100.0 * (well.raw_rlu - plate.kill_median) / span

    log.info(
        "normalized plate",
        extra={
            "plate": plate.plate_barcode,
            "vehicle_median_rlu": round(plate.vehicle_median, 1),
            "kill_median_rlu": round(plate.kill_median, 1),
            "n_vehicle_used": len(vehicle),
            "n_kill_used": len(kill),
            "n_wells_excluded": sum(1 for w in plate.wells if w.is_excluded),
        },
    )
