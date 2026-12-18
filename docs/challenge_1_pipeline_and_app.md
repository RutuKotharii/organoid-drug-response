# Challenge 1: From Plate Reader to Dashboard (required)

Build a pipeline and a web app that turn the raw files in `data/raw/` into
curated, queryable data, and let technicians add new runs and review the
results.

Read `docs/data_guide.md` first.

## Scope: core first, then stretch

This challenge contains more work than fits in the time budget. That's on
purpose. Real lab data always has more problems than there's time to fix, and
deciding what matters is part of the job.

- **Core** is everything in this document not marked *Stretch*. A submission
  that does the core well, end to end, is a complete submission.
- **Stretch** items are marked *Stretch*. Do them only once the core works
  and is tested. They earn credit but never make up for a broken core.
- **You don't have to fix every problem in the data, but you do have to find
  them.** Fix the ones that change reported results. For the rest, record in
  `DECISIONS.md` what you saw, where, and what you'd do with more time. A
  problem you found and documented scores higher than a fix nobody can
  explain, and much higher than a problem you didn't notice.

## Part A: Pipeline

Write a pipeline (Python or R) that:

1. **Parses** every raw input: reader exports, plate layouts, run sheet,
   model registry, and bench notes. Carry information from the bench notes
   into your processing where it matters. How you do that (rules, manual
   annotations, a structured file you write by hand) is up to you. Explain
   your choice in `DECISIONS.md`.
2. **Transforms** the data into tidy, analysis-ready tables. At minimum:
   - one row per well per plate read, with its compound, concentration in a
     single consistent unit, and raw signal
   - canonical identifiers for models and plates
3. **Normalizes** each treatment well to percent viability using that plate's
   controls.
4. **Computes plate-level QC** and decides, with a documented rule, whether
   each plate passes.
5. **Fits dose-response curves** for each model × compound and reports at
   least IC50, Emax, and AUC. Define how you compute AUC. Report results
   honestly when a curve doesn't support a given summary value.
6. **Loads** the curated tables into a local **DuckDB** database file. Use at
   least **four tables** with a sensible schema (keys, types, and no
   duplicated facts). Describe the schema in your README.

The pipeline must be **re-runnable** from raw files to database with a single
command (see `docs/submission_checklist.md`).

### Data corrections

When you change, drop, or infer data (fixing an ID, converting a unit,
excluding a well, choosing between conflicting records), the pipeline must:

- log the correction (see **Logging** below), and
- leave a record in the database so a scientist can see what was changed and
  why.

Silent fixes count against you even when the result is correct.

## Part B: App

Build a web app with two parts.

### Data entry

A technician must be able to:

- **Register a new plate run**: plate barcode, model ID, layout, seeding /
  treatment / read dates, operator, and free-text notes.
- **Flag or exclude individual wells** with a required reason.
- *Stretch:* **Upload a reader export** for a registered run and have it
  processed into the database. Running the pipeline on demand from the app is
  fine. Without this, the core workflow is: drop the export into
  `data/raw/reader_exports/` and re-run the pipeline. Document that workflow
  in your user guide.

Validation is part of the requirement. Bad input should be rejected or
corrected with a clear message, never stored silently. Decide which rules
matter (for example: identifier formats, unknown models, impossible dates,
duplicate barcodes) and test them.

Every manual edit must be kept in an **audit trail** showing who, what, when,
and why.

### Visualization

The app must show at least **four outputs**, including at least **two
figures** and at least **two tables**:

| Required output | Type |
|---|---|
| Plate heatmap of raw or normalized signal for a selected plate | Figure |
| Dose-response curves (points and fitted line) for a selected model × compound | Figure |
| Per-plate QC summary with pass/fail status | Table |
| Results table of IC50 / Emax / AUC per model × compound, exportable to CSV | Table |

When a technician enters or excludes data, the outputs must reflect the
change.

*Stretch:* additional figures or tables that help a scientist make a
decision. Tell us in your README which decision each one supports.

Design for the people who'll use the app: bench scientists who are not
programmers. Clear labels, sensible defaults, and useful error messages
matter.

## Logging

- Write structured logs (for example JSON lines or `key=value`) to
  `logs/` as well as to the console.
- At minimum, log: each input file processed, row/well counts in and out of
  each step, every data correction, every QC decision, and errors with enough
  context (file, plate, well) to act on.
- Use log levels sensibly. A reader should be able to see at a glance what
  went wrong in a run.

## Tests

Write automated tests that run with one command inside the container. Cover
at least:

- parsing of the reader export format, including unusual values
- unit handling and identifier canonicalization
- normalization and QC math, checked against hand-computed values
- curve-fitting edge cases (for example, a compound with little or no effect)
- app input validation rules

We care more about tests that would catch real mistakes than about coverage
percentages.

## Documentation

Your repo's `README.md` must include:

- how to build and run everything (the commands we'll use)
- an overview of the pipeline steps and the database schema
- a short user guide for the app aimed at a bench scientist
- known limitations

Your `DECISIONS.md` should record each judgment call you made about the data
or the design: what you observed, what you chose, and why. Specific beats
generic. Point to the files, plates, or wells involved.
