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

from pipeline import config
from pipeline.annotations import Annotation, for_plate
from pipeline.paths import RUN_SHEET

log = logging.getLogger(__name__)


@dataclass
class Correction:
    """A change the pipeline made to incoming data, with its justification."""
    entity: str          # e.g. 'plate_run'
    entity_key: str      # e.g. 'MC384-10238'
    field: str           # e.g. 'model_id'
    old_value: str
    new_value: str
    reason: str
    rule: str            # which rule fired
    source: str          # evidence used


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
    flags: list[str] = field(default_factory=list)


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
        log.warning("unrecognised date format raw=%r", raw)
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
          ) -> tuple[list[PlateRun], list[Correction]]:
    """Parse the run sheet.

    `read_dates` maps canonical plate barcode -> the date the instrument
    recorded for that plate. It is what disambiguates the slashed dates.
    """
    read_dates = read_dates or {}
    runs: list[PlateRun] = []
    corrections: list[Correction] = []

    with open(path, newline="", encoding="utf-8") as handle:
        for lineno, row in enumerate(csv.DictReader(handle), start=2):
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

            flags: list[str] = []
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
                if corrected not in known_models:
                    raise ValueError(
                        f"{path.name}:{lineno}: annotation corrects {model_id} "
                        f"to {corrected}, which is also not in the registry"
                    )
                corrections.append(Correction(
                    "plate_run", barcode, "model_id", model_id, corrected,
                    fix.reason, "annotated_model_correction",
                    f"{fix.source}; quote: {fix.quote}",
                ))
                log.warning(
                    "corrected model plate=%s from=%s to=%s source=%r",
                    barcode, model_id, corrected, fix.source,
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
                    flags.append(f"{label}_date_ambiguous")
                    log.warning(
                        "ambiguous date plate=%s field=%s raw=%r basis=%s",
                        barcode, label, parsed.raw, parsed.basis,
                    )

            # --- status ---
            status = "registered"
            if for_plate(annotations, barcode, "discard_run"):
                status = "discarded"
            for annotation in for_plate(annotations, barcode, "flag"):
                flags.append(annotation.reason.split(".")[0])

            runs.append(PlateRun(
                plate_barcode=barcode, plate_barcode_raw=raw_barcode,
                model_id=model_id, model_id_raw=raw_model,
                layout_id=layout_id, layout_id_raw=raw_layout,
                seeded=seeded, treated=treated, read=read,
                operator=(row.get("Operator") or "").strip(),
                comments=(row.get("Comments") or "").strip(),
                status=status, source_line=lineno, flags=flags,
            ))

    log.info(
        "parsed run sheet runs=%d corrections=%d discarded=%d",
        len(runs), len(corrections),
        sum(1 for r in runs if r.status == "discarded"),
    )
    return runs, corrections
