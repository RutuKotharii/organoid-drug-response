# Organoid drug-response screen

A pipeline that turns raw 384-well CTG plate-reader exports into a curated
DuckDB database, plus a web app for data entry, well exclusion and review.

Everything runs in Docker. `data/` is mounted read-only and is never written
to; `shasum -a 256 -c data/MANIFEST.sha256` reports 14/14 OK after any run.

## Running it

```bash
docker compose build
docker compose run --rm pipeline     # raw files -> outputs/organoid.duckdb
docker compose run --rm tests        # 243 tests
docker compose up app                # the web app on http://localhost:8080
docker compose run --rm sql          # the Challenge 2 queries -> outputs/sql/
```

Outputs land in `outputs/`, structured logs in `logs/pipeline.jsonl` — one
JSON object per line tagged with its `run_id`: one per input file, one per
stage (counts in and out, so a dropped record shows as two numbers that
disagree), one per change. `plate`, `file` and `well` are separate fields, so
`jq 'select(.plate == "MC384-10236")'` works.

## How the pipeline works

```
replay ledger  ->  parse  ->  transform  ->  QC  ->  fit  ->  load
```

| Stage | Module | What it does |
|---|---|---|
| parse | `parse_reader`, `parse_layouts`, `parse_run_sheet`, `parse_registry` | Read the four input formats; canonicalize identifiers and units |
| transform | `transform.py` | Fix orientation, apply verified corrections, exclude wells, normalize to % viability |
| QC | `qc.py` | Score each read; PASS / FAIL with a reason |
| fit | `fit.py` | 4PL dose-response per model × compound |
| load | `database.py` | Write ten tables to DuckDB |

Before `parse`, the pipeline replays `outputs/manual_entries.jsonl` — the
append-only record of edits made in the app — so exclusions, run
registrations and uploaded exports are reapplied on every rebuild. Uploaded
exports are read from `outputs/uploads/` alongside the packet's own.

**A bench note is a claim, not an instruction.** Each note in
`config/annotations.yaml` names a check in `pipeline/verification.py` via
`verified_by`, and the correction is applied **only if that check passes
against the data**. A note the data refutes is refused and raises a flag; a
defect the data shows but nobody wrote down is still caught, because the
checks run regardless. A claim the data cannot settle — a pending mycoplasma
test — carries no `verified_by` and becomes a flag needing a human. Every
correction stores both its citation (the quote) and its verification (the
numbers). This run makes **51 corrections**, rotates **1 plate** and excludes
**27 wells**, none of them silently.

**A flag is checked but not gated**, which is the one deliberate exception. A
correction changes data, so it is applied only when the check passes. A flag
changes nothing and only warns, so suppressing one because a threshold
happened not to trip would delete a caveat a technician wrote down. The check
decides what the evidence *says*, not whether the reader is told — so a near
miss is recorded as a near miss, never rounded to a silent pass.

## Reading the results

One row per model × compound in `dose_response`. The columns that are easy to
misread:

| Column | Meaning |
|---|---|
| **`ic50_um`** | **ABSOLUTE IC50** — where the fitted curve crosses **50% of vehicle viability**. The reported IC50. |
| `ic50_qualifier` | `=`, `>`, `<`, `undetermined`. **Only `=` means `ic50_um` is a measurement.** 11 of 48 curves are censored; filter on `=` before any statistic over IC50s. |
| `ic50_relative_um` | RELATIVE IC50 — the curve's own inflection point. **Never rank compounds on this.** |
| `emax_viability_pct` | **Observed** median viability at the top dose, not the fitted floor. |
| `fit_bottom_pct` | Fitted lower plateau. Meaningful **only when `plateau_observed` is true** (false on 10 of the 40 fitted curves). |
| `auc` | Trapezoid over log₁₀(concentration) of **observed** medians, normalised to the tested range. 1.0 = no effect. Range-dependent, so it ranks **models within one compound**, never compounds against each other. |
| `outlier_wells` | Replicate wells far from their dose group — flagged, **kept in the fit** (24 curves). |
| `ic50_stability_ratio` | Fold-change in IC50 if the most deviant well were dropped. Median 1.009×, worst 1.050×, so no reported IC50 rests on one well. |
| `fit_status` | `ok`, `censored`, `failed`, `insufficient_points`, `excluded_plate_failed`. |

