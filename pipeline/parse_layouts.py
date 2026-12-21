"""Parse plate_layouts.xlsx into a well-by-well map of what each well holds.

The workbook is written for people, not machines, and carries the single most
dangerous trap in the packet: the two layouts run their dilution series in
OPPOSITE directions.

    LAYOUT-A  "Highest concentration in the FIRST column of each block
               (col 3 and col 13), then stepping down."
    LAYOUT-B  "LOWEST concentration in the first column of each block
               (col 2 and col 14); concentration increases left to right."

Assume one direction and every result from the other layout is wrong, with
curves that still look entirely plausible. So direction is read from the sheet
per layout, never assumed, and the pipeline later checks the data agrees.

Each sheet is parsed TWICE and the two readings are cross-checked:

  * the prose TREATMENTS table  -> compound, top/max concentration, dilution
                                   factor, which columns form each block
  * the visual PLATE MAP        -> which compound code sits in which well

The sheet is hand-maintained (its own change log shows edits in place), so the
realistic failure is someone updating one half and not the other. Only a
cross-check catches that.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

import openpyxl

from pipeline import config
from pipeline.paths import PLATE_LAYOUTS

log = logging.getLogger(__name__)

# The workbook uses en-dashes in ranges ('3–12'), not hyphens.
DASHES = "–—-"
ROW_LETTERS = "ABCDEFGHIJKLMNOP"

SECTION_LABELS = {"CONTROLS", "TREATMENTS", "Notes", "PLATE MAP (visual reference)"}


class LayoutParseError(ValueError):
    """The layout workbook does not match the structure we understand."""


@dataclass
class LayoutWell:
    layout_id: str
    well_row: str
    well_col: int
    well_type: str                  # vehicle | positive_control | media_only | treatment
    compound: str | None            # canonical name, None for controls
    concentration_um: float | None  # None for controls and media
    dose_index: int | None          # 0 = lowest dose, for traceability
    block: int | None               # 1 or 2, which replicate block

    @property
    def well(self) -> str:
        return f"{self.well_row}{self.well_col}"


@dataclass
class LayoutRevision:
    """One row of the workbook's 'Change log' sheet."""
    changed_on: date
    who: str
    description: str
    layout_id: str | None           # None when the row names no layout
    revision_number: int | None


@dataclass
class Layout:
    layout_id: str
    direction: str                  # 'descending' | 'ascending'
    revision: str | None            # the sheet's own header text
    wells: dict[tuple[str, int], LayoutWell]
    # Populated from the change log. The workbook holds only the CURRENT
    # state of a layout, so applying it to a plate treated before this date
    # would assign concentrations (or, after rev 2, a drug) that were not
    # actually used.
    effective_from: date | None = None
    revision_number: int | None = None

    def well_at(self, row: str, col: int) -> LayoutWell:
        return self.wells[(row, col)]

    def validate_treatment_date(self, treated_on: date | None) -> str | None:
        """Return a problem description, or None if the layout applies.

        A plate treated before the current revision was dosed under an older
        version of this layout, which the workbook no longer contains.
        """
        if treated_on is None or self.effective_from is None:
            return None
        if treated_on < self.effective_from:
            return (
                f"plate was treated {treated_on} but {self.layout_id} is at "
                f"revision {self.revision_number} effective {self.effective_from}; "
                f"the workbook no longer holds the layout actually used, so its "
                f"compounds and concentrations may be wrong for this plate"
            )
        return None


def _parse_range(text: object) -> list[int]:
    """'3–12' (en-dash) or '3-12' -> [3, 4, ..., 12]. Also '1' -> [1]."""
    raw = str(text).strip()
    parts = [p for p in re.split(f"[{DASHES}]", raw) if p.strip()]
    try:
        numbers = [int(p) for p in parts]
    except ValueError:
        raise LayoutParseError(f"cannot read column range {text!r}") from None
    if len(numbers) == 1:
        return numbers
    if len(numbers) != 2:
        raise LayoutParseError(f"cannot read column range {text!r}")
    return list(range(numbers[0], numbers[1] + 1))


