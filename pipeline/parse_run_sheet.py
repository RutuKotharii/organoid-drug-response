"""Parse run_sheet.csv: one row per plate run, filled in by hand at the bench.

Every field in this file was typed by a person and nearly every row deviates
from the canonical format, so this module does three jobs:

  1. canonicalize barcodes, model IDs and layout IDs
  2. resolve dates, including nine genuinely ambiguous slashed values
  3. validate each model against the registry, and apply an annotated
     correction where one exists (decision D3)

Every change is returned as a Correction so it can be logged and persisted.
Nothing is fixed silently.
"""

from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from pipeline import config, verification
from pipeline.annotations import Annotation, for_plate
from pipeline.paths import RUN_SHEET
from pipeline.records import Correction, Flag

log = logging.getLogger(__name__)


@dataclass
class ParsedDate:
    raw: str
    resolved: date | None
    ambiguous: bool
    basis: str           # how it was resolved


@dataclass
class PlateRun:
    plate_barcode: str
    plate_barcode_raw: str
    model_id: str
    model_id_raw: str
    layout_id: str
    layout_id_raw: str
    seeded: ParsedDate
    treated: ParsedDate
    read: ParsedDate
    operator: str
    comments: str
    status: str                       # 'registered' | 'discarded'
    source_line: int
    flags: list[Flag] = field(default_factory=list)


ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SLASHED = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")


def _resolve_date(raw: str, *, reference: date | None) -> ParsedDate:
    """Resolve one hand-typed date.

    Slashed dates in this file use BOTH conventions: line 3 is month/day while
    lines 4 and 7 are day/month, and every value is a valid date read either
    way. Where a reference date is available (the reader's own machine-written
    timestamp) it decides. Otherwise the value is marked ambiguous rather than
    guessed at.
    """
    raw = (raw or "").strip()
    if not raw:
        return ParsedDate(raw, None, False, "empty")

    if ISO.match(raw):
        return ParsedDate(raw, datetime.strptime(raw, "%Y-%m-%d").date(),
                          False, "ISO format, unambiguous")

    match = SLASHED.match(raw)
    if not match:
        log.warning("unrecognised date format", extra={"raw": raw})
        return ParsedDate(raw, None, True, "unrecognised format")

    first, second, year = int(match.group(1)), int(match.group(2)), int(match.group(3))

    def build(month: int, day: int) -> date | None:
        try:
            return date(year, month, day)
        except ValueError:
            return None

    as_mdy, as_dmy = build(first, second), build(second, first)

    if as_mdy and not as_dmy:
        return ParsedDate(raw, as_mdy, False, "only valid as month/day")
    if as_dmy and not as_mdy:
        return ParsedDate(raw, as_dmy, False, "only valid as day/month")
    if not as_mdy and not as_dmy:
        return ParsedDate(raw, None, True, "not a valid date either way")

    if as_mdy == as_dmy:
        return ParsedDate(raw, as_mdy, False, "both readings agree")

    if reference is not None:
        if as_mdy == reference and as_dmy != reference:
            return ParsedDate(raw, as_mdy, False,
                              f"matches instrument timestamp {reference} as month/day")
        if as_dmy == reference and as_mdy != reference:
            return ParsedDate(raw, as_dmy, False,
                              f"matches instrument timestamp {reference} as day/month")

    return ParsedDate(raw, None, True,
                      f"ambiguous: could be {as_mdy} or {as_dmy}")