The two coincide only when a drug kills completely — here they differ by more
than 1.15-fold on **27 of the 29** measurable curves. ORG-CR-031 / trametinib
is the clearest: relative IC50 0.32 µM looks potent, but Emax is 51.7%, the
curve never crosses 50%, and the absolute IC50 is censored at **>1 µM**.
Reporting the relative value would make a drug that never kills half the cells
look like one that wipes them out (**D15**; **D20** AUC, **D18** plateaus).

**A failed plate is recorded, not deleted.** It contributes nothing to any
curve, but its wells and QC row are kept, and `dose_response` still carries a
row with `fit_status = 'excluded_plate_failed'` and NULL IC50/Emax/AUC —
otherwise a **failed** assay looks identical to one **never run** (**D14**).

## QC rules

A read passes if all of these hold. Thresholds live in `config/mappings.yaml`
under `qc:` and are **versioned** (`rule_version`), so any stored verdict can
be traced to the rule that produced it — this lab has already moved its own
threshold once (v1.2 Z′≥0.3 → v1.4 Z′≥0.5).

| Rule | Threshold |
|---|---|
| Z′ factor | ≥ 0.5 |
| Vehicle median above kill median | required |
| Usable control wells per side | ≥ 3 |
| Replicate-row agreement | gap ≤ 25 pp |
| Inert-dose anchor drift | ≤ 15 points from 100% |
| Cell-free background (LAYOUT-B) | ≤ 0.5× the kill mean |

Two plausible-looking rules were **removed** after being checked against the
data: a vehicle-CV gate (provably unreachable — Z′ ≥ 0.5 already implies
vehicle CV ≤ ~16% here) and a "wells above 100%" gate (fired on 4 of 7 reads
including the two healthiest plates, and on neither that failed). Both are
still recorded as diagnostics. See **D17**.

**2 of 7 reads fail**: the cold first read of MC384-10236 (Z′ 0.184) and
MC384-10237 (Z′ 0.193, the sticking multichannel).

## Database

`outputs/organoid.duckdb` — ten tables and five views.

| Table | Rows | Contents |
|---|---|---|
| `models` | 8 | Organoid lines from the registry |
| `plate_runs` | 7 | One row per plate run |
| `layout_wells` | 768 | Both plate layouts, well by well |
| `plate_reads` | 7 | Reader sessions, with instrument metadata |
| `well_reads` | 2688 | Every well, including excluded ones, never deleted |
| `plate_qc` | 7 | Per-read QC verdict, metrics and reasons |
| `dose_response` | 48 | Fitted curves per model × compound |
| `corrections` | 51 | Every change made, with citation and verification |
| `flags` | 4 | Open caveats, including those needing human confirmation |
| `audit_log` | 0 | One row per edit made in the app; 0 until someone makes one |

A compound and its concentration are facts about a **layout position**, not
about a well read, so they are stored once in `layout_wells` rather than
copied onto all 2,688 well rows. The views remove the resulting joins:

| View | Use it for |
|---|---|
| `well_results` | the analysis-ready table — well, compound, concentration (always µM), raw RLU, % viability, exclusion status, plate QC verdict |
| `curve_flags` | the full message and evidence behind the codes in `dose_response.flags` |
| `manual_exclusions_current` | what the app's edits add up to **now** (latest event wins) |
| `well_flags_current` | wells someone doubted but kept in the calculations |
| `uploads_current` | which uploaded exports count **now** |

```sql
SELECT compound, concentration_um, raw_rlu, viability_pct
FROM well_results
WHERE plate_barcode = 'MC384-10234' AND NOT is_excluded;
```

