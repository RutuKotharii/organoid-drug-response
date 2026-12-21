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

### The log

One JSON object per line. Every line from a run carries that run's `run_id`
and `run_kind` (`pipeline`, or `app_rebuild` when the app's **Rebuild** or an
applied edit rebuilt the database), so one run's lines can be pulled out with
a single filter. Each run starts the file afresh.

- **One line per input file** (`event: input_file`): which file, what kind,
  how many lines or rows came in and how many records came out. All eight
  packet files have one, and so does every uploaded export.
- **One line per stage** (`message: stage complete`): the counts that went in
  and came out -- for example `transform` reports `wells_in` and `wells_out`
  (2,688 each), and `load` reports `rows_in` and `rows_out`, so a stage that
  silently dropped records shows up as two numbers that disagree.
- **One line per change to the data** (`event: data_correction`) with the
  rule, the reason and the citation; one per verification check with the
  numbers its verdict rests on.
- Plate, file and well are separate fields (`plate`, `file`, `well`), never
  buried in the message text, so `jq 'select(.plate == "MC384-10236")'` works.

An app **preview** computes a whole build but records nothing, so it writes a
single line (`preview computed; nothing applied`) rather than hundreds of
corrections that never happened.

`tests/test_logging_requirements.py` pins every point above.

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
| load | `database.py` | Write ten tables to DuckDB |

