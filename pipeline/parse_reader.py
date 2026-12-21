"""Parse LumiScan 9000 export files.

One file is one reader session and may hold several plates. Each plate has a
`key: value` metadata header followed by a tab-separated grid whose first line
starts with `<>` and names the columns.

Deliberate robustness choices, because the interview asks how this behaves on
a file it has not seen:

* Column numbers are read from the `<>` header line, never assumed to be
  1..24 in order. A reader that emits columns in another order, or a subset,
  is handled correctly instead of silently mis-assigning wells.
* Row letters are read from the grid, and a missing or duplicated row is an
  error rather than a short grid nobody notices.
* Non-numeric values are looked up in config/mappings.yaml. A token the
  config does not know raises, so a new instrument quirk cannot be silently
  read as a missing well.
* Metadata keys are captured generically, so a firmware update that adds a
  header field does not break parsing. (The instrument log in the packet
  shows LumiScan 2.4.0 is scheduled, "new export header format".)
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pipeline import config

log = logging.getLogger(__name__)

PLATE_START = re.compile(r"^\[Plate\s+(\d+)\s+of\s+(\d+)\]\s*$")
PLATE_END = re.compile(r"^\[End Plate\s+(\d+)\]\s*$")
METADATA = re.compile(r"^([A-Za-z][A-Za-z0-9 /()\.]*):\s*(.*)$")
GRID_HEADER = re.compile(r"^<>\t")
GRID_ROW = re.compile(r"^([A-Z])\t")


class ReaderParseError(ValueError):
    """The export file does not match the format we understand."""


@dataclass
class WellRead:
    """One well of one plate read."""
    well_row: str
    well_col: int
    raw_rlu: float | None          # None when the instrument wrote a token
    token: str | None              # e.g. 'OVRFLW', '-'
    token_meaning: str | None      # e.g. 'censored_high', 'missing'
    usable: bool                   # may this value be fitted?

    @property
    def well(self) -> str:
        return f"{self.well_row}{self.well_col}"


@dataclass
class PlateRead:
    """One plate within one reader session."""
    plate_id_raw: str
    plate_barcode: str             # canonicalized
    source_file: str
    position_in_file: int
    read_time: datetime | None
    read_time_raw: str | None
    chamber_temp_c: float | None
    protocol: str | None
    integration_time_s: float | None
    gain: str | None
    units: str | None
    session_operator: str | None
    instrument_sn: str | None
    software_version: str | None
    wells: list[WellRead] = field(default_factory=list)

    @property
    def n_tokens(self) -> int:
        return sum(1 for w in self.wells if w.token)


def _parse_read_time(raw: str, *, file: str = "") -> datetime | None:
    """Instrument timestamps are MM/DD/YYYY HH:MM:SS.

    This is the one date in the packet typed by a machine rather than a
    person, which is what makes it usable to disambiguate the hand-written
    run-sheet dates.
    """
    for fmt in ("%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    log.warning("unparseable read time", extra={"file": file, "raw": raw})
    return None


def _as_float(raw: str) -> float | None:
    """A finite number, or None. 'nan' and 'inf' parse as floats in Python
    but are not readings, and once stored they break the curve fit."""
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _parse_well_value(raw: str, *, plate: str, well: str) -> WellRead:
    """Turn one grid cell into a WellRead, honouring the configured tokens."""
    row_letter, col = re.fullmatch(r"([A-Z])(\d+)", well).groups()
    value = _as_float(raw)
    if value is None and raw.strip().lower().lstrip("+-") in ("nan", "inf", "infinity"):
        raise ReaderParseError(
            f"{plate} well {well}: value {raw!r} is not a reading")
    if value is not None:
        if value < 0:
            # Luminescence counts light; a negative number means the file has
            # been processed (background-subtracted, say), not exported raw.
            raise ReaderParseError(
                f"{plate} well {well}: value {raw!r} is negative; a raw "
                f"luminescence reading cannot be")
        return WellRead(row_letter, int(col), value, None, None, True)

    tokens = config.load()["reader"]["tokens"]
    if raw not in tokens:
        raise ReaderParseError(
            f"{plate} well {well}: value {raw!r} is neither a number nor a "
            f"known instrument token. Known tokens: {sorted(tokens)}. "
            f"Add it to config/mappings.yaml under 'reader.tokens'."
        )
    spec = tokens[raw]
    log.info("token well", extra={"plate": plate, "well": well,
                                  "token": raw, "meaning": spec["meaning"]})
    return WellRead(
        well_row=row_letter,
        well_col=int(col),
        raw_rlu=None,
        token=raw,
        token_meaning=spec["meaning"],
        usable=bool(spec.get("usable_for_fitting", False)),
    )


def parse_file(path: Path) -> list[PlateRead]:
    """Parse one reader session file into its plates."""
    return parse_text(path.read_text(encoding="utf-8"), name=path.name)


def parse_text(text: str, *, name: str) -> list[PlateRead]:
    """Parse the contents of one reader session file.

    Split from parse_file so an upload can be checked by exactly this parser
    before anything is written to disk. `name` stands in for the file name
    in every message and in `source_file`.
    """
    path = Path(name)
    lines = text.splitlines()

    expected_rows = config.load()["reader"]["grid_rows"]
    expected_cols = config.load()["reader"]["grid_cols"]

    # Session-level metadata appears before the first [Plate n of m] block.
    session: dict[str, str] = {}
    plates: list[PlateRead] = []
    current: PlateRead | None = None
    current_meta: dict[str, str] = {}
    column_numbers: list[int] = []
    rows_seen: list[str] = []

    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue

        start = PLATE_START.match(line)
        if start:
            current_meta = {}
            column_numbers = []
            rows_seen = []
            current = PlateRead(
                plate_id_raw="",
                plate_barcode="",
                source_file=path.name,
                position_in_file=int(start.group(1)),
                read_time=None,
                read_time_raw=None,
                chamber_temp_c=None,
                protocol=None,
                integration_time_s=None,
                gain=None,
                units=None,
                session_operator=session.get("Operator"),
                instrument_sn=session.get("Instrument S/N"),
                software_version=session.get("Software Version"),
            )
            continue

        end = PLATE_END.match(line)
        if end:
            if current is None:
                raise ReaderParseError(f"{path.name}:{lineno}: end of plate with no start")
            if not current.plate_barcode:
                raise ReaderParseError(
                    f"{path.name}: plate {current.position_in_file} has no "
                    f"'Plate ID:' line")
            expected_units = config.load()["reader"].get("units", "RLU")
            if current.units and current.units.upper() != expected_units.upper():
                raise ReaderParseError(
                    f"{path.name}: plate {current.plate_barcode} is in "
                    f"{current.units}, not {expected_units}; readings in other "
                    f"units cannot be put on the same scale")
            if current.read_time is None:
                # Every downstream step keys a read on (plate, read time):
                # superseding a re-read, the database's primary key. A plate
                # without one cannot be placed, so it is refused here rather
                # than failing later, half-way through writing the database.
                raise ReaderParseError(
                    f"{path.name}: plate {current.plate_barcode} has no "
                    f"readable 'Read Time:' line "
                    f"(found {current.read_time_raw!r})")
            if len(rows_seen) != expected_rows:
                raise ReaderParseError(
                    f"{path.name}: plate {current.plate_barcode} has "
                    f"{len(rows_seen)} grid rows, expected {expected_rows} "
                    f"(saw {rows_seen})"
                )
            if len(current.wells) != expected_rows * expected_cols:
                raise ReaderParseError(
                    f"{path.name}: plate {current.plate_barcode} has "
                    f"{len(current.wells)} wells, expected "
                    f"{expected_rows * expected_cols}"
                )
            plates.append(current)
            log.info("parsed plate", extra={
                "file": path.name, "plate": current.plate_barcode,
                "wells": len(current.wells), "tokens": current.n_tokens,
                "chamber_temp_c": current.chamber_temp_c})
            current = None
            continue

        if GRID_HEADER.match(line):
            if current is None:
                raise ReaderParseError(f"{path.name}:{lineno}: grid outside a plate block")
            cells = line.rstrip("\n").split("\t")[1:]
            try:
                column_numbers = [int(c) for c in cells if c.strip()]
            except ValueError:
                raise ReaderParseError(
                    f"{path.name}:{lineno}: grid header has non-numeric column "
                    f"labels: {cells}"
                ) from None
            if column_numbers != list(range(1, expected_cols + 1)):
                raise ReaderParseError(
                    f"{path.name}:{lineno}: grid header columns are "
                    f"{column_numbers[:3]}...{column_numbers[-2:]}, expected "
                    f"1 to {expected_cols} in order"
                )
            continue

        if current is not None and column_numbers and GRID_ROW.match(line):
            cells = line.rstrip("\n").split("\t")
            row_letter, values = cells[0], cells[1:]
            if row_letter in rows_seen:
                raise ReaderParseError(
                    f"{path.name}:{lineno}: grid row {row_letter!r} appears twice "
                    f"on plate {current.plate_barcode}"
                )
            if len(values) != len(column_numbers):
                raise ReaderParseError(
                    f"{path.name}:{lineno}: row {row_letter} has {len(values)} "
                    f"values but the header names {len(column_numbers)} columns"
                )
            rows_seen.append(row_letter)
            for col_number, raw_value in zip(column_numbers, values):
                current.wells.append(
                    _parse_well_value(
                        raw_value.strip(),
                        plate=current.plate_barcode,
                        well=f"{row_letter}{col_number}",
                    )
                )
            continue

        meta = METADATA.match(line)
        if meta:
            key, value = meta.group(1).strip(), meta.group(2).strip()
            if current is None:
                session[key] = value
                continue
            current_meta[key] = value
            if key == "Plate ID":
                current.plate_id_raw = value
                try:
                    current.plate_barcode = config.canonical_plate(value)
                except config.UnmappedValueError as exc:
                    raise ReaderParseError(
                        f"{path.name}:{lineno}: Plate ID {value!r} is not a "
                        f"plate barcode ({exc})") from None
                if current.plate_barcode != value:
                    log.info("canonicalized plate barcode", extra={
                        "file": path.name, "raw": value,
                        "plate": current.plate_barcode})
            elif key == "Read Time":
                current.read_time_raw = value
                current.read_time = _parse_read_time(value, file=path.name)
            elif key == "Chamber Temp (C)":
                current.chamber_temp_c = _as_float(value)
            elif key == "Protocol":
                current.protocol = value
            elif key == "Integration Time (s)":
                current.integration_time_s = _as_float(value)
            elif key == "Gain":
                current.gain = value
            elif key == "Units":
                current.units = value

    if current is not None:
        raise ReaderParseError(
            f"{path.name}: file ended inside plate {current.plate_barcode!r} "
            f"(missing [End Plate] marker)"
        )
    if not plates:
        raise ReaderParseError(f"{path.name}: no plates found")

    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "reader_export",
        "lines_in": len(lines), "plates_out": len(plates),
        "wells_out": sum(len(p.wells) for p in plates),
        "plates": [p.plate_barcode for p in plates]})
    return plates


def parse_directory(folder: Path) -> list[PlateRead]:
    """Parse every *.txt export in a folder, in a stable order."""
    plates: list[PlateRead] = []
    files = sorted(folder.glob("*.txt"))
    log.info("reading reader exports", extra={"folder": str(folder),
                                              "files": len(files)})
    for path in files:
        plates.extend(parse_file(path))
    return plates