`audit_log` is a mirror of the JSONL ledger, rebuilt from it on every run, so
the database can be deleted without losing a single edit:

```sql
SELECT seq, occurred_at, actor, action, target, batch_id, reason
FROM audit_log ORDER BY seq;
```

## Using the app

```bash
docker compose up app     # then open http://localhost:8080
```

Written for whoever ran the plates — no SQL, no files. **Put your initials in
the sidebar first:** every screen reads without them, but nothing changes
until they are there — an exclusion nobody signed is one nobody can ask about.

| Screen | The question it answers |
|---|---|
| **Overview** | *Did my plate work?* Every run with its QC verdict and the reason for any failure. Start here. |
| **Plate view** | *What happened on the plate?* The 384 wells as a heatmap. Excluded wells are outlined in red and still drawn; flagged wells carry an amber diamond. Hover for compound, dose, RLU, viability. |
| **Results** | *What did my compound do?* Dose-response curve with every individual well plotted, and IC50 / Emax / AUC beside it. Exportable to CSV. |
| **Compare models** | *Does this drug hit the line it should?* One compound across every line tested. |
| **Data entry** | Exclude, flag or restore wells — one, several, or a whole row or column — register a run, upload or withdraw a reader export. |
| **Audit trail** | *Who changed what?* Every edit in order, with who, when and why. |

**Everything is previewed before it is recorded.** The app reruns the real
pipeline and shows **every curve that moves** — IC50, Emax and AUC before and
after, plus any QC verdict that flips — and only then offers **Apply and
record**. Excluding one vehicle well on MC384-10233 moves **eight** curves,
because the vehicle median anchors the whole plate at 100%.

- **Excluding** needs a reason, is all-or-nothing across the selection, and
  deletes nothing — the well keeps its reading and is marked excluded.
  Restoring it also needs a reason, because undoing a judgment is a judgment.
- **Flagging** records doubt without changing any number: the well stays in
  normalization, QC and every fit, but is marked on the plate map, on the
  curve, and in the audit trail.
- **Registering a run** checks the model exists (offering near matches rather
  than just refusing), that dates are real and in order, and that the barcode
  is well-formed and not already registered.
- **Uploading an export** uses the pipeline's own parser and refuses, with a
  message, anything that would cause trouble later: not a reader export,
  truncated, empty, over 5 MB, wrong units, negative or non-numeric readings,
  an unregistered plate, or a read already loaded. Uploads can be withdrawn.
  Files go to `outputs/uploads/`, never `data/`, and are checksummed.
- **Numbers are shown as measured**: an IC50 the curve never reached shows as
  `> 10 µM`, not a number; a curve with no usable fit says "no fit", not a
  blank; anything touched by a manual edit is marked **EDITED**, including in
  CSV exports.

Without the app, add a plate by dropping its export into
`data/raw/reader_exports/` and re-running the pipeline — no preview, no undo.

**Your edits survive a rebuild.** They live in `outputs/manual_entries.jsonl`,
replayed at the start of every run — delete the database and your exclusions
come back. The database is disposable; the ledger is not. A failed rebuild
leaves the previous database untouched, and a replayed edit that no longer
makes sense raises a flag rather than crashing.

## Challenge 2 — genomics SQL

`docker compose run --rm sql` runs `sql/q1.sql`..`q4.sql` against
`data/genomics.duckdb` (read-only) → `outputs/sql/q<N>.csv`.
**`sql/README.md` is the write-up**: what each result means, the
DuckDB-vs-BigQuery differences, and the partitioning and clustering.

| Query | Rows | Answers |
|---|---|---|
| q1 | 511 | the current record per model × compound |
| q2 | 8 | KRAS G12C carriers vs their tissue's median sotorasib AUC |
| q3 | 10 | models tested, censored IC50s and median AUC per compound |
| q4 | 79 | data-quality findings from 17 rule-based checks |

