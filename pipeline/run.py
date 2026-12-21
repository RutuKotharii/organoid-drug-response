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

import datetime as _dt
import logging
import sys
from dataclasses import dataclass, field

from pipeline import (annotations as ann, config, database, fit, ledger,
                      logging_setup, parse_layouts, parse_reader,
                      parse_registry, parse_run_sheet, paths, qc, records,
                      transform)
from pipeline.parse_run_sheet import ParsedDate, PlateRun
from pipeline.records import Flag

log = logging.getLogger("pipeline.run")


@dataclass
class Artifacts:
    """Everything one build produces, before anything is written anywhere.

    Returned by build() so the app can compute a PREVIEW -- what the results
    WOULD be if a candidate exclusion were applied -- without touching the
    database. The app shows the difference, the analyst accepts or cancels,
    and only then is anything recorded. That is why build() and main() are
    separate: the app must be able to run the real pipeline and throw the
    answer away.
    """
    models: dict = field(default_factory=dict)
    runs: list = field(default_factory=list)
    layouts: dict = field(default_factory=dict)
    plates: list = field(default_factory=list)
    qc_results: list = field(default_factory=list)
    curves: list = field(default_factory=list)
    corrections: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    replay: "ledger.Replay | None" = None

    def curve(self, model_id: str, compound: str):
        for c in self.curves:
            if c.model_id == model_id and c.compound == compound:
                return c
        return None

    def qc_for(self, plate_barcode: str):
        return [q for p, q in self.qc_results
                if p.plate_barcode == plate_barcode]


def _registered_run(record: dict, line: int) -> PlateRun:
    """A run registered in the app, as a PlateRun the pipeline can carry.

    Built from already-validated ledger values, so the dates are unambiguous
    ISO and need none of the month/day reasoning D4 required of the run sheet.
    `basis` says where the value came from, exactly as the run-sheet parser
    records how it resolved each date.
    """
    def _date(key: str) -> ParsedDate:
        raw = record.get(key)
        value = _dt.date.fromisoformat(raw) if raw else None
        return ParsedDate(raw=raw or "", resolved=value, ambiguous=False,
                          basis="entered in the app as an unambiguous date")

    barcode = record["plate_barcode"]
    who = record.get("operator", "?")
    return PlateRun(
        plate_barcode=barcode, plate_barcode_raw=barcode,
        model_id=record["model_id"], model_id_raw=record["model_id"],
        layout_id=record["layout_id"], layout_id_raw=record["layout_id"],
        seeded=_date("seeded_on"), treated=_date("treated_on"),
        read=_date("read_on"), operator=who,
        comments=str(record.get("notes") or ""),
        # 'registered' is the same status D11 gave MC384-10239: a run that
        # exists on paper but has produced no numbers yet. Reusing it keeps
        # "registered, awaiting a read" distinct from "never existed".
        status="registered", source_line=line,
    )


