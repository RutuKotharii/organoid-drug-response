"""Verify rotation correction, exclusions, normalization and QC."""
import logging
import statistics as st

from pipeline import annotations as ann
from pipeline import (logging_setup, parse_layouts, parse_reader,
                      parse_registry, parse_run_sheet, paths, qc, transform)

logging_setup.configure(level=logging.WARNING)

models = parse_registry.parse()
annotations = ann.load_annotations()
layouts, _ = parse_layouts.parse_workbook()
reads = parse_reader.parse_directory(paths.READER_EXPORTS)

read_dates = {}
for r in reads:
    if r.read_time:
        read_dates.setdefault(r.plate_barcode, r.read_time.date())

runs, corrections = parse_run_sheet.parse(
    known_models=set(models), annotations=annotations, read_dates=read_dates,
    plates_with_reads={r.plate_barcode for r in reads})
runs_by_plate = {r.plate_barcode: r for r in runs}

print("=" * 78)
print("1. WHICH READ COUNTS")
print("=" * 78)
decided, dup_corr = transform.choose_reads(reads, annotations)
for read, superseded, reason in decided:
    print(f"  {read.plate_barcode}  {read.source_file[-12:]}  "
          f"{str(read.read_time)}  {read.chamber_temp_c}C  "
          f"-> {'SUPERSEDED' if superseded else 'kept'}")

print()
print("=" * 78)
print("2. ROTATION DETECTION  (180 degrees)")
print("=" * 78)
plates, all_corr = [], list(corrections) + list(dup_corr)
for read, superseded, reason in decided:
    run = runs_by_plate[read.plate_barcode]
    layout = layouts[run.layout_id]
    plate, corr = transform.build_plate(
        read, run, layout, annotations,
        is_superseded=superseded, superseded_reason=reason)
    plates.append(plate)
    all_corr.extend(corr)
    print(f"  {read.plate_barcode} ({run.layout_id}, {read.source_file[-12:]}): "
          f"rotation_applied={plate.rotation_applied}")

print()
print("  PROOF for the rotated plate — layout position A1 is a VEHICLE well,")
print("  so it must be bright. Physical well A1 on the plate as read is dim.")
rot = next(p for p in plates if p.rotation_applied)
raw_by_physical = {(w.well_row, w.well_col): w.raw_rlu for w in rot.read.wells}
for lrow, lcol in [("A", 1), ("A", 2), ("A", 24), ("P", 24)]:
    prow, pcol = transform._rotate(lrow, lcol, 24)
    mapped = next(w for w in rot.wells if w.well_row == lrow and w.well_col == lcol)
    print(f"    layout {lrow}{lcol:<2} ({mapped.well_type:<16}) "
          f"<- physical {prow}{pcol:<2} raw={raw_by_physical[(prow, pcol)]:>9,.0f}   "
          f"(physical {lrow}{lcol} as read was "
          f"{raw_by_physical[(lrow, lcol)]:>9,.0f})")

print()
print("  Dose gradient after correction (trametinib, layout rows A/B, block 1):")
series = sorted(
    [(w.concentration_um, w.raw_rlu, w.viability_pct)
     for w in rot.wells
     if w.compound == "Trametinib" and w.block == 1 and w.well_row == "A"],
    key=lambda t: -t[0])
for conc, raw, via in series:
    bar = "#" * max(0, int((via or 0) / 4))
    print(f"    {conc:>10.5f} uM  raw={raw:>9,.0f}  viability={via:>6.1f}%  {bar}")

print()
print("=" * 78)
print("3. EXCLUSIONS")
print("=" * 78)
for p in plates:
    ex = [w for w in p.wells if w.is_excluded]
    if not ex:
        continue
    reasons = {}
    for w in ex:
        reasons.setdefault(w.exclusion_reason, []).append(w.well)
    print(f"  {p.plate_barcode} ({p.read.source_file[-12:]}): {len(ex)} wells")
    for reason, wells in reasons.items():
        shown = ", ".join(wells[:6]) + (" ..." if len(wells) > 6 else "")
        print(f"      {len(wells):>3} wells [{shown}]")
        print(f"          reason: {reason[:110]}")

print()
print("=" * 78)
print("4. NORMALIZATION")
print("=" * 78)
print(f"  {'plate':<13} {'file':<13} {'vehicle_med':>12} {'kill_med':>10} "
      f"{'span':>10}  {'vehicle%':>9} {'kill%':>7}")
for p in plates:
    if p.vehicle_median is None:
        print(f"  {p.plate_barcode:<13} NOT NORMALIZED")
        continue
    v = st.median([w.viability_pct for w in p.wells
                   if w.well_type == "vehicle" and not w.is_excluded
                   and w.viability_pct is not None])
    k = st.median([w.viability_pct for w in p.wells
                   if w.well_type == "positive_control" and not w.is_excluded
                   and w.viability_pct is not None])
    print(f"  {p.plate_barcode:<13} {p.read.source_file[-12:]:<13} "
          f"{p.vehicle_median:>12,.0f} {p.kill_median:>10,.0f} "
          f"{p.vehicle_median - p.kill_median:>10,.0f}  {v:>8.1f}% {k:>6.1f}%")
print("  (vehicle must normalize to ~100%, kill to ~0% by construction)")

print()
print("=" * 78)
print("5. PLATE QC")
print("=" * 78)
print(f"  {'plate':<13} {'file':<13} {'Z-prime':>8} {'veh CV%':>8} {'kill CV%':>9} "
      f"{'n_veh':>6} {'n_kill':>7} {'window':>7}  status")
for p in plates:
    result = qc.assess(p)
    z = f"{result.z_prime:.3f}" if result.z_prime is not None else "n/a"
    vcv = f"{result.vehicle_cv_pct:.1f}" if result.vehicle_cv_pct else "n/a"
    kcv = f"{result.kill_cv_pct:.1f}" if result.kill_cv_pct else "n/a"
    win = f"{result.signal_window:.0f}x" if result.signal_window else "n/a"
    tag = " [SUPERSEDED]" if p.is_superseded else ""
    print(f"  {p.plate_barcode:<13} {p.read.source_file[-12:]:<13} {z:>8} {vcv:>8} "
          f"{kcv:>9} {result.n_vehicle:>6} {result.n_kill:>7} {win:>7}  "
          f"{result.qc_status}{tag}")
    for reason in result.qc_reasons:
        print(f"        - {reason}")

print()
print("=" * 78)
print("6. OPEN FLAGS REQUIRING HUMAN CONFIRMATION")
print("=" * 78)
for p_ in plates:
    for f in p_.flags:
        mark = "NEEDS CONFIRMATION" if f.is_open else f.severity
        print(f"  {p_.plate_barcode} [{mark:<18}] {f.code}")
        print(f"      {f.message[:100]}")
        if f.citation:
            print(f"      cite: {f.citation[:100]}")

print()
print("=" * 78)
print("7. SAMPLE CORRECTIONS WITH CITATION + VERIFICATION")
print("=" * 78)
for c in all_corr:
    if c.rule in {"annotated_model_correction", "detect_plate_rotation",
                  "resolve_duplicate_read", "annotated_discard_run"}:
        print(f"  {c.summary()}")
        print(f"      cite  : {c.citation[:110]}")
        print(f"      verify: {c.verification[:110]}")

print()
print(f"TOTAL CORRECTIONS LOGGED: {len(all_corr)}")
by_rule = {}
for c in all_corr:
    by_rule[c.rule] = by_rule.get(c.rule, 0) + 1
for rule, count in sorted(by_rule.items(), key=lambda kv: -kv[1]):
    print(f"  {count:>4}  {rule}")