That database declares no primary or foreign keys, which is where most of its
problems come from. Judgment calls are **S1–S10** in `DECISIONS.md`.

## Challenge 3 — the discordant model

Why ORG-CR-031 read sensitive to trametinib in spring and resistant in autumn.

| File | What's in it |
|---|---|
| [`memo.md`](open_problem/memo.md) | One page for Ana: the figure, each explanation for and against, what to tell the partner, what to check next |
| [`notes.md`](open_problem/notes.md) | The working, including the dead ends |
| [`prevention.md`](open_problem/prevention.md) | The prevention idea — a discordance gate at nomination |

Tables reproduce from `open_problem/analysis/` (standard library only, run on
the host): `python3 open_problem/analysis/step1_discordance.py`.

**Run R3 is Challenge 1's plate MC384-10235**, so this pipeline rebuilds it
from raw RLU and reproduces the packet's own analysis on all eight compounds —
Z′ 0.777 vs 0.78, Emax within 2.6 points, AUC within 0.011, every censoring
qualifier identical — after detecting from the control wells alone that it was
read **180° out**, which `run_history.csv` never records (**O0**).

## Figures

`docker compose run --rm --entrypoint python pipeline -m pipeline.figures`
writes to `docs/figures/` (committed, so they render on GitHub):
`dose_response_selectivity.png` (osimertinib, olaparib and sotorasib across
every line, matched genotype highlighted) and `plate_qc_10234.png` (the dried
row P, with the vehicle medians justifying its exclusion). Both render **from
the database**, so a figure cannot disagree with the table.

## Known limitations

Where a limitation changes how a number should be read, it is surfaced in the
app too, not only here.

- **Identity is self-attested.** The sidebar asks who you are and believes
  you. Real authentication is the first thing to add for more than one user.
- **One writer at a time.** The ledger has no lock; two simultaneous editors
  could interleave writes.
- **Hand exclusions follow the plate, not the read.** Right for a cracked
  well, wrong for a read artefact that a re-read fixed.
- **Uploads live in `outputs/`**, which is not version-controlled. Losing it
  loses the files; the audit trail survives and missing files are flagged.
- **You cannot override a QC verdict.** Disagreeing means editing
  `config/mappings.yaml` and re-running — auditable, not fast.
- **Rebuild is all-or-nothing.** Three seconds at 2,688 wells, which buys
  exact agreement with a clean run. At 100× the data it would not.
- **AUC is not comparable across compounds** — it integrates each compound's
  own dose range (**D20**).
- **IC50 has no confidence interval**, no goodness-of-fit statistic, and one
  optimiser start. A converged fit is reported as a fit.
- **The replicate-agreement threshold (25 pp) is chosen, not derived**, and
  does not fire on MC384-10237 (worst gap 23.6 pp), which fails on Z′ instead.
  Retuning from one batch would fit the threshold to one plate — see *Problems
  found but not fixed*. The near miss is reported rather than hidden: the
  plate's flag carries the measured gap and the gate it fell under.
- **Two reads fail QC and 11 of 48 curves are censored.** Those results are
  kept and labelled, but they are not evidence.

## Where the reasoning is written down

| File | What's in it |
|---|---|
| `DECISIONS.md` | Every judgment call — 20 data (**D1–D20**), 18 design (**A1–A18**), 10 SQL (**S1–S10**), 5 open-problem (**O0–O4**) — the evidence for each, the data problems found but not fixed, and what I'd do next |
| `open_problem/memo.md` | Challenge 3: the memo, the figure and the recommendation |
| `sql/README.md` | Challenge 2: results, dialect differences, BigQuery partitioning |
| `config/annotations.yaml` | Bench-note claims, each with its quote and the check that verifies it |
| `logs/pipeline.jsonl` | Structured log; verification checks publish the numbers their verdicts rest on, so the arithmetic can be redone |
| `AI_USAGE.md` | How AI tools were used, and where they were wrong |