def parse(path=RUN_SHEET,
          *,
          known_models: set[str],
          annotations: list[Annotation],
          read_dates: dict[str, date] | None = None,
          plates_with_reads: set[str] | None = None,
          ) -> tuple[list[PlateRun], list[Correction]]:
    """Parse the run sheet.

    `read_dates` maps canonical plate barcode -> the date the instrument
    recorded for that plate. It is what disambiguates the slashed dates.
    """
    read_dates = read_dates or {}
    plates_with_reads = plates_with_reads or set()
    runs: list[PlateRun] = []
    corrections: list[Correction] = []

    rows_in = 0
    with open(path, newline="", encoding="utf-8") as handle:
        for lineno, row in enumerate(csv.DictReader(handle), start=2):
            rows_in += 1
            raw_barcode = row["Plate Barcode"]
            barcode = config.canonical_plate(raw_barcode)
            if barcode != raw_barcode:
                corrections.append(Correction(
                    "plate_run", barcode, "plate_barcode", raw_barcode, barcode,
                    "barcode did not match the canonical MC384-NNNNN format",
                    "canonicalize_plate_barcode", f"{path.name}:{lineno}",
                ))

            raw_layout = row["Layout"]
            layout_id = config.canonical_layout(raw_layout)
            if layout_id != raw_layout:
                corrections.append(Correction(
                    "plate_run", barcode, "layout_id", raw_layout, layout_id,
                    "layout did not match the canonical LAYOUT-X format",
                    "canonicalize_layout_id", f"{path.name}:{lineno}",
                ))

            # --- model: canonicalize, then validate against the registry ---
            raw_model = row["Model"]
            model_id = config.canonical_model(raw_model)
            if model_id != raw_model:
                corrections.append(Correction(
                    "plate_run", barcode, "model_id", raw_model, model_id,
                    "model ID did not match the canonical ORG-XX-NNN format",
                    "canonicalize_model_id", f"{path.name}:{lineno}",
                ))

            flags: list[Flag] = []
            if model_id not in known_models:
                fixes = for_plate(annotations, barcode, "correct_model")
                applicable = [
                    f for f in fixes
                    if config.canonical_model(f.payload["from"]) == model_id
                ]
                if not applicable:
                    raise ValueError(
                        f"{path.name}:{lineno}: model {model_id} is not in "
                        f"model_registry.csv and no annotation corrects it. "
                        f"Refusing to guess which model was plated. Add an "
                        f"entry to config/annotations.yaml if the bench notes "
                        f"resolve it."
                    )
                fix = applicable[0]
                corrected = config.canonical_model(fix.payload["to"])

                # The note is a CLAIM. Verify it against the registry before
                # acting on it: a change is applied only if the data agrees.
                check_name = fix.payload.get("verified_by")
                if not check_name:
                    raise ValueError(
                        f"{path.name}:{lineno}: the annotation correcting "
                        f"{model_id} names no verified_by check. A model ID is "
                        f"never changed on the strength of prose alone."
                    )
                result = verification.run_check(
                    check_name,
                    verification.VerificationContext(
                        plate_barcode=barcode,
                        known_models=known_models,
                        model_id=model_id,
                        payload=fix.payload,
                    ),
                )
                if not result.passed:
                    raise ValueError(
                        f"{path.name}:{lineno}: annotation claims {model_id} "
                        f"should be {corrected}, but the check "
                        f"{check_name!r} does not confirm it: {result.evidence}"
                    )

                corrections.append(Correction(
                    entity="plate_run", entity_key=barcode, field="model_id",
                    old_value=model_id, new_value=corrected,
                    reason=fix.reason, rule="annotated_model_correction",
                    citation=f"{fix.source} — “{fix.quote}”",
                    verification=result.evidence, verified=True,
                ))
                log.warning(
                    "corrected model id",
                    extra={
                        "plate": barcode,
                        "field": "model_id",
                        "from": model_id,
                        "to": corrected,
                        "rule": "annotated_model_correction",
                        "citation": f"{fix.source} — “{fix.quote}”",
                        "verification": result.evidence,
                        "verified": True,
                    },
                )
                model_id = corrected

            # --- dates ---
            reference = read_dates.get(barcode)
            read = _resolve_date(row["Read"], reference=reference)
            # Seeded and treated have no instrument reference of their own, so
            # they inherit the convention the read date proved for this row.
            inherited = None
            if "day/month" in read.basis:
                inherited = "dmy"
            elif "month/day" in read.basis:
                inherited = "mdy"

            def resolve_other(raw: str) -> ParsedDate:
                parsed = _resolve_date(raw, reference=None)
                if not parsed.ambiguous or inherited is None:
                    return parsed
                match = SLASHED.match(parsed.raw)
                first, second, year = (int(match.group(1)), int(match.group(2)),
                                       int(match.group(3)))
                month, day = (first, second) if inherited == "mdy" else (second, first)
                try:
                    return ParsedDate(
                        parsed.raw, date(year, month, day), False,
                        f"inherited {inherited} convention proven by this row's read date",
                    )
                except ValueError:
                    return parsed

            seeded = resolve_other(row["Seeded"])
            treated = resolve_other(row["Treated"])

            for label, parsed in (("seeded", seeded), ("treated", treated), ("read", read)):
                if parsed.resolved and parsed.raw and not ISO.match(parsed.raw):
                    corrections.append(Correction(
                        "plate_run", barcode, f"{label}_date",
                        parsed.raw, parsed.resolved.isoformat(),
                        f"hand-typed date resolved: {parsed.basis}",
                        "resolve_ambiguous_date", f"{path.name}:{lineno}",
                    ))
                elif parsed.ambiguous:
                    flags.append(Flag(
                        plate_barcode=barcode,
                        code=f"{label}_date_ambiguous",
                        severity="warning",
                        message=(f"the {label} date {parsed.raw!r} could not be "
                                 f"resolved: {parsed.basis}"),
                        citation=f"{path.name}:{lineno}",
                        requires_confirmation=True,
                    ))
                    log.warning("ambiguous date", extra={
                        "file": path.name, "line": lineno, "plate": barcode,
                        "field": label, "raw": parsed.raw,
                        "basis": parsed.basis})

            # --- status: a discarded run must really have no data ---
            status = "registered"
            for annotation in for_plate(annotations, barcode, "discard_run"):
                result = verification.run_check(
                    annotation.payload["verified_by"],
                    verification.VerificationContext(
                        plate_barcode=barcode,
                        reads_for_plate=[
                            b for b in plates_with_reads if b == barcode
                        ],
                        payload=annotation.payload,
                    ),
                )
                if result.passed:
                    status = "discarded"
                    corrections.append(Correction(
                        entity="plate_run", entity_key=barcode, field="status",
                        old_value="registered", new_value="discarded",
                        reason=annotation.reason, rule="annotated_discard_run",
                        citation=f"{annotation.source} — “{annotation.quote}”",
                        verification=result.evidence, verified=True,
                    ))
                else:
                    flags.append(Flag(
                        plate_barcode=barcode, code="discard_claim_unverified",
                        severity="blocker",
                        message=("the notes say this run was discarded, but "
                                 "reader data exists for it"),
                        citation=f"{annotation.source} — “{annotation.quote}”",
                        verification=result.evidence,
                        requires_confirmation=True,
                    ))
                    log.error(
                        "discard claim contradicted by the data",
                        extra={"plate": barcode, "evidence": result.evidence},
                    )

            # --- flags: caveats that change no data ---
            for annotation in for_plate(annotations, barcode, "flag"):
                flags.append(Flag(
                    plate_barcode=barcode,
                    code=annotation.payload.get("code", "unspecified"),
                    severity=annotation.payload.get("severity", "warning"),
                    message=annotation.reason,
                    citation=f"{annotation.source} — “{annotation.quote}”",
                    requires_confirmation=bool(
                        annotation.payload.get("requires_confirmation", False)
                    ),
                ))
                log.warning(
                    "plate flagged",
                    extra={
                        "plate": barcode,
                        "code": annotation.payload.get("code", "unspecified"),
                        "severity": annotation.payload.get("severity", "warning"),
                        "requires_confirmation": bool(
                            annotation.payload.get("requires_confirmation", False)
                        ),
                        "citation": f"{annotation.source} — “{annotation.quote}”",
                    },
                )

            runs.append(PlateRun(
                plate_barcode=barcode, plate_barcode_raw=raw_barcode,
                model_id=model_id, model_id_raw=raw_model,
                layout_id=layout_id, layout_id_raw=raw_layout,
                seeded=seeded, treated=treated, read=read,
                operator=(row.get("Operator") or "").strip(),
                comments=(row.get("Comments") or "").strip(),
                status=status, source_line=lineno, flags=flags,
            ))

    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "run_sheet",
        "rows_in": rows_in, "runs_out": len(runs),
        "corrections_out": len(corrections),
        "discarded": sum(1 for r in runs if r.status == "discarded")})
    return runs, corrections