def build(*, extra_exclusions: list[dict] | None = None,
          apply_ledger: bool = True) -> Artifacts:
    """Run every stage except the load, and return the results in memory.

    `extra_exclusions` are candidate edits that are NOT in the ledger: the app
    passes one here to preview its effect before committing it. They are
    applied exactly like ledger edits, so the preview is computed by the same
    code that will produce the real answer, and the two cannot disagree.
    """
    out = Artifacts()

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
    records.log_corrections(corrections, stage="parse_run_sheet")
    log.info("stage complete", extra={
        "stage": "parse_run_sheet", "runs_out": len(runs),
        "corrections_out": len(corrections)})

    # ---------------- 1b. replay the manual-edit ledger ----------------
    # The app's edits are an INPUT to the pipeline, read here alongside the
    # packet's own files. That is what makes them survive a rebuild: the CLI
    # and the app both produce `packet data + replayed overlay`, so it never
    # matters which one ran last.
    replay = ledger.Replay()
    if apply_ledger:
        replay = ledger.replay(
            known_models=list(models), known_layouts=list(layouts),
            known_plates={r.plate_barcode for r in reads},
            existing_barcodes=[r.plate_barcode for r in runs],
        )
    for candidate in (extra_exclusions or []):
        # Preview-only edits, not yet in the ledger. Applied by the same path
        # so the preview cannot disagree with the eventual rebuild.
        plate_key = candidate.get("plate_barcode")
        well_key = candidate.get("well")
        if plate_key and well_key:
            if candidate.get("event") == "unexclude_well":
                replay.exclusions.get(plate_key, {}).pop(well_key, None)
            else:
                replay.exclusions.setdefault(plate_key, {})[well_key] = candidate
    out.replay = replay

    # A refused ledger line never stops the build, but it must never pass
    # unnoticed either: it becomes an open flag requiring confirmation.
    for refusal in replay.refused:
        flags.append(Flag(
            plate_barcode="-", code="ledger_record_refused", severity="warning",
            message=(f"manual edit on ledger line {refusal.line_no} was NOT "
                     f"applied: {refusal.reason}"),
            citation=f"{paths.MANUAL_LEDGER.name}:{refusal.line_no}",
            verification=refusal.raw, requires_confirmation=True,
        ))

    runs_by_plate = {r.plate_barcode: r for r in runs}

    # Runs registered in the app join the run sheet's own rows. A barcode
    # already on the run sheet is never overwritten by a registration.
    for barcode, record in sorted(replay.registrations.items()):
        if barcode in runs_by_plate:
            continue
        # source_line 0 marks "not from the run sheet": no CSV line is 0, so
        # the loader can tell an app registration from a parsed row.
        registered = _registered_run(record, line=0)
        runs.append(registered)
        runs_by_plate[barcode] = registered
        log.info("run registered in the app", extra={
            "event": "registered_run_applied", "plate": barcode,
            "model": record.get("model_id"),
            "operator": record.get("operator")})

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
    n_parse_corrections = len(corrections)
    decided, dup_corrections = transform.choose_reads(reads, annotation_list)
    corrections.extend(dup_corrections)

    # ---------------- 3. transform ----------------
    plates = []
    for read, superseded, reason in decided:
        run = runs_by_plate[read.plate_barcode]
        plate, plate_corrections = transform.build_plate(
            read, run, layouts[run.layout_id], annotation_list,
            is_superseded=superseded, superseded_reason=reason,
            manual_exclusions=replay.excluded_wells(read.plate_barcode),
        )
        plates.append(plate)
        corrections.extend(plate_corrections)
        flags.extend(f for f in plate.flags if f not in flags)

    records.log_corrections(corrections[n_parse_corrections:],
                            stage="transform")
    log.info("stage complete", extra={
        "stage": "transform", "plates_out": len(plates),
        "wells_out": sum(len(p.wells) for p in plates),
        "wells_excluded": sum(1 for p in plates for w in p.wells if w.is_excluded),
        "manual_exclusions_applied": replay.n_applied,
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
    log.info("stage complete", extra={"stage": "fit", "curves_out": len(curves)})

    out.models, out.runs, out.layouts = models, runs, layouts
    out.plates, out.qc_results, out.curves = plates, qc_results, curves
    out.corrections, out.flags = corrections, flags
    return out


def main() -> int:
    logging_setup.configure(level=logging.INFO)
    log.info("pipeline started", extra={"stage": "start"})

    try:
        built = build()
        # ---------------- 6. load ----------------
        counts = database.load(
            models=built.models, runs=built.runs, layouts=built.layouts,
            plates=built.plates, qc_results=built.qc_results,
            curves=built.curves, corrections=built.corrections,
            flags=built.flags, replay=built.replay,
        )
    except Exception as exc:                      # noqa: BLE001
        log.exception("pipeline failed", extra={"error": str(exc)})
        return 1

    plates, curves = built.plates, built.curves
    qc_results, corrections = built.qc_results, built.corrections
    open_flags = [f for f in built.flags if f.is_open]
    replay = built.replay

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
    # Manual edits are reported every run, from either command, so it is
    # always visible that the database carries an overlay and how big it is.
    print(f"  manual edits applied    : {replay.n_applied}"
          f"  ({len(replay.registrations)} run(s) registered)")
    if replay.refused:
        print(f"  !! manual edits REFUSED : {len(replay.refused)}"
              f"  (see flags; nothing was applied silently)")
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