def _parse_dilution(text: object) -> float:
    """'3-fold' -> 3.0, '1:3' -> 3.0, '1:2' -> 2.0.

    Palbociclib uses 1:2 while every other LAYOUT-B compound uses 1:3, so a
    hardcoded ratio would corrupt exactly one compound.
    """
    raw = str(text).strip().lower()
    ratio = re.fullmatch(r"1\s*:\s*(\d+(?:\.\d+)?)", raw)
    if ratio:
        return float(ratio.group(1))
    fold = re.fullmatch(r"(\d+(?:\.\d+)?)\s*-?\s*fold", raw)
    if fold:
        return float(fold.group(1))
    raise LayoutParseError(
        f"cannot read dilution {text!r}; expected '1:N' or 'N-fold'"
    )


def _find_sections(sheet) -> dict[str, int]:
    found = {}
    for row_idx in range(1, sheet.max_row + 1):
        value = sheet.cell(row_idx, 1).value
        if isinstance(value, str) and value.strip() in SECTION_LABELS:
            found[value.strip()] = row_idx
    missing = {"TREATMENTS", "Notes", "PLATE MAP (visual reference)"} - set(found)
    if missing:
        raise LayoutParseError(f"{sheet.title}: missing sections {sorted(missing)}")
    return found


def _read_direction(sheet, sections: dict[str, int]) -> str:
    """Read the dilution direction from the prose notes. Never guessed."""
    start = sections["Notes"] + 1
    stop = sections["PLATE MAP (visual reference)"]
    notes = " ".join(
        str(sheet.cell(r, 1).value)
        for r in range(start, stop)
        if sheet.cell(r, 1).value
    ).lower()
    if "highest concentration in the first" in notes:
        return "descending"
    if "lowest concentration in the first" in notes:
        return "ascending"
    raise LayoutParseError(
        f"{sheet.title}: the notes do not state which end of a block holds the "
        f"highest concentration. Refusing to guess, because guessing wrong "
        f"reverses every dose-response curve on this layout."
    )


def _read_treatments(sheet, sections: dict[str, int]) -> list[dict]:
    """Read the prose TREATMENTS table.

    A compound's name sits in a cell merged across its two plate rows, so the
    plate rows are collected from column A until the next compound appears.
    """
    start = sections["TREATMENTS"] + 2       # skip section label + column headers
    stop = sections["Notes"]
    treatments: list[dict] = []
    for row_idx in range(start, stop):
        plate_row = sheet.cell(row_idx, 1).value
        compound_cell = sheet.cell(row_idx, 2).value
        if compound_cell:
            treatments.append({
                "plate_rows": [str(plate_row).strip()] if plate_row else [],
                "compound_raw": compound_cell,
                "compound": config.canonical_compound(compound_cell),
                "top_conc": sheet.cell(row_idx, 3).value,
                "unit": sheet.cell(row_idx, 4).value,
                "dilution": _parse_dilution(sheet.cell(row_idx, 5).value),
                "blocks": [
                    _parse_range(sheet.cell(row_idx, 6).value),
                    _parse_range(sheet.cell(row_idx, 7).value),
                ],
                "sheet_row": row_idx,
            })
        elif plate_row and treatments:
            treatments[-1]["plate_rows"].append(str(plate_row).strip())

    for entry in treatments:
        entry["top_conc_um"] = config.to_micromolar(entry["top_conc"], entry["unit"])
        if str(entry["compound_raw"]) != entry["compound"]:
            log.info("canonicalized compound", extra={
                "sheet": sheet.title, "raw": str(entry["compound_raw"]),
                "canonical": entry["compound"]})
    return treatments