Before `parse`, the pipeline replays `outputs/manual_entries.jsonl` -- the
append-only record of edits made in the app -- so an analyst's exclusions,
run registrations and uploaded reader exports are reapplied on every rebuild.
Uploaded exports are read from `outputs/uploads/` alongside the packet's own in
`data/raw/reader_exports/`. See [Using the app](#using-the-app).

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
| `auc` | Trapezoid over log10(concentration), normalised to the tested range. 1.0 = no effect. **Descriptive, not a fitted quantity** -- see below |

The two IC50s coincide only when a drug kills completely. When it plateaus they
diverge sharply -- on this screen they differ by more than 15% on **27 of the
29** curves with a measurable IC50. The clearest case is ORG-CR-031 /
trametinib: its relative IC50 of **0.32 uM** reads as a potent drug, but its
Emax is **51.7%**, the curve never crosses 50% inside the tested range, and the
absolute IC50 is censored at **>1 uM**. ORG-LU-022 / trametinib shows the same
effect with a measurable value: relative 0.249 uM against absolute 0.675 uM, a
**2.7x** gap, lower plateau 46.6%. The relative IC50 rescales to the drug's own
plateau, so a compound that never kills more than half the cells gets a
flattering number. For choosing compounds that is the wrong answer, which is why
the absolute IC50 is the one reported. See **D15** in `DECISIONS.md`.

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

### AUC is descriptive, and it ranks models rather than compounds

`auc` is computed from the **observed** median viability at each tested
concentration, **not** from the fitted curve. The mainstream convention (GDSC)
integrates the 4PL instead, which makes AUC and the fit agree exactly. This
pipeline does not, for one reason: `plateau_observed` is false on **10 of 40**
curves, so for a quarter of the screen the fitted curve descends to a plateau
the wells never reached. Integrating it would fold that extrapolation into the
area. Medians rather than means, so one bad replicate cannot drag the number;
medians are clipped to [0, 100] first, which guards against noise above 100% at
the inert end of a series and biases AUC marginally **upward**. AUC is therefore
a description of the measured points, not a model parameter, and it will not
agree with the fitted curve to the last decimal.

It is also **range-dependent**: olaparib was tested to 30 uM and osimertinib to
1 uM, so AUC compares **models within one compound**, never compounds against
each other. See **D20** in `DECISIONS.md`.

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
FROM dose_response d
JOIN plate_qc q ON q.plate_barcode = split_part(d.plate_barcodes, ',', 1)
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
| `audit_log` | 0 | One row per edit made in the app (exclude, restore, flag, unflag, register, upload, withdraw); 0 until someone makes one |

Excluded wells stay in `well_reads` with `is_excluded` and `exclusion_reason`,
so any result can be recomputed with them included.

`audit_log` carries `seq`, `occurred_at`, `actor` and `actor_name`, the
`action`, the `plate_barcode` and `well` it touched (or, for an upload, the
stored file in `target`), a `batch_id` shared by wells changed in one action,
and the reason given. It is a mirror of the JSONL ledger, rebuilt from it on
every run, so the database can be deleted without losing a single edit. The
whole history of manual work answers to one query:

```sql
SELECT seq, occurred_at, actor, action, target, batch_id, reason
FROM audit_log ORDER BY seq;
```

### Five views

The base tables are normalised: a compound and its concentration are facts
about a **layout position**, not about a well read, so they are stored once
in `layout_wells` rather than copied onto all 2,688 well rows. That avoids
duplicated facts, but it puts a three-way join between a reader and the most
useful question there is. The first two views remove that cost; the other
three resolve the app's edit history to what is in force now:

| View | Row grain | Use it for |
|---|---|---|
| `well_results` | one row per well per plate read | the analysis-ready table: well, compound, concentration (always µM), raw RLU, % viability, exclusion status and the plate's QC verdict, all in one place |
| `curve_flags` | one row per curve per open flag | the full message and evidence behind the codes in `dose_response.flags` |
| `manual_exclusions_current` | one row per well currently excluded by hand | what the app's edits add up to **now**, after an exclusion that was later undone cancels out (latest event wins); `batch_id` groups wells excluded together |
| `well_flags_current` | one row per well currently flagged | wells someone doubted but kept in the calculations, with who flagged them and why; a cleared flag is in `audit_log` but not here |
| `uploads_current` | one row per uploaded reader export in use | which uploads count **now**; a withdrawn upload is in `audit_log` but not here |

```sql
SELECT compound, concentration_um, raw_rlu, viability_pct
FROM well_results
WHERE plate_barcode = 'MC384-10234' AND NOT is_excluded;
```

## Using the app

```bash
docker compose up app     # then open http://localhost:8080
```

Written for whoever ran the plates. You do not need to know SQL or touch a
file to use any of it.

**Start by putting your initials in the sidebar.** Every screen is readable
without them, but nothing will let you change anything until they are there,
because an exclusion that nobody signed is an exclusion nobody can ask about
later. A full name is optional and only makes the audit trail easier to read.

| Screen | The question it answers |
|---|---|
| **Overview** | *Did my plate work?* Every run with its QC verdict, Z', signal window and the reason for any failure. Start here. |
| **Plate view** | *What actually happened on the plate?* The 384 wells as a heatmap in their real positions. Excluded wells are outlined in red and still drawn -- you can see what was dropped and why. Flagged wells carry an amber diamond. Hover any well for its compound, dose, RLU and viability. |
| **Results** | *What did my compound do?* Pick a model and compound: the dose-response curve with every individual well plotted, and IC50, Emax and AUC beside it. |
| **Compare models** | *Does this drug hit the line it should?* One compound across every organoid line tested, so a matched genotype can be read against the unmatched ones in a single view. |
| **Data entry** | *Something was wrong with those wells, or I have a new plate.* Exclude, flag or restore wells -- one, several, or a whole row or column at once -- register a run, and upload or withdraw a reader export. |
| **Audit trail** | *Who changed what?* Every edit, in order, with who made it, when, and why, and the wells flagged right now. |

### Numbers are shown the way they were measured

The app never prints a number that looks more certain than it is.

- An IC50 the curve never reached is shown as **`> 10 µM`**, not as a number.
  A curve with no usable fit says **"no fit"**, not a blank.
- An Emax from wells that never reached a plateau is labelled as such, so a
  fitted floor is never read as a measurement.
- Anything affected by a manual edit is marked **EDITED** -- on screen, in
  the tables, and in every CSV export.
- Flags are shown as sentences ("the top dose did not reach a plateau"), not
  as codes. If you see a bare code, the catalog in `config/mappings.yaml`
  needs a line adding; that is a documentation gap, not a data problem.

### Excluding wells

**Data entry → Exclude or flag wells**, with **Exclude** chosen. Pick the plate, then the wells -- the list
shows you the compound, the dose and the current viability next to each
position, so you are choosing wells you recognise rather than coordinates. To
take out a whole row or column at once (a dried edge, a bad dispenser
channel), pick it under **Whole row** or **Whole column** and press **Add**.
Pick one reason for the lot from the list (the entries are drawn from defects
that actually occurred in this dataset) or choose *Other* and write your own.

Then **Preview effect**. This is the part that matters: before anything is
recorded, the app reruns the real pipeline and shows you **every curve that
moves**, with IC50, Emax and AUC before and after, and any QC verdict that
flips. Only then does **Apply and record** appear. Change the selection after
previewing and the preview is discarded, so what you apply is always what you
saw.

A selection is **all or nothing**. If any well in it cannot be excluded --
already excluded, say -- nothing is recorded, and the message names every
well that needs taking out. Each well is still recorded on its own line of
the audit trail, sharing a batch number, so one well of a batch can later be
restored by itself.

Preview is there because the consequence of an exclusion is usually larger than
it looks. Excluding a single vehicle well on MC384-10233 moves **eight** curves,
not one, because the vehicle median is the 100% anchor for the whole plate. An
app that applied the edit silently would have hidden that.

Nothing is deleted. The well stays in the database with its original reading;
it is marked excluded, not removed. **Restore or unflag wells → An exclusion** undoes it, and also
requires a reason -- undoing a judgment is a judgment. Wells excluded together
can be put back together: pick the batch under **Wells excluded together** and
press **Select batch**.

### Flagging a well you are unsure about

**Data entry → Exclude or flag wells**, with **Flag** chosen. For the well
that looks odd but that you are not prepared to drop -- a meniscus you did not
like, a reading you want someone else to look at. Before flagging existed,
that doubt had nowhere to go: you either excluded the well or said nothing.

A flag **changes no number**. The well stays in normalization, QC and every
fit, so the preview says exactly that rather than recomputing anything. What
changes is that the doubt is recorded and visible: an amber diamond on the
plate map, an amber ring on the point in the dose-response plot (with a note
under the curve naming the flagged wells in it), and a line in the audit
trail with who flagged it and why. The same picker, row and column shortcuts
and all-or-nothing rule apply as for exclusions; flagged wells are marked
**FLAGGED** in the list.

**Restore or unflag wells → A flag** clears it, with a reason. Flags and
exclusions are separate histories: clearing a flag never restores an
excluded well, and flagging an excluded well never hides its exclusion.

### Registering a run that is not on the run sheet

**Data entry → Register a plate run.** For a plate that was read but never written
down. The form checks what it can: the model has to exist (a near-miss offers
you the right one rather than just refusing), the date has to be a real ISO
date, the barcode has to be well-formed and not already registered. A run
registered this way is recorded as app-sourced: `plate_runs.source` reads
`app (<initials>)` instead of a run-sheet line, so it is always possible to
tell which runs were never written on the sheet.

### Adding a new reader export

**Data entry → Upload a reader export.** Register the plate first (above),
then choose the `.txt` file the reader exported and press **Preview upload**.
The app parses it with the pipeline's own parser and refuses, with a message,
anything that would cause trouble later:

- a file that is not a reader export, is cut off mid-plate, is empty, is not
  plain text, or is over 5 MB (a real export is under 10 KB);
- a plate with no Plate ID or read time, a grid not numbered 1 to 24,
  readings that are negative or not numbers (`nan`, `inf`), or readings in
  units other than RLU;
- a plate in it that is not registered -- the pipeline will not guess which
  model a plate belongs to;
- a read the database already has (same plate, same read time), the same file
  uploaded twice, or a file named like one of the original exports.

The preview then shows the new plate's QC verdict and every curve the upload
adds or changes. If a plate in the file **already has reader data**, the
preview says so: the newer read becomes the one that counts and the earlier
read is kept, marked superseded -- the same rule the pipeline already applies
to MC384-10236, which was read twice.

**An upload can be undone.** Under **Uploaded exports in use**, pick it, give a
reason and preview the withdrawal. Withdrawing stops the export counting --
for a re-read, the earlier read becomes the one that counts again -- but
deletes nothing: the file is kept and both the upload and the withdrawal stay
in the audit trail. If the plate has no other reader data, the preview warns
that its results will disappear, and that any wells you excluded by hand on it
will stop applying and raise a flag until the export is uploaded again.

Uploaded files are stored in `outputs/uploads/`, never in `data/`, which must
stay byte-identical to the packet. Each upload is recorded with the file's
SHA-256: if the file on disk is later edited or deleted, the pipeline does not
load it, flags it, and carries on with everything else.

Without the app, the same plate can be added by dropping the export into
`data/raw/reader_exports/` and running `docker compose run --rm pipeline` (or
pressing **Rebuild** in the sidebar). That route has no preview and no undo.

Every change rebuilds the whole database, which takes about three seconds. That
is why the app rebuilds rather than patching the database in place: every
number on screen comes from the same code path as a clean run, so the app and
the pipeline cannot drift apart.

### Your edits survive a rebuild

Edits are written to `outputs/manual_entries.jsonl`, an append-only ledger, and
replayed at the start of every pipeline run. Delete `outputs/organoid.duckdb`
entirely and rebuild: your exclusions come back. The database is disposable;
the ledger is not. `tests/test_manual_edits.py` enforces this.

### If something goes wrong

Before **Apply** records anything, the app does a practice run of the edit
against scratch copies of the ledger and the database. If any part fails, it
says what went wrong and records nothing. Whatever the reason, an edit that
would break a rebuild never reaches the ledger, so it cannot break the
rebuilds after it either.

The database is rebuilt into a separate file and swapped in only when it is
complete, so a rebuild that fails leaves the previous database, and every
result in it, exactly as it was. A screen that fails shows the error and
leaves the rest of the app working. `tests/test_rebuild_failures.py` holds
all of this, including 20 malformed exports that must each be refused with a
message or go all the way through.

If a replayed edit no longer makes sense -- the well it names is gone, or the
pipeline has since excluded it for a reason of its own -- the pipeline does not
crash and does not silently drop it. It raises a flag, says so in the run
summary, and continues.

## Challenge 2: the genomics SQL

`docker compose run --rm sql` runs `sql/q1.sql` .. `q4.sql` against
`data/genomics.duckdb` (read-only) and writes `outputs/sql/q<N>.csv`.
**`sql/README.md` is the write-up**: what each result means, the
DuckDB-vs-BigQuery differences, and how the tables would be partitioned and
clustered in BigQuery.

| Query | Rows | Answers |
|---|---|---|
| q1 | 511 | the current record per model x compound |
| q2 | 8 | KRAS G12C carriers vs their tissue's median sotorasib AUC |
| q3 | 10 | models tested, censored IC50s and median AUC per compound |
| q4 | 79 | data-quality findings from 17 rule-based checks |

That database declares no primary or foreign keys, so every relationship is
implied by column names alone -- which is where most of its problems come
from. The judgment calls are **S1-S10** in `DECISIONS.md`; the headline ones
are that lower-cased model IDs carry some models' newest data, that one model
has results but no registry entry, and that two rows in one release disagree.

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

## Known limitations

Things that are genuinely not handled. Where a limitation would change how a
number should be read, it is also surfaced in the app rather than only here.

**The identity is self-attested, not authenticated.** The sidebar asks who you
are and believes you. This makes the audit trail an honest record of a
cooperative lab, not evidence against a hostile one. Real authentication is
the first thing to add before more than one person uses it.

**One writer at a time.** The ledger is appended by a single Streamlit process
with no lock. Two people editing at once could interleave writes. Fixing this
properly means a file lock or moving the ledger into a database that has one.

**Hand exclusions follow the plate, not the read.** A well excluded on one read
of a plate is excluded on every read of it, including a re-read uploaded
later. That is right for a physical defect (a cracked well is still cracked)
and wrong for a read artefact, which a re-read may have fixed. Today the
scientist has to restore the well after uploading the re-read.

**Uploads live in `outputs/`.** That folder is not in version control and is
not backed up by anything in this repo. Losing it loses the uploaded files;
the audit trail survives in the ledger, and the pipeline flags every upload
whose file is missing rather than failing.

**You cannot annotate without excluding.** If a well looks odd but you are not
prepared to drop it, there is nowhere to say so. That is the gap I would close
first -- it is exactly the case where a scientist's doubt currently goes
unrecorded, which is the thing the rest of this design is built to prevent.

**You cannot override a QC verdict.** A plate that fails is failed. A human who
disagrees with the Z' threshold has to argue with `config/mappings.yaml` and
rerun, which is auditable but not fast.

**The flag catalog is a fixed list.** `config/mappings.yaml` maps flag codes to
plain sentences. A code the pipeline emits but the catalog does not know falls
back to the raw code -- readable, but not the plain-English the rest of the app
promises. New flags need a line adding there.

**Rebuild is all-or-nothing.** Every edit reruns the whole pipeline. At 2,688
wells that takes about three seconds and buys exact agreement between the app
and a clean run, which is the right trade here. At a hundred times the data it
would not be, and incremental recomputation would have to replace it.

**AUC is not comparable across compounds.** It integrates the observed medians
over each compound's own dose range, so it ranks models within one compound and
nothing more. Comparing two compounds by AUC compares their dilution series as
much as their potency. See **D20** in `DECISIONS.md`.

**IC50 has no confidence interval.** The 4PL reports a point estimate from a
single-start fit. There is no uncertainty on it, no goodness-of-fit statistic
published alongside it, and no multi-start check that the optimiser found the
global minimum. A converged fit is reported as a fit.

**Two plates fail QC, and 11 of 48 curves are censored.** Those results are
kept and labelled, not deleted -- but they are not evidence. The censored
curves report a bounded IC50 (`> 10 µM`) rather than a number.

**The replicate-agreement threshold is a judgment.** 25% maximum gap between
replicate rows is a chosen number, not a derived one, and it is recorded as a
diagnostic rather than used to exclude anything. See **D17**.

## Where the reasoning is written down

- `DECISIONS.md` -- every judgment call, the evidence for it, and the ones I
  got wrong first
- `config/annotations.yaml` -- bench-note claims, each with its quote and the
  check that verifies it
- `logs/pipeline.jsonl` -- structured log (see **The log** above);
  verification checks publish the numbers their verdicts rest on, so the
  arithmetic can be redone
- `sql/README.md` -- the Challenge 2 queries: results, dialect differences,
  and BigQuery partitioning
- `AI_USAGE.md` -- how AI tools were used
