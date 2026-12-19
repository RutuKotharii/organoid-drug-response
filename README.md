# Organoid drug-response screen

A pipeline that turns raw 384-well CTG plate-reader exports into a curated
DuckDB database, plus a web app for data entry, well exclusion and review.

Everything runs in Docker. `data/` is mounted read-only and is never written
to; `shasum -a 256 -c data/MANIFEST.sha256` reports 14/14 OK after any run.

## Running it

```bash
docker compose build
docker compose run --rm pipeline     # raw files -> outputs/organoid.duckdb
docker compose run --rm tests        # the test suite
docker compose up app                # the web app on http://localhost:8080
docker compose run --rm sql          # the Challenge 2 queries
```

Outputs land in `outputs/`, structured logs in `logs/pipeline.jsonl`.

## How the pipeline is organised

```
parse  ->  transform  ->  QC  ->  fit  ->  load
```

| Stage | Module | What it does |
|---|---|---|
| parse | `parse_reader`, `parse_layouts`, `parse_run_sheet`, `parse_registry` | Read the four input formats; canonicalize identifiers and units |
| transform | `transform.py` | Apply verified corrections, exclude wells, normalize to % viability |
| QC | `qc.py` | Score each read; PASS / FAIL with a reason |
| fit | `fit.py` | 4PL dose-response per model x compound |
| load | `database.py` | Write nine tables to DuckDB |

### A bench note is a claim, not an instruction

Lab notes in `config/annotations.yaml` name a check in `pipeline/verification.py`
via `verified_by`. The correction is applied **only if that check passes against
the data**. A note the data refutes is refused and raises a flag; a defect the
data shows but nobody wrote down is still caught, because the checks run
regardless. A claim nobody can check from the data -- a pending mycoplasma test
-- carries no `verified_by` and becomes a flag requiring human confirmation.

Every correction is stored with its citation (the quote) and its verification
(the numbers), so nothing in the database is unexplained.

## Reading the results

### IC50: two different numbers, and which one this reports

`dose_response` stores both. **They are not interchangeable.**

| Column | Meaning |
|---|---|
| **`ic50_um`** | **ABSOLUTE IC50** -- the concentration where the fitted curve crosses **50% of vehicle viability**. This is the reported IC50. |
| `ic50_qualifier` | `=`, `>`, `<`, or `undetermined`. **Only `=` means `ic50_um` is a measurement.** |
| `ic50_relative_um` | RELATIVE IC50 -- the curve's inflection point, halfway between its own plateaus. **Do not rank compounds on this.** |
| `fit_top_pct` | Upper plateau: fitted viability at LOW dose (~100%) |
| `fit_bottom_pct` | Lower plateau at HIGH dose. **Only meaningful when `plateau_observed` is true** |
| `plateau_observed` | Did the wells actually reach that plateau? **False = `fit_bottom_pct` is extrapolation** |
| `hill_slope` | Curve steepness (bounded at 5; see `fit_note` for a pinned parameter) |
| `outlier_wells` | Replicate wells far from their dose group -- flagged, **kept in the fit** |
| `ic50_stability_ratio` | Fold-change in IC50 if the most deviant well were dropped. ~1.0 = robust |
| `emax_viability_pct` | Observed median viability at the top dose |
| `auc` | Trapezoid over log10(concentration), normalised to the tested range. 1.0 = no effect. |

The two IC50s coincide only when a drug kills completely. When it plateaus they
diverge sharply -- on this screen they differ by more than 15% on **28 of 40**
curves, and by **11x** for ORG-LU-022 / trametinib (relative 0.25 uM, absolute
2.82 uM, plateau 46.6%). The relative IC50 rescales to the drug's own plateau,
so a compound that never kills more than half the cells gets a flattering
number. For choosing compounds that is the wrong answer, which is why the
absolute IC50 is the one reported. See **D15** in `DECISIONS.md`.

**A fitted plateau is not always a measurement either.** A 4PL always
returns a `bottom`, whether or not the experiment went far enough to see
one. ORG-LU-014 / osimertinib fits a plateau of 21.7% from wells that never
read below 83.0%. Across the screen the observed Emax sits within 4.4 pp of
the fitted plateau on curves that crossed 50%, and 15.8 pp away (worst 61.2)
on curves that did not. **10 of 40 curves carry `plateau_observed = false`**;
for those, read `emax_viability_pct` (observed) and ignore `fit_bottom_pct`.

**Censored rows are not measurements.** When the fitted curve does not cross
50% inside the tested range, reporting a number would mean extrapolating past
the data. Those rows get `ic50_qualifier` of `>` or `<`, `fit_status =
'censored'`, and `ic50_um` holds the **range bound**, not an estimate. 11 of 48
curves are censored. Always filter on `ic50_qualifier = '='` before computing
statistics over IC50s.

### Failed plates are recorded, not deleted

A plate that fails QC contributes nothing to any curve, but its wells and its
`plate_qc` row are kept with the FAIL verdict and reason, and `dose_response`
still carries a row per model x compound with `fit_status =
'excluded_plate_failed'` and NULL IC50/Emax/AUC.

