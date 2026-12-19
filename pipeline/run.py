"""Pipeline entry point: `docker compose run --rm pipeline`

Raw files -> curated tables -> outputs/organoid.duckdb, in one command.

Stages, in order:
    1. parse      every raw input
    2. resolve    which read of each plate counts
    3. transform  orientation, exclusions, normalization
    4. QC         per plate, against a versioned rule
    5. fit        dose-response per model x compound
    6. load       into DuckDB

Every change the pipeline makes is recorded in the `corrections` table with
the evidence behind it, and every caveat it cannot resolve in `flags`.
"""

from __future__ import annotations

import logging
import sys

from pipeline import (annotations as ann, config, database, fit,
                      logging_setup, parse_layouts, parse_reader,
                      parse_registry, parse_run_sheet, paths, qc, transform)

log = logging.getLogger("pipeline.run")


def main() -> int:
    logging_setup.configure(level=logging.INFO)
    log.info("pipeline started", extra={"stage": "start"})

    try:
        # ---------------- 1. parse ----------------
        models = parse_registry.parse()
        log.info("stage complete", extra={"stage": "parse_registry",
                                          "models_out": len(models)})

        annotation_list = ann.load_annotations()
        ann.triage_bench_notes(annotations=annotation_list)

        layouts, revisions = parse_layouts.parse_workbook()
        log.info("stage complete", extra={
            "stage": "parse_layouts", "layouts_out": len(layouts),
            "change_log_entries": len(revisions),
            "layout_wells_out": sum(len(l.wells) for l in layouts.values())})

        reads = parse_reader.parse_directory(paths.READER_EXPORTS)
        log.info("stage complete", extra={
            "stage": "parse_reader", "plate_reads_out": len(reads),
            "wells_out": sum(len(r.wells) for r in reads)})

        read_dates: dict = {}
        for read in reads:
            if read.read_time:
                read_dates.setdefault(read.plate_barcode, read.read_time.date())

        runs, corrections = parse_run_sheet.parse(
            known_models=set(models), annotations=annotation_list,
            read_dates=read_dates,
            plates_with_reads={r.plate_barcode for r in reads},
        )
        flags = [f for r in runs for f in r.flags]
        log.info("stage complete", extra={
            "stage": "parse_run_sheet", "runs_out": len(runs),
            "corrections_out": len(corrections)})

        runs_by_plate = {r.plate_barcode: r for r in runs}

        # Every plate read must map to a registered run, or we do not know
        # which model it belongs to and must not guess.
        orphans = sorted({r.plate_barcode for r in reads} - set(runs_by_plate))
        if orphans:
            log.error("reader data with no run-sheet row",
                      extra={"plates": orphans})
            raise SystemExit(
                f"reader exports exist for {orphans} but the run sheet has no "
                f"row for them, so their model and layout are unknown"
            )

        # Layout revisions must legitimately apply to each plate.
        for run in runs:
            problem = layouts[run.layout_id].validate_treatment_date(
                run.treated.resolved)
            if problem:
                log.error("layout revision predates this plate",
                          extra={"plate": run.plate_barcode, "problem": problem})

        # ---------------- 2. resolve duplicate reads ----------------
        decided, dup_corrections = transform.choose_reads(reads, annotation_list)
        corrections.extend(dup_corrections)

        # ---------------- 3. transform ----------------
        plates = []
        for read, superseded, reason in decided:
            run = runs_by_plate[read.plate_barcode]
            plate, plate_corrections = transform.build_plate(
                read, run, layouts[run.layout_id], annotation_list,
                is_superseded=superseded, superseded_reason=reason,
            )
            plates.append(plate)
            corrections.extend(plate_corrections)
            flags.extend(f for f in plate.flags if f not in flags)

        log.info("stage complete", extra={
            "stage": "transform", "plates_out": len(plates),
            "wells_out": sum(len(p.wells) for p in plates),
            "wells_excluded": sum(1 for p in plates for w in p.wells if w.is_excluded),
            "plates_rotated": sum(1 for p in plates if p.rotation_applied)})

        # ---------------- 4. QC ----------------
        qc_results = [(plate, qc.assess(plate)) for plate in plates]
        log.info("stage complete", extra={
            "stage": "qc",
            "plates_assessed": len(qc_results),
            "passed": sum(1 for _, q in qc_results if q.qc_status == "PASS"),
            "failed": sum(1 for _, q in qc_results if q.qc_status == "FAIL")})

        # ---------------- 5. fit ----------------
        curves = fit.fit_all(plates)
        log.info("stage complete", extra={
            "stage": "fit", "curves_out": len(curves)})

        # ---------------- 6. load ----------------
        counts = database.load(
            models=models, runs=runs, layouts=layouts, plates=plates,
            qc_results=qc_results, curves=curves,
            corrections=corrections, flags=flags,
        )

    except Exception as exc:                      # noqa: BLE001
        log.exception("pipeline failed", extra={"error": str(exc)})
        return 1

    open_flags = [f for f in flags if f.is_open]

    print()
    print("=" * 70)
    print("PIPELINE COMPLETE")
    print("=" * 70)
    print(f"  database : {paths.CURATED_DB}")
    print(f"  log      : {paths.PIPELINE_LOG}")
    print()
    for table, n in counts.items():
        print(f"    {table:<16} {n:>6} rows")
    print()
    print(f"  corrections made        : {len(corrections)}")
    print(f"  plates rotated          : {sum(1 for p in plates if p.rotation_applied)}")
    print(f"  wells excluded          : "
          f"{sum(1 for p in plates for w in p.wells if w.is_excluded)}")
    failed = [q.plate_barcode for _, q in qc_results if q.qc_status == "FAIL"]
    print(f"  plates failing QC       : {len(failed)}"
          + (f"  ({', '.join(sorted(set(failed)))})" if failed else ""))
    censored = sum(1 for c in curves if c.fit_status == "censored")
    print(f"  curves fitted           : {len(curves)}  ({censored} censored IC50)")
    if open_flags:
        print()
        print(f"  !! {len(open_flags)} FLAG(S) NEED HUMAN CONFIRMATION:")
        for flag in open_flags:
            print(f"     - {flag.plate_barcode} [{flag.code}] "
                  f"{flag.message.split('.')[0]}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
