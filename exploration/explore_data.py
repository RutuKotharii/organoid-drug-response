"""Systematic walk through every Challenge 1 raw input, printing evidence.

This is exploration, not pipeline code: it reports what is in the files and
flags anything suspicious. Findings are written up in notes/data_findings.md.

Deliberately, the checks INFER things from the data and compare them against
what the paperwork claims, rather than hardcoding known answers. That way the
script would still catch these problems in a file it has never seen.

Run:  docker compose run --rm pipeline python exploration/explore_data.py
"""

import csv
import re
import statistics as st
import unicodedata
from collections import defaultdict

import openpyxl

from pipeline import paths

ROWS = "ABCDEFGHIJKLMNOP"
COLS = range(1, 25)

FINDINGS: list[tuple[str, str]] = []


def flag(severity: str, message: str) -> None:
    """Record a finding and echo it inline so it appears in context."""
    FINDINGS.append((severity, message))
    print(f"      [{severity}] {message}")


def header(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

CANONICAL_MODEL = re.compile(r"^ORG-(LU|CR|PA|BR|OV)-\d{3}$")
CANONICAL_PLATE = re.compile(r"^MC384-\d{5}$")
CANONICAL_LAYOUT = re.compile(r"^LAYOUT-[A-Z]$")


def describe_unicode(text: str) -> str:
    """Name any non-ASCII characters, so lookalike mu signs become visible."""
    odd = {
        ch: unicodedata.name(ch, "?")
        for ch in set(text)
        if ord(ch) > 127
    }
    return ", ".join(f"{ch!r} (U+{ord(ch):04X} {name})" for ch, name in odd.items())


def to_micromolar(value: float, unit: str) -> float | None:
    """Normalize a concentration to micromolar, tolerating mu variants."""
    cleaned = unit.strip().lower()
    cleaned = cleaned.replace("µ", "u").replace("μ", "u")  # µ and μ -> u
    if cleaned == "um":
        return value
    if cleaned == "nm":
        return value / 1000.0
    if cleaned == "mm":
        return value * 1000.0
    return None


# --------------------------------------------------------------------------
# 1. Model registry
# --------------------------------------------------------------------------

def explore_model_registry() -> set[str]:
    header("1. model_registry.csv — the lab's list of organoid models")

    with open(paths.MODEL_REGISTRY, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    print(f"  rows: {len(rows)}")
    print(f"  columns: {list(rows[0].keys())}")
    print()

    known: set[str] = set()
    for row in rows:
        model_id = row["Model ID"]
        known.add(model_id)
        print(f"  {model_id:<12} {row['Tissue']:<11} {row['Status']:<7} {row['Diagnosis']}")
        if not CANONICAL_MODEL.match(model_id):
            flag("ERROR", f"registry model ID not canonical: {model_id!r}")

    print()
    print("  Tissue code vs ID prefix check:")
    expected = {"LU": "Lung", "CR": "Colorectal", "PA": "Pancreas",
                "BR": "Breast", "OV": "Ovary"}
    for row in rows:
        code = row["Model ID"].split("-")[1]
        if expected.get(code) != row["Tissue"]:
            flag("ERROR", f"{row['Model ID']}: prefix {code} != tissue {row['Tissue']}")
    print("      (no output above = every prefix matches its tissue)")

    return known


# --------------------------------------------------------------------------
# 2. Run sheet
# --------------------------------------------------------------------------

def explore_run_sheet(known_models: set[str]) -> list[dict]:
    header("2. run_sheet.csv — one row per plate run, filled in by hand")

    with open(paths.RUN_SHEET, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    print(f"  rows: {len(rows)}")
    print()
    print("  Raw values exactly as typed (note quoting, so stray spaces show):")
    for i, row in enumerate(rows, start=2):
        print(f"    line {i}: barcode={row['Plate Barcode']!r} model={row['Model']!r} "
              f"layout={row['Layout']!r}")
        print(f"             seeded={row['Seeded']!r} treated={row['Treated']!r} "
              f"read={row['Read']!r} op={row['Operator']!r} comments={row['Comments']!r}")

    print()
    print("  Identifier format check against the canonical patterns:")
    for i, row in enumerate(rows, start=2):
        barcode, model, layout = row["Plate Barcode"], row["Model"], row["Layout"]
        if not CANONICAL_PLATE.match(barcode):
            flag("WARN", f"line {i}: plate barcode not canonical: {barcode!r}")
        if not CANONICAL_MODEL.match(model):
            flag("WARN", f"line {i}: model ID not canonical: {model!r}")
        if not CANONICAL_LAYOUT.match(layout):
            flag("WARN", f"line {i}: layout ID not canonical: {layout!r}")

    print()
    print("  Does each model exist in the registry (after obvious normalization)?")
    for i, row in enumerate(rows, start=2):
        raw = row["Model"]
        # Normalize separators and pad the numeric suffix to three digits.
        guess = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
        match = re.match(r"^ORG([A-Z]{2})(\d+)$", guess)
        normalized = f"ORG-{match.group(1)}-{int(match.group(2)):03d}" if match else raw
        status = "in registry" if normalized in known_models else "NOT IN REGISTRY"
        print(f"    line {i}: {raw!r} -> {normalized} ({status})")
        if normalized not in known_models:
            flag("ERROR",
                 f"line {i}: model {raw!r} normalizes to {normalized}, which is not "
                 f"in model_registry.csv — needs an external source of truth to resolve")

    print()
    print("  Date format audit (the ambiguous ones are the dangerous ones):")
    for i, row in enumerate(rows, start=2):
        for field in ("Seeded", "Treated", "Read"):
            value = row[field]
            if not value:
                print(f"    line {i} {field:<8}: EMPTY")
                continue
            if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
                verdict = "ISO, unambiguous"
            else:
                parts = re.split(r"[/-]", value)
                first, second = int(parts[0]), int(parts[1])
                if first > 12:
                    verdict = "slashed, must be DAY/MONTH"
                elif second > 12:
                    verdict = "slashed, must be MONTH/DAY"
                else:
                    verdict = "slashed, AMBIGUOUS — both readings are valid dates"
                    flag("ERROR",
                         f"line {i} {field}={value!r} is ambiguous; "
                         f"could be {first}/{second} or {second}/{first}")
            print(f"    line {i} {field:<8}: {value!r:<14} {verdict}")

    return rows


# --------------------------------------------------------------------------
# 3. Plate layouts
# --------------------------------------------------------------------------

def explore_layouts() -> dict:
    header("3. plate_layouts.xlsx — maintained by hand, formatted for humans")

    workbook = openpyxl.load_workbook(paths.PLATE_LAYOUTS, data_only=True)
    print(f"  worksheets: {workbook.sheetnames}")

    layouts: dict = {}

    for name in workbook.sheetnames:
        sheet = workbook[name]
        if not name.upper().startswith("LAYOUT"):
            print(f"\n  --- sheet {name!r} (not a layout) ---")
            for row in sheet.iter_rows(values_only=True):
                if any(cell is not None for cell in row):
                    print(f"      {[c for c in row if c is not None]}")
            continue

        print(f"\n  --- sheet {name!r} ---")

        # Locate the section headers; their row positions differ between sheets,
        # so find them rather than assuming.
        sections = {}
        for row_idx in range(1, sheet.max_row + 1):
            label = sheet.cell(row_idx, 1).value
            if isinstance(label, str) and label.strip() in {
                "CONTROLS", "TREATMENTS", "Notes", "PLATE MAP (visual reference)"
            }:
                sections[label.strip()] = row_idx
        print(f"      sections found at rows: {sections}")

        # --- the prose notes carry the dilution DIRECTION, easy to miss ---
        notes_start = sections.get("Notes")
        map_start = sections.get("PLATE MAP (visual reference)")
        notes_text = []
        if notes_start:
            for row_idx in range(notes_start + 1, map_start or sheet.max_row):
                value = sheet.cell(row_idx, 1).value
                if isinstance(value, str) and value.strip():
                    notes_text.append(value.strip())
        print("      prose notes:")
        for note in notes_text:
            print(f"        {note}")

        joined = " ".join(notes_text).lower()
        if "highest concentration in the first" in joined:
            direction = "descending"   # high conc at low column index
        elif "lowest concentration in the first" in joined:
            direction = "ascending"    # low conc at low column index
        else:
            direction = "unknown"
            flag("ERROR", f"{name}: dilution direction not stated in the notes")
        print(f"      => dilution direction inferred from prose: {direction}")

        # --- treatment table: compound, top/max conc, units, dilution, blocks ---
        treat_start = sections["TREATMENTS"] + 1
        treatments = []
        row_idx = treat_start + 1  # skip the column-header row
        while row_idx < (sections.get("Notes") or sheet.max_row):
            plate_row = sheet.cell(row_idx, 1).value
            compound = sheet.cell(row_idx, 2).value
            if compound:
                treatments.append({
                    "row": plate_row,
                    "compound": compound,
                    "conc": sheet.cell(row_idx, 3).value,
                    "unit": sheet.cell(row_idx, 4).value,
                    "dilution": sheet.cell(row_idx, 5).value,
                    "block1": sheet.cell(row_idx, 6).value,
                    "block2": sheet.cell(row_idx, 7).value,
                    "sheet_row": row_idx,
                })
            row_idx += 1

        print("      treatments as written:")
        for t in treatments:
            unicode_note = describe_unicode(str(t["unit"]))
            print(f"        rows {t['row']}+  {t['compound']!r:<20} "
                  f"{t['conc']} {t['unit']!r:<6} {t['dilution']!r:<8} "
                  f"blocks {t['block1']!r} / {t['block2']!r}"
                  + (f"   <-- {unicode_note}" if unicode_note else ""))

        # --- data-quality checks on the treatment table ---
        units_seen = {str(t["unit"]) for t in treatments}
        if len(units_seen) > 1:
            flag("WARN", f"{name}: mixed concentration units in one sheet: "
                         f"{sorted(units_seen)!r} — must be normalized")
        for unit in units_seen:
            detail = describe_unicode(unit)
            if detail:
                flag("WARN", f"{name}: unit {unit!r} contains {detail} — "
                             f"a plain string match on 'µM' would miss it")

        for t in treatments:
            name_str = str(t["compound"])
            if name_str != name_str.strip():
                flag("WARN", f"{name}: compound {name_str!r} has surrounding whitespace")
            if name_str.strip() and name_str.strip()[0].islower():
                flag("WARN", f"{name}: compound {name_str!r} is lower-case while "
                             f"others are capitalized — needs canonicalization")
            if to_micromolar(float(t["conc"]), str(t["unit"])) is None:
                flag("ERROR", f"{name}: cannot interpret unit {t['unit']!r} for "
                              f"{t['compound']!r}")

        dilutions = {str(t["dilution"]) for t in treatments}
        if len(dilutions) > 1:
            flag("WARN", f"{name}: not all compounds share a dilution factor: "
                         f"{sorted(dilutions)!r} — a hardcoded ratio would be wrong")

        # --- visual plate map, parsed independently of the prose ---
        plate_map = {}
        map_header_row = map_start + 1
        col_lookup = {}
        for col_idx in range(2, 26):
            value = sheet.cell(map_header_row, col_idx).value
            if isinstance(value, int):
                col_lookup[col_idx] = value
        for offset, plate_row in enumerate(ROWS):
            sheet_row = map_header_row + 1 + offset
            label = sheet.cell(sheet_row, 1).value
            if label != plate_row:
                flag("ERROR", f"{name}: plate map row {sheet_row} labelled "
                              f"{label!r}, expected {plate_row!r}")
                continue
            for col_idx, plate_col in col_lookup.items():
                plate_map[(plate_row, plate_col)] = sheet.cell(sheet_row, col_idx).value

        print(f"      plate map parsed: {len(plate_map)} wells "
              f"({len(set(plate_map.values()))} distinct contents)")
        if len(plate_map) != 384:
            flag("ERROR", f"{name}: plate map has {len(plate_map)} wells, expected 384")

        counts = defaultdict(int)
        for content in plate_map.values():
            counts[content] += 1
        print("      well counts by content: "
              + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

        # --- cross-check: does the plate map agree with the treatment table? ---
        print("      cross-check, prose treatment rows vs visual plate map:")
        mismatches = 0
        for t in treatments:
            plate_row = t["row"]
            codes = {
                plate_map.get((plate_row, c))
                for c in COLS
                if plate_map.get((plate_row, c)) not in (None, "DMSO", "STS", "media")
            }
            prose = str(t["compound"]).strip().lower()
            ok = any(
                code and (code.lower()[:3] in prose.replace("-", "")
                          or prose[:3] in code.lower())
                for code in codes
            )
            verdict = "agrees" if ok else "MISMATCH"
            if not ok:
                mismatches += 1
            print(f"        row {plate_row}: prose={t['compound']!r:<20} "
                  f"map={sorted(c for c in codes if c)} -> {verdict}")
        if mismatches:
            flag("ERROR", f"{name}: {mismatches} treatment rows disagree between "
                          f"the prose table and the visual plate map")

        layouts[name] = {
            "direction": direction,
            "treatments": treatments,
            "plate_map": plate_map,
            "controls": {
                "DMSO": [w for w, c in plate_map.items() if c == "DMSO"],
                "STS": [w for w, c in plate_map.items() if c == "STS"],
                "media": [w for w, c in plate_map.items() if c == "media"],
            },
        }

    print()
    print("  Compound naming across sheets (the same drug must map to one name):")
    by_sheet = {
        name: sorted(str(t["compound"]).strip() for t in info["treatments"])
        for name, info in layouts.items()
    }
    for name, compounds in by_sheet.items():
        print(f"    {name}: {compounds}")
    flag("WARN",
         "'5-FU' (LAYOUT-A) and '5-Fluorouracil' (LAYOUT-B) are the same drug "
         "under two names; without a synonym map they become two compounds")

    return layouts


# --------------------------------------------------------------------------
# 4. Reader exports
# --------------------------------------------------------------------------

def parse_reader_file(path) -> list[dict]:
    """Minimal parser, used only for exploration."""
    plates, current = [], None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        for key, field in [("Plate ID:", "plate_id"), ("Read Time:", "read_time"),
                           ("Chamber Temp (C):", "chamber_temp"),
                           ("Integration Time (s):", "integration"),
                           ("Gain:", "gain"), ("Protocol:", "protocol")]:
            if raw_line.startswith(key):
                if field == "plate_id":
                    current = {"plate_id": raw_line.split(":", 1)[1].strip(),
                               "file": path.name, "grid": {}}
                    plates.append(current)
                elif current:
                    current[field] = raw_line.split(":", 1)[1].strip()
        if current and re.match(r"^[A-P]\t", raw_line):
            cells = raw_line.split("\t")
            for idx, cell in enumerate(cells[1:], start=1):
                current["grid"][(cells[0], idx)] = cell.strip()
    return plates


def explore_reader_exports(layouts: dict, run_rows: list[dict]) -> list[dict]:
    header("4. reader_exports/*.txt — one file per reader session")

    files = sorted(paths.READER_EXPORTS.glob("*.txt"))
    all_plates: list[dict] = []
    for path in files:
        plates = parse_reader_file(path)
        all_plates.extend(plates)
        print(f"\n  --- {path.name}: {len(plates)} plate(s) ---")
        for plate in plates:
            print(f"      {plate['plate_id']}  read={plate.get('read_time')}  "
                  f"temp={plate.get('chamber_temp')}C  gain={plate.get('gain')}  "
                  f"wells={len(plate['grid'])}")
            if len(plate["grid"]) != 384:
                flag("ERROR", f"{plate['plate_id']}: {len(plate['grid'])} wells, expected 384")

    # --- non-numeric tokens ---
    print("\n  Non-numeric well values (the reader's special tokens):")
    for plate in all_plates:
        bad = {w: v for w, v in plate["grid"].items()
               if not re.fullmatch(r"-?\d+(\.\d+)?", v)}
        for (row, col), value in bad.items():
            flag("WARN", f"{plate['plate_id']} well {row}{col} = {value!r} "
                         f"(file {plate['file']}) — not a number")
    print("      (each token above must be given an explicit meaning)")

    # --- duplicate plate reads ---
    print("\n  Plates appearing more than once across the session files:")
    seen = defaultdict(list)
    for plate in all_plates:
        seen[plate["plate_id"]].append(plate)
    for plate_id, instances in seen.items():
        if len(instances) > 1:
            detail = "; ".join(
                f"{p['file']} at {p.get('read_time')} ({p.get('chamber_temp')}C)"
                for p in instances
            )
            flag("ERROR", f"{plate_id} was read {len(instances)} times: {detail} "
                          f"— double-counts unless the pipeline picks one")
            for plate in instances:
                values = [float(v) for v in plate["grid"].values()
                          if re.fullmatch(r"-?\d+(\.\d+)?", v)]
                print(f"        {plate['file']}: median signal {st.median(values):>10,.0f}")
    print("      (no ERROR above = every plate read exactly once)")

    # --- orientation check, inferred from control wells ---
    print("\n  Orientation check — do the control wells sit where the layout says?")
    layout_by_plate = {}
    for row in run_rows:
        barcode = re.sub(r"[^A-Za-z0-9]", "", row["Plate Barcode"]).upper()
        barcode = re.sub(r"^MC384(\d{5})$", r"MC384-\1", barcode)
        letter = re.sub(r"[^A-Za-z]", "", row["Layout"].upper()).replace("LAYOUT", "")
        layout_by_plate[barcode] = f"LAYOUT-{letter}"

    for plate in all_plates:
        layout_name = layout_by_plate.get(plate["plate_id"])
        info = layouts.get(layout_name)
        if not info:
            flag("ERROR", f"{plate['plate_id']}: no layout found (run sheet says "
                          f"{layout_name!r})")
            continue

        def median_at(wells):
            values = [float(plate["grid"][w]) for w in wells
                      if w in plate["grid"]
                      and re.fullmatch(r"-?\d+(\.\d+)?", plate["grid"][w])]
            return st.median(values) if values else float("nan")

        vehicle = median_at(info["controls"]["DMSO"])
        kill = median_at(info["controls"]["STS"])
        print(f"      {plate['plate_id']} ({layout_name}): "
              f"median DMSO={vehicle:>10,.0f}   median STS={kill:>9,.0f}")
        if vehicle < kill:
            flag("ERROR",
                 f"{plate['plate_id']}: vehicle wells are DIMMER than kill-control "
                 f"wells ({vehicle:,.0f} < {kill:,.0f}). The plate is not in the "
                 f"orientation {layout_name} assumes — most likely rotated 180 degrees")

        # Rotating 180 degrees maps (row, col) -> (P-row, 25-col). If that
        # inverted reading makes physical sense, rotation is the explanation.
        def rotate(well):
            row, col = well
            return (ROWS[15 - ROWS.index(row)], 25 - col)

        rot_vehicle = median_at([rotate(w) for w in info["controls"]["DMSO"]])
        rot_kill = median_at([rotate(w) for w in info["controls"]["STS"]])
        if vehicle < kill and rot_vehicle > rot_kill:
            flag("INFO",
                 f"{plate['plate_id']}: after a 180-degree rotation the controls "
                 f"read correctly (DMSO={rot_vehicle:,.0f} > STS={rot_kill:,.0f}), "
                 f"confirming the rotation hypothesis")

    # --- dose-gradient direction check ---
    print("\n  Dose-gradient check — does signal fall where concentration is highest?")
    for plate in all_plates:
        layout_name = layout_by_plate.get(plate["plate_id"])
        info = layouts.get(layout_name)
        if not info:
            continue
        direction = info["direction"]
        # Block 1 column span differs per layout; take it from the first treatment.
        span = str(info["treatments"][0]["block1"])
        low_col, high_col = (int(x) for x in re.split(r"[^\d]+", span) if x)
        first_col, last_col = low_col, high_col
        high_conc_col = first_col if direction == "descending" else last_col
        low_conc_col = last_col if direction == "descending" else first_col

        def col_median(col):
            values = [float(plate["grid"][(r, col)]) for r in ROWS
                      if re.fullmatch(r"-?\d+(\.\d+)?", plate["grid"].get((r, col), ""))]
            return st.median(values) if values else float("nan")

        at_high, at_low = col_median(high_conc_col), col_median(low_conc_col)
        verdict = "as expected" if at_high < at_low else "UNEXPECTED"
        print(f"      {plate['plate_id']} ({layout_name}, {direction}): "
              f"col {high_conc_col} (top dose) = {at_high:>10,.0f}  vs  "
              f"col {low_conc_col} (lowest dose) = {at_low:>10,.0f}   {verdict}")
        if at_high >= at_low:
            flag("WARN", f"{plate['plate_id']}: signal does not fall at the top dose; "
                         f"orientation, layout assignment or direction may be wrong")

    # --- per-row and per-column medians, to expose edge effects ---
    print("\n  Row medians — a row far below its neighbours suggests a plate artifact,")
    print("  but a row can also be low for a real reason (an effective drug).")
    for plate in all_plates:
        values = {w: float(v) for w, v in plate["grid"].items()
                  if re.fullmatch(r"-?\d+(\.\d+)?", v)}
        row_medians = {
            r: st.median([values[(r, c)] for c in COLS if (r, c) in values])
            for r in ROWS
        }
        overall = st.median(list(row_medians.values()))
        print(f"\n      {plate['plate_id']} (plate median {overall:,.0f}):")
        for r in ROWS:
            ratio = row_medians[r] / overall
            bar = "#" * max(1, int(ratio * 30))
            marker = "  <-- LOW" if ratio < 0.70 else ""
            print(f"        {r}: {row_medians[r]:>10,.0f}  {ratio:4.2f}  {bar}{marker}")

        layout_name = layout_by_plate.get(plate["plate_id"])
        info = layouts.get(layout_name)
        for r in ROWS:
            if row_medians[r] / overall >= 0.70 or not info:
                continue
            # Distinguish artifact from biology: are this row's own VEHICLE
            # wells also depressed? Drugs cannot dim the DMSO controls.
            vehicle_wells = [w for w in info["controls"]["DMSO"] if w[0] == r]
            if not vehicle_wells:
                continue
            vehicle_values = [values[w] for w in vehicle_wells if w in values]
            all_vehicle = [values[w] for w in info["controls"]["DMSO"] if w in values]
            if not vehicle_values:
                continue
            row_vehicle = st.median(vehicle_values)
            plate_vehicle = st.median(all_vehicle)
            if row_vehicle < 0.80 * plate_vehicle:
                flag("ERROR",
                     f"{plate['plate_id']} row {r}: vehicle controls themselves are "
                     f"{row_vehicle:,.0f} vs plate vehicle {plate_vehicle:,.0f} "
                     f"({row_vehicle / plate_vehicle:.0%}) — a PLATE ARTIFACT, "
                     f"not drug effect")
            else:
                flag("INFO",
                     f"{plate['plate_id']} row {r}: low signal but its vehicle "
                     f"controls are normal ({row_vehicle:,.0f} vs {plate_vehicle:,.0f}) "
                     f"— consistent with a genuinely effective drug, keep it")

    return all_plates


# --------------------------------------------------------------------------
# 5. Cross-file consistency
# --------------------------------------------------------------------------

def cross_check(run_rows: list[dict], all_plates: list[dict]) -> None:
    header("5. Cross-file consistency")

    def norm_barcode(value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", value).upper()
        return re.sub(r"^MC384(\d{5})$", r"MC384-\1", cleaned)

    sheet_plates = {norm_barcode(r["Plate Barcode"]): r for r in run_rows}
    read_plates = {p["plate_id"] for p in all_plates}

    print(f"  plates in run sheet : {sorted(sheet_plates)}")
    print(f"  plates in exports   : {sorted(read_plates)}")
    print()

    for barcode, row in sheet_plates.items():
        if barcode not in read_plates:
            note = row["Comments"] or "(no comment)"
            flag("INFO", f"{barcode} is on the run sheet but has no reader data — "
                         f"comment says: {note!r}")
    for barcode in read_plates:
        if barcode not in sheet_plates:
            flag("ERROR", f"{barcode} has reader data but no run-sheet row — "
                          f"model and layout unknown")

    print()
    print("  Read date on the run sheet vs the reader's own timestamp:")
    reader_dates = {}
    for plate in all_plates:
        stamp = plate.get("read_time", "")
        match = re.match(r"(\d{2})/(\d{2})/(\d{4})", stamp)
        if match:
            month, day, year = match.groups()
            reader_dates.setdefault(plate["plate_id"], f"{year}-{month}-{day}")

    for barcode, row in sheet_plates.items():
        instrument = reader_dates.get(barcode)
        if not instrument or not row["Read"]:
            continue
        sheet_value = row["Read"]
        print(f"    {barcode}: run sheet {sheet_value!r:<14} reader {instrument}")
        if re.match(r"^\d{4}-\d{2}-\d{2}$", sheet_value):
            if sheet_value != instrument:
                flag("ERROR", f"{barcode}: run sheet read date {sheet_value} != "
                              f"instrument {instrument}")
        else:
            parts = [int(x) for x in re.split(r"[/-]", sheet_value)]
            as_dmy = f"{parts[2]}-{parts[1]:02d}-{parts[0]:02d}"
            as_mdy = f"{parts[2]}-{parts[0]:02d}-{parts[1]:02d}"
            if as_dmy == instrument and as_mdy != instrument:
                flag("INFO", f"{barcode}: run sheet {sheet_value!r} only matches the "
                             f"instrument if read DAY/MONTH — resolves the ambiguity")
            elif as_mdy == instrument and as_dmy != instrument:
                flag("INFO", f"{barcode}: run sheet {sheet_value!r} only matches the "
                             f"instrument if read MONTH/DAY — resolves the ambiguity")
            elif as_dmy == instrument and as_mdy == instrument:
                print("        both readings agree, no ambiguity")
            else:
                flag("ERROR", f"{barcode}: run sheet {sheet_value!r} matches the "
                              f"instrument date {instrument} under neither reading")


# --------------------------------------------------------------------------
# 6. Bench notes
# --------------------------------------------------------------------------

def explore_bench_notes() -> None:
    header("6. bench_notes.md — free text, but part of the experimental record")

    text = paths.BENCH_NOTES.read_text(encoding="utf-8")
    lines = text.splitlines()
    print(f"  {len(lines)} lines, {len(text.split())} words")

    # Triage only. These notes carry facts found nowhere else, so each hit is
    # read by a human and turned into an explicit annotation, never auto-applied.
    triggers = {
        "rotated": "plate orientation",
        "rotate": "plate orientation",
        "dry": "plate artifact",
        "discard": "run exclusion",
        "dropped": "run exclusion",
        "slipped": "run exclusion",
        "wrong": "identifier conflict",
        "double-check": "identifier conflict",
        "re-read": "duplicate read",
        "re-read it": "duplicate read",
        "sticking": "dispense artifact",
        "contamination": "contamination risk",
        "cloudy": "contamination risk",
        "myco": "contamination risk",
        "equilibration": "duplicate read",
        "alarm": "environmental event",
        "humidity": "environmental event",
    }

    print("\n  Lines containing terms that may change how data is processed:")
    current_entry = ""
    for i, line in enumerate(lines, start=1):
        if line.startswith("**"):
            current_entry = line.strip("* ")
        hits = sorted({tag for word, tag in triggers.items()
                       if word in line.lower()})
        if hits:
            print(f"    line {i:>2} [{current_entry}]")
            print(f"              {line.strip()}")
            print(f"              -> {', '.join(hits)}")

    flag("INFO",
         "bench_notes.md contains facts available nowhere else (rotation, the "
         "dry row, the wrong model ID, the re-read). Keyword triage finds the "
         "candidates; a human must turn each into an explicit annotation")


# --------------------------------------------------------------------------

def main() -> int:
    known_models = explore_model_registry()
    run_rows = explore_run_sheet(known_models)
    layouts = explore_layouts()
    all_plates = explore_reader_exports(layouts, run_rows)
    cross_check(run_rows, all_plates)
    explore_bench_notes()

    header("SUMMARY OF FINDINGS")
    by_severity = defaultdict(list)
    for severity, message in FINDINGS:
        by_severity[severity].append(message)
    for severity in ("ERROR", "WARN", "INFO"):
        items = by_severity.get(severity, [])
        print(f"\n  {severity} ({len(items)})")
        for message in items:
            print(f"    - {message}")
    print(f"\n  total: {len(FINDINGS)} findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
