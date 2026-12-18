"""Verify the full parse stage end to end."""
import logging

logging.basicConfig(level=logging.WARNING, format="  LOG %(levelname)s %(message)s")

from pipeline import annotations as ann
from pipeline import parse_layouts, parse_reader, parse_registry, parse_run_sheet, paths

print("=" * 78)
print("REGISTRY")
models = parse_registry.parse()
print(f"  {len(models)} models: {sorted(models)}")

print("\n" + "=" * 78)
print("ANNOTATIONS")
annotations = ann.load_annotations()
for a in annotations:
    print(f"  {a.plate_barcode}  {a.action:<15} {a.payload if a.payload else ''}")
print(f"  dismissed (read, no action needed): {len(ann.load_dismissed())}")

print("\n" + "=" * 78)
print("BENCH NOTE TRIAGE  (uncovered = flagged but never annotated)")
hits = ann.triage_bench_notes(annotations=annotations)
for h in hits:
    mark = "covered" if h.covered else "UNCOVERED"
    print(f"  line {h.lineno:>2} [{mark:<9}] {h.categories} {h.text[:58]}")

print("\n" + "=" * 78)
print("READER -> read dates used to disambiguate the run sheet")
plates = parse_reader.parse_directory(paths.READER_EXPORTS)
read_dates = {}
for p in plates:
    if p.read_time:
        read_dates.setdefault(p.plate_barcode, p.read_time.date())
for k, v in sorted(read_dates.items()):
    print(f"  {k} -> {v}")

print("\n" + "=" * 78)
print("RUN SHEET")
runs, corrections = parse_run_sheet.parse(
    known_models=set(models), annotations=annotations, read_dates=read_dates
)
print(f"\n  {'plate':<13} {'model':<12} {'layout':<9} {'seeded':<11} "
      f"{'treated':<11} {'read':<11} {'status':<10} flags")
print("  " + "-" * 104)
for r in runs:
    print(f"  {r.plate_barcode:<13} {r.model_id:<12} {r.layout_id:<9} "
          f"{str(r.seeded.resolved or '-'):<11} {str(r.treated.resolved or '-'):<11} "
          f"{str(r.read.resolved or '-'):<11} {r.status:<10} {r.flags}")

print(f"\n  DATE RESOLUTION BASIS")
for r in runs:
    for label, d in (("seeded", r.seeded), ("treated", r.treated), ("read", r.read)):
        if d.raw and not d.basis.startswith("ISO"):
            print(f"    {r.plate_barcode} {label:<8} {d.raw!r:<14} -> "
                  f"{str(d.resolved):<12} ({d.basis})")

print(f"\n  CORRECTIONS ({len(corrections)})")
for c in corrections:
    print(f"    {c.entity_key} {c.field:<14} {c.old_value!r:<16} -> {c.new_value!r:<14} "
          f"[{c.rule}]")

print("\n" + "=" * 78)
print("LAYOUT VALIDITY FOR EACH REAL PLATE")
layouts, revisions = parse_layouts.parse_workbook()
for r in runs:
    layout = layouts[r.layout_id]
    problem = layout.validate_treatment_date(r.treated.resolved)
    print(f"  {r.plate_barcode} {r.layout_id} treated={r.treated.resolved} "
          f"rev={layout.revision_number} eff={layout.effective_from} -> "
          f"{'OK' if problem is None else 'FLAGGED: ' + problem}")