def _read_plate_map(sheet, sections: dict[str, int]) -> dict[tuple[str, int], str]:
    """Read the visual plate map, independently of the prose table."""
    header_row = sections["PLATE MAP (visual reference)"] + 1
    columns: dict[int, int] = {}
    for col_idx in range(2, sheet.max_column + 1):
        value = sheet.cell(header_row, col_idx).value
        if isinstance(value, int):
            columns[col_idx] = value
    expected = config.load()["reader"]["grid_cols"]
    if len(columns) != expected:
        raise LayoutParseError(
            f"{sheet.title}: plate map header names {len(columns)} columns, "
            f"expected {expected}"
        )

    plate_map: dict[tuple[str, int], str] = {}
    for offset, row_letter in enumerate(ROW_LETTERS):
        sheet_row = header_row + 1 + offset
        label = sheet.cell(sheet_row, 1).value
        if str(label).strip() != row_letter:
            raise LayoutParseError(
                f"{sheet.title}: plate map row {sheet_row} is labelled {label!r}, "
                f"expected {row_letter!r}"
            )
        for col_idx, col_number in columns.items():
            content = sheet.cell(sheet_row, col_idx).value
            if content is None:
                raise LayoutParseError(
                    f"{sheet.title}: plate map cell {row_letter}{col_number} is empty"
                )
            plate_map[(row_letter, col_number)] = str(content).strip()
    return plate_map


def parse_sheet(sheet) -> Layout:
    layout_id = config.canonical_layout(sheet.title)
    sections = _find_sections(sheet)
    direction = _read_direction(sheet, sections)
    treatments = _read_treatments(sheet, sections)
    plate_map = _read_plate_map(sheet, sections)

    revision = sheet.cell(2, 1).value
    log.info("parsed layout sheet", extra={
        "sheet": sheet.title, "layout": layout_id, "direction": direction,
        "treatments": len(treatments), "revision": str(revision)})

    wells: dict[tuple[str, int], LayoutWell] = {}

    # --- controls and media come from the plate map ---
    for (row_letter, col), content in plate_map.items():
        kind = config.well_type(content)
        if kind == "treatment":
            continue
        wells[(row_letter, col)] = LayoutWell(
            layout_id=layout_id, well_row=row_letter, well_col=col,
            well_type=kind, compound=None, concentration_um=None,
            dose_index=None, block=None,
        )

    # --- treatments: concentration from the prose, identity cross-checked ---
    mismatches: list[str] = []
    for entry in treatments:
        n_points = len(entry["blocks"][0])
        for block_number, columns in enumerate(entry["blocks"], start=1):
            if len(columns) != n_points:
                raise LayoutParseError(
                    f"{layout_id} {entry['compound']}: block {block_number} has "
                    f"{len(columns)} columns but block 1 has {n_points}"
                )
            for position, col in enumerate(columns):
                # dose_index 0 = lowest concentration, whichever way the
                # series is written on the plate.
                if direction == "descending":
                    steps_from_top = position
                else:
                    steps_from_top = n_points - 1 - position
                concentration = entry["top_conc_um"] / (entry["dilution"] ** steps_from_top)
                dose_index = n_points - 1 - steps_from_top

                for row_letter in entry["plate_rows"]:
                    mapped = plate_map.get((row_letter, col))
                    if mapped is None:
                        raise LayoutParseError(
                            f"{layout_id}: prose places {entry['compound']} at "
                            f"{row_letter}{col}, which the plate map does not cover"
                        )
                    if config.canonical_compound(mapped) != entry["compound"]:
                        mismatches.append(
                            f"{row_letter}{col}: prose says {entry['compound']}, "
                            f"plate map says {config.canonical_compound(mapped)}"
                        )
                        continue
                    wells[(row_letter, col)] = LayoutWell(
                        layout_id=layout_id, well_row=row_letter, well_col=col,
                        well_type="treatment", compound=entry["compound"],
                        concentration_um=concentration, dose_index=dose_index,
                        block=block_number,
                    )

    if mismatches:
        raise LayoutParseError(
            f"{layout_id}: the prose treatment table and the visual plate map "
            f"disagree about {len(mismatches)} wells. The sheet is "
            f"hand-maintained, so one half was probably edited without the "
            f"other. First few: {mismatches[:5]}"
        )

    expected_wells = (config.load()["reader"]["grid_rows"]
                      * config.load()["reader"]["grid_cols"])
    if len(wells) != expected_wells:
        uncovered = sorted(set(plate_map) - set(wells))
        raise LayoutParseError(
            f"{layout_id}: {len(wells)} wells mapped, expected {expected_wells}. "
            f"Uncovered: {uncovered[:10]}"
        )

    return Layout(layout_id=layout_id, direction=direction,
                  revision=str(revision) if revision else None, wells=wells)


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def parse_change_log(sheet) -> list[LayoutRevision]:
    """Parse the 'Change log' sheet.

    IMPORTANT: the rows are NOT in chronological order in this workbook
    (2026-09-30 is listed after 2026-10-21), so anything that treats the last
    row as the most recent change is wrong. Entries are sorted by date here.
    """
    revisions: list[LayoutRevision] = []
    for row_idx in range(2, sheet.max_row + 1):   # row 1 is the header
        changed_on = _as_date(sheet.cell(row_idx, 1).value)
        who = sheet.cell(row_idx, 2).value
        description = sheet.cell(row_idx, 3).value
        if changed_on is None or not description:
            continue

        text = str(description)
        layout_id, revision_number = None, None
        named = re.search(r"Layout\s+([A-Z])\b", text, flags=re.IGNORECASE)
        if named:
            layout_id = config.canonical_layout(named.group(1))
        numbered = re.search(r"\brev(?:ision)?\s*(\d+)", text, flags=re.IGNORECASE)
        if numbered:
            revision_number = int(numbered.group(1))
        elif layout_id and re.search(r"\bcreated\b", text, flags=re.IGNORECASE):
            revision_number = 1

        revisions.append(LayoutRevision(
            changed_on=changed_on, who=str(who) if who else "",
            description=text, layout_id=layout_id,
            revision_number=revision_number,
        ))

    revisions.sort(key=lambda r: r.changed_on)
    log.info("parsed change log", extra={"entries": len(revisions)})
    return revisions


