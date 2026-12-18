# Data Guide

This guide describes the raw inputs for Challenge 1 and gives background on
the assay. All data in this repo is synthetic.

Real lab data is messy, and so is this data. Not every problem is labeled.
Read every file, including the free text, before deciding how to process it.

## Assay background

Each patient-derived organoid **model** is dissociated, seeded into 384-well
plates, and treated with a panel of compounds at several concentrations.
After a fixed incubation, a luminescent cell-viability reagent is added and a
plate reader measures luminescence per well. More light means more viable
cells (more ATP).

Each plate contains:

- **Vehicle (negative) control wells** treated with DMSO only. These represent
  100% viability.
- **Positive control wells** treated with a high dose of a cytotoxic compound.
  These represent 0% viability.
- **Treatment wells** with a test compound at one of several concentrations,
  typically a serial dilution, with replicates.

Typical downstream outputs are percent viability per well, plate-level QC
metrics (for example the Z′-factor and coefficient of variation of the
controls), and per model × compound dose-response summaries such as IC50,
Emax, and area under the curve (AUC).

## Identifiers

| Entity | Canonical format | Example |
|---|---|---|
| Organoid model | `ORG-<tissue code>-<3 digits>` | `ORG-LU-014` |
| Plate barcode | `MC384-<5 digits>` | `MC384-10233` |
| Layout | `LAYOUT-<letter>` | `LAYOUT-B` |
| Well | Row letter A–P + column 1–24 | `P24` |

Tissue codes: `LU` lung, `CR` colorectal, `PA` pancreas, `BR` breast,
`OV` ovary.

Identifiers were typed by people. Expect them to deviate from the canonical
format.

## Raw files (`data/raw/`)

### `reader_exports/*.txt`

Exports from the lab's plate reader (a LumiScan 9000). Each file is one
reader session and may contain **one or more plates**. For each plate, the
file has a metadata header block (plate barcode, read timestamp, instrument
settings) followed by a 16 × 24 grid of luminescence values, rows A–P and
columns 1–24. Look at the files directly to learn the exact layout.

Values are raw relative light units (RLU). The reader writes special tokens
for wells it couldn't measure.

### `plate_layouts.xlsx`

One worksheet per layout. Each worksheet defines, for every well, the
compound (or control) and the concentration. Several plates can share a
layout. The spreadsheet was maintained by hand and formatted for people to
read, not for machines to parse.

### `run_sheet.csv`

One row per plate run: plate barcode, model ID, layout ID, seeding date,
treatment date, read date, and operator initials. Filled in by hand at the
bench.

### `bench_notes.md`

Free-text notes the technician wrote during the experiment. These are
informal, but they are part of the experimental record.

### `model_registry.csv`

The lab's list of organoid models with tissue of origin, diagnosis, and
date established.

## Challenge 2 database (`data/genomics.duckdb`)

A DuckDB database with genomic and drug-response data for a larger cohort of
models. It is independent of the Challenge 1 plates. See
`docs/challenge_2_sql.md` for the schema.

## Challenge 3 files (`data/open_problem/`)

Records for a single model across several months. They're described in
`docs/challenge_3_open_problem.md`.