This is deliberate: writing no row would make a **failed** assay look identical
to one that was **never run**.

```sql
-- exactly what needs re-screening, and why
SELECT d.model_id, d.compound, q.qc_reasons
FROM dose_response d JOIN plate_qc q ON q.plate_barcode = d.plate_barcodes[1]
WHERE d.fit_status = 'excluded_plate_failed';
```

A plate that is **flagged but passing** is the opposite case: it does feed
curves, and the flag travels on every one of its result rows (`flags` column).

### Replicates are not averaged

Every usable well enters the curve fit as its own observation. A concentration
with four good replicates genuinely carries more weight than one where three
wells were excluded. Collapsing to a mean first would hide the spread from the
optimiser and let one outlier move the curve as much as a whole group.

Replicate wells far from their dose group **are flagged** (`outlier_wells`,
24 curves) but are **never removed**. With 2-4 replicates, any rejection rule
estimates its scale from the same handful of points it is testing, which is
circular and discards real data.

Instead the pipeline publishes how much it would have mattered.
`ic50_stability_ratio` refits each curve without its single most deviant well:
across the 29 curves with a measurable IC50 the median shift is **1.009x** and
the worst is **1.050x**. No reported IC50 depends on any one well, and that is
a stated number rather than an assurance.

## QC rules

A read passes if all of these hold:

| Rule | Threshold |
|---|---|
| Z' factor | >= 0.5 |
| Vehicle median above kill median | required |
| Usable control wells per side | >= 3 |
| Replicate-row agreement | gap <= 25% |
| Inert-dose anchor drift | <= 15 points from 100% |
| Cell-free background (LAYOUT-B) | <= 0.5x the kill mean |

Thresholds live in `config/mappings.yaml` under `qc:` and are versioned
(`rule_version`), so a verdict can be traced to the rules that produced it.

Two rules that look reasonable were **removed** after being checked against the
data: a vehicle-CV gate (provably unreachable -- Z' >= 0.5 already implies
vehicle CV <= ~16% on this assay) and a "wells above 100%" gate (fired on 4 of
7 reads including the two healthiest plates, and on neither that failed). Both
numbers are still recorded as diagnostics. See **D17** in `DECISIONS.md`.

## Database

| Table | Rows | Contents |
|---|---|---|
| `models` | 8 | Organoid lines from the registry |
| `plate_runs` | 7 | One row per plate run on the run sheet |
| `layout_wells` | 768 | Both plate layouts, well by well |
| `plate_reads` | 7 | Reader sessions, with instrument metadata |
| `well_reads` | 2688 | Every well, including excluded ones, never deleted |
| `plate_qc` | 7 | Per-read QC verdict, metrics and reasons |
| `dose_response` | 48 | Fitted curves per model x compound |
| `corrections` | 51 | Every change made, with citation and verification |
| `flags` | 4 | Open caveats, including those needing human confirmation |

Excluded wells stay in `well_reads` with `is_excluded` and `exclusion_reason`,
so any result can be recomputed with them included.

### Two views

The base tables are normalised: a compound and its concentration are facts
about a **layout position**, not about a well read, so they are stored once
in `layout_wells` rather than copied onto all 2,688 well rows. That avoids
duplicated facts, but it puts a three-way join between a reader and the most
useful question there is. Two views remove that cost:

| View | Row grain | Use it for |
|---|---|---|
| `well_results` | one row per well per plate read | the analysis-ready table: well, compound, concentration (always µM), raw RLU, % viability, exclusion status and the plate's QC verdict, all in one place |
| `curve_flags` | one row per curve per open flag | the full message and evidence behind the codes in `dose_response.flags` |

```sql
SELECT compound, concentration_um, raw_rlu, viability_pct
FROM well_results
WHERE plate_barcode = 'MC384-10234' AND NOT is_excluded;
```

## Figures

`docker compose run --rm --entrypoint python pipeline -m pipeline.figures`
writes to `docs/figures/` (committed, so they render on GitHub without
running the pipeline):

| File | What it shows |
|---|---|
| `dose_response_selectivity.png` | Osimertinib, olaparib and sotorasib across every line tested. Points are individual wells; curves are the stored 4PL fits. The matched genotype is highlighted in each panel. |
| `plate_qc_10234.png` | MC384-10234 as the reader saw it, with the excluded row outlined, beside the vehicle-only medians that justify the exclusion. |

Both are rendered **from the database**, not from values held in code, so a
figure cannot disagree with the table a reader queries.

## Where the reasoning is written down

- `DECISIONS.md` -- every judgment call, the evidence for it, and the ones I
  got wrong first
- `config/annotations.yaml` -- bench-note claims, each with its quote and the
  check that verifies it
- `logs/pipeline.jsonl` -- structured log; verification checks publish the
  numbers their verdicts rest on, so the arithmetic can be redone
- `AI_USAGE.md` -- how AI tools were used