def _apply_change_log(layouts: dict[str, Layout],
                      revisions: list[LayoutRevision]) -> None:
    """Record each layout's current revision and the date it took effect."""
    for layout_id, layout in layouts.items():
        mine = [r for r in revisions if r.layout_id == layout_id]
        if not mine:
            log.warning("layout has no change-log entry; cannot tell which "
                        "plates it legitimately applies to",
                        extra={"layout": layout_id})
            continue
        latest = max(mine, key=lambda r: r.changed_on)
        layout.effective_from = latest.changed_on
        layout.revision_number = latest.revision_number
        log.info("layout revision", extra={
            "layout": layout_id, "revision": latest.revision_number,
            "effective_from": str(latest.changed_on),
            "change": latest.description})

        # Cross-check the change log against the sheet's own header line
        # (e.g. "Rev 3 · last edited by JK 2026-10-21").
        header = layout.revision or ""
        header_rev = re.search(r"Rev\s*(\d+)", header, flags=re.IGNORECASE)
        if header_rev and latest.revision_number is not None:
            if int(header_rev.group(1)) != latest.revision_number:
                log.warning("layout sheet header disagrees with the change "
                            "log; the workbook is internally inconsistent",
                            extra={"layout": layout_id,
                                   "header_revision": header_rev.group(1),
                                   "change_log_revision": latest.revision_number,
                                   "changed_on": str(latest.changed_on)})


def parse_workbook(path=PLATE_LAYOUTS) -> tuple[dict[str, Layout], list[LayoutRevision]]:
    workbook = openpyxl.load_workbook(path, data_only=True)
    layouts: dict[str, Layout] = {}
    revisions: list[LayoutRevision] = []

    for name in workbook.sheetnames:
        if name.strip().lower() == "change log":
            revisions = parse_change_log(workbook[name])
            continue
        if not name.upper().startswith("LAYOUT"):
            log.info("skipping non-layout sheet", extra={"sheet": name})
            continue
        layout = parse_sheet(workbook[name])
        layouts[layout.layout_id] = layout

    if not layouts:
        raise LayoutParseError(f"{path}: no layout sheets found")

    _apply_change_log(layouts, revisions)
    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "plate_layouts",
        "sheets_in": len(workbook.sheetnames), "layouts_out": len(layouts),
        "layout_ids": sorted(layouts),
        "layout_wells_out": sum(len(l.wells) for l in layouts.values()),
        "change_log_entries": len(revisions)})
    return layouts, revisions
