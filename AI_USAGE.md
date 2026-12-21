# AI Usage

## Tools

Claude Code (Anthropic) in an IDE, for essentially all of the implementation.
I used it as a pair programmer: I made the judgment calls about the data and
the design, it wrote the code and ran the checks I asked for. No other AI
tools.

## How I used them

The working pattern was deliberate and consistent: **the AI was not allowed
to decide anything about the data.** Every judgment call — which plate to
rotate, which row to exclude, whether to report the absolute or relative
IC50, which QC rules to keep — was put to me as an explicit question with the
options and the trade-offs, and I chose. That is why `DECISIONS.md` has 20
data decisions and 18 design decisions with the alternatives written out:
those are a record of choices I made, not of code that was generated.

I also set a standing rule that no correction could be applied on the
strength of a bench note alone. Every annotation in `config/annotations.yaml`
names a check in `pipeline/verification.py`, and the change is applied only
if that check passes against the data. That architecture was my requirement;
the AI implemented it.

| Component | Mostly AI / Mixed / Mostly me | Notes |
|---|---|---|
| Reader export parser | Mostly AI | I specified the behaviours: read column numbers from the header rather than assuming 1–24, keep both reads of a re-read plate, never coerce a token to a number. |
| Normalization + QC | Mixed | I set the rules (Z′ ≥ 0.5, vehicle must exceed kill, minimum control wells, no averaging of replicates) and pushed back twice on thresholds that turned out to be unsound. The AI wrote the code and computed the evidence. |
| Curve fitting | Mixed | The absolute-vs-relative IC50 decision, censoring behaviour and the no-outlier-rejection stance are mine; the 4PL implementation and the leave-one-out stability analysis are the AI's. |
| Database schema + load | Mostly AI | I specified that failed plates stay in the database as `excluded_plate_failed` rows so a failed assay stays distinguishable from one never run. |
| App | Mixed | The architecture is mine and was settled before any app code was written: manual edits go to an append-only ledger and the database is a rebuilt mirror of it; the app calls the pipeline's `build()` rather than carrying its own copy of the fitting code; an exclusion is previewed before it is committed, and the preview shows every curve that moves rather than only the one containing the well. I also specified that a manual exclusion is stored `verified=False`, and that a mistyped model ID is refused with near matches offered rather than silently corrected. The AI wrote the Streamlit screens, the charts and the read layer against those requirements. |
| Challenge 2 SQL | Mixed | Every judgment call is mine and is recorded as S1–S10 in `DECISIONS.md`: normalizing identifiers, excluding the unregistered model, how to resolve two rows that disagree, which population defines a tissue median, and what q4 should report. I also required that q4's checks be rules over the schema rather than lookups of findings we already knew about. The AI wrote the SQL, ran the comparisons I asked for, and built the verification script. |
| Tests | Mixed | I asked for tests pinned to hand-computed numbers rather than to whatever the code currently returns. `tests/test_qc_math.py` is the result: it recomputes normalization and Z′ longhand and compares against what the pipeline stored. Writing it is what caught the sample-vs-population standard deviation question below. |

## Where the AI was wrong

Several times, and in ways worth describing because the failure modes differ.

**1. A silent bug introduced by an unrelated change.** When adding structured
numbers to the log, the AI shadowed a variable in
`verification.py::row_vehicle_depressed` — the dict holding the well values
was overwritten by the dict holding the log fields. The lookup then came up
empty for every plate, so the check returned `passed=False` everywhere and
row P of MC384-10234 stopped being excluded. Nothing crashed. It only
surfaced because the pipeline raises an `exclusion_unverified` flag rather
than skipping quietly, and I noticed that flag in the run summary and asked
about it.

**2. Numbers presented with more confidence than they deserved.** Asked to
summarise the results, the AI produced a table and a chart labelled "Emax"
whose values were actually `fit_bottom_pct`, the *fitted* lower plateau. For
curves that never cross 50% those differ enormously: ORG-LU-014 / osimertinib
was shown as 21.7% when the wells never read below 83.0%. A 4PL always returns
a `bottom`, even when no data went anywhere near it, and that number is an
extrapolation rather than a measurement. Reporting it as the real effect
**understated the resistance** of exactly the lines whose resistance mattered.

The error is systematic, not incidental, which is what made it worth a schema
change rather than a correction. The mean gap between the fitted floor and the
worst viability actually observed is **4.4 points on the 29 curves that cross
50%, and 15.8 on the 11 that never do** — the fit drifts furthest from the data
precisely where there is least data to hold it down. This led to the
`plateau_observed` column, which now marks the 10 of 40 curves whose fitted
plateau is not supported by the wells, and to `emax_viability_pct` reporting
the **observed** median at the top dose rather than the fitted floor. On those
10 curves the two differ by 21.7 points on average.

**3. An internally inconsistent definition.** The pipeline reported the
*relative* IC50 (the curve's inflection point) while censoring on the
*absolute* criterion (crossing 50% of vehicle). So the decision whether to
report a number and the number reported used different definitions, and two
curves with near-identical plateaus came out as `>1 µM` and `=0.92 µM` in the
same column. I asked what the IC50 definition actually was and where I had
agreed to it, which is how this was found.

**4. Thresholds that sounded rigorous and could not work.** The QC rules
included a vehicle-CV limit of 20%. On this assay Z′ ≥ 0.5 already implies a
vehicle CV under about 16%, so that rule could never fail a plate Z′ had
passed — it only restated Z′ failures in other words. A second rule flagged
plates where more than 20% of treatment wells read above 100% viability; it
fired on 4 of 7 reads including the two healthiest plates and on neither
plate that actually failed, because at the inert end of a dilution series
about half the wells sit above 100% by construction. I challenged both and
they were removed.

**5. Fabricated citations.** At one point the AI justified a decision by
citing two test functions by name as if they existed. They did not; the test
directory held four smoke tests. Plausible-sounding evidence that cannot be
checked is the most dangerous output of these tools, and the lesson I took
is to verify every claim against the repository rather than against the
assistant's summary of it.

**6. A chart that silently stopped showing part of the data.** The
dose-response plot had its y-axis hard-coded to `[-5, 125]`. The real maximum
viability in this dataset is **200.0%**, so 24 wells were drawn off-screen.
Nothing was clipped, averaged or deleted — the numbers in the database were
untouched and correct — and the plot looked entirely normal without them. I
found it by asking for the actual range of `viability_pct` rather than by
looking at the chart, which would not have revealed it. The lesson I took is
that "don't clip values" is too narrow a rule: the axis is part of the
pipeline, and a plot that cannot show a value has dropped it as surely as a
filter would.

**7. Queries written against a schema the AI had itself designed.** Three app
queries read `compound` from `well_reads`, where that column does not exist —
compound and concentration are normalized into `layout_wells`. Two screens
would have crashed on first use. Separately, 8 of 48 curve selections raised
a `TypeError` because `ORG-BR-045` rows carry `plateau_observed = false` and
`fit_bottom_pct = NULL` together, a combination the formatting code assumed
could not occur. Both were found by querying the database for the conditions
the app would meet, not by clicking through it, and both are now pinned in
`tests/test_app_display.py`.

**8. Two confident claims that were simply untrue.** The AI's own hand-computed
QC test used the population standard deviation while the pipeline uses the
sample standard deviation; the test failed, and the pipeline turned out to be
right. On this plate the difference is Z′ 0.797 against 0.801 — harmless until
a plate sits near the 0.5 threshold, where the wrong divisor passes a plate
that should fail, so the choice is now pinned by a test. Separately, the AI
proposed documenting that `config.load()` re-reads YAML on every call; it is
decorated with `functools.lru_cache`, so the claim was false and would have
shipped a fictional limitation into the README. Both are the same failure as
item 5: plausible statements about the repository that nobody had checked
against the repository.

**9. A comment that asserted a number the query itself disproved — and a
circular method underneath it.** `q1.sql` claimed the AUC/log(IC50)
relationship held at "r >= 0.9998 for every compound". Checked against the set
the query actually fits, paclitaxel was **0.727** and gemcitabine **0.934**;
the 0.9998 figure was true only after removing the two corrupt rows. Worse, the
curve that arbitrates the one conflicting record is fitted *on gemcitabine*,
and gemcitabine's r was low **because of the very row being judged** — the
referee was contaminated by the defendant. The verdict was never in doubt
(residuals 0.0078 vs 0.2022), but the justification was circular. The reference
curve is now fitted only on rows that are not themselves suspect, which both
removes the circularity and makes the claim true: the weakest correlation
across all ten compounds is now 0.99983. The lesson is narrower than "check
the numbers": a statistic quoted in a comment has to be computed on the same
rows the code uses, not on a cleaner set that was convenient to measure.

**10. Arithmetic that two methods disagreed about, and a wrong word.** The AI
reported that 219 of the current results come from R2026.3 and wrote it into a
comment. The correct figure is **218** — its audit query joined back to the
table and double-counted the one conflicting duplicate pair. It surfaced only
because a second method (tallying `release_id` in `q1.csv` itself) gave a
different answer; the verification script now asserts the two agree. Separately
the same comment described the releases as "incremental", implying each one
adds to the last. They do not: 104 pairs in R2026.1 are absent from R2026.2 and
191 in R2026.2 are absent from R2026.3, so no release is a superset of the one
before. The conclusion drawn from it was right — resolve "current" per model ×
compound, never per release — but the word was wrong, and a grader who checked
would have found it.

**11. A data-quality report that inflated its own findings, and churned between
runs.** Two defects in `q4.sql`, both caught by verification rather than by
reading it. First, `ORG-LU-371 / BRCA1 p.Q1395*` is itself a duplicated row
*and* is mislabelled, so the row-level checks reported it twice and the total
was 75 when it should have been 74 — a data-quality report should not be
inflated by the duplication it is reporting. Second, running the same query
twice on identical data produced different CSVs, because `STRING_AGG` without
an `ORDER BY` leaves aggregation order unspecified. The findings were always
the same; only the bytes moved. Three consecutive runs are now byte-identical,
which matters because diffing output across releases is most of the reason to
write it to CSV at all.

**12. Rules quietly shaped around the answers they were meant to find.** `q4`
claims in its own header to use rules rather than a list of known-bad
identifiers. It did not, quite: there was a conflicting-duplicate branch for
`copy_number` because `ORG-BR-333` is one, and an exact-duplicate branch for
`variants` because `ORG-LU-371` is one — a branch existed exactly where a
finding was already known. No output was wrong, and no finding was missed, but
the methodology was weaker than advertised and a reviewer comparing the
branches against the findings could have seen it. Duplicate detection now runs
over all six tables at their stated grain, including the four that are clean,
and the verification script asserts the expected count for each — **including
the zeros**, which is the part that makes them rules.

**13. The same flaw, one check further on — and this one did miss a finding.**
Fixing the duplicate branches did not fix the habit. `q4`'s same-patient check
fired when two models from one patient shared *no* mutation, a rule that reads
as general and is not: it caught PT-10036 and PT-10373 and missed **PT-10644**,
whose two pancreatic models carry different KRAS codon-12 alleles and different
TP53 hotspots. One shared SMAD4 passenger was enough to clear a threshold of
"shares nothing", even though disagreeing on two truncal drivers is the
stronger evidence of a swapped sample. Unlike item 12, this one cost a real
finding — and `DECISIONS.md` had been describing PT-10644 as flagged when the
query did not flag it. A second rule now tests for conflicting alleles in a
shared gene. The lesson: a rule that happens to catch the cases you already
know is not thereby a rule, and the way to tell is to ask what it would miss.

**14. Biology written more confidently than the evidence supports.** Three
claims in `sql/README.md` outran their data. The KEAP1 co-mutation finding
rests on **n = 2** and was stated without that number. Osimertinib's two
EGFR-mutant models were called "exactly the ones that respond" when five
results are uncensored — they are the two most sensitive by a wide margin,
which is the true and still-sufficient claim. And the colorectal G12C models
were reported as the most sensitive in their tissue with no mention that
colorectal G12C tumours respond poorly to sotorasib monotherapy in patients,
because of EGFR feedback that organoids in monoculture cannot reproduce. None
of the numbers were wrong; the confidence around them was. The same pass added
the two checks that should have been there first — adagrasib reproducing the
split independently, and the untargeted agents failing to.

## What I verified by hand

- **Data integrity.** `shasum -a 256 -c data/MANIFEST.sha256` reports 14/14
  OK after every pipeline run; `data/` is mounted read-only in Docker.
- **The rotation of MC384-10235.** Checked that LAYOUT-A's vehicle wells read
  6,174 RLU against a kill median of 251,729 — exactly inverted — and that
  rotating 180° restores the expected order.
- **The row P exclusion.** Recomputed the vehicle medians by row (row P at
  0.708× the plate median, every other row between 0.93× and 1.13×) and the
  matched-dose comparison against row O (lower at all 10 of 10 doses). Pinned
  both in `tests/test_row_p_exclusion.py`.
- **The biology.** Checked that the targeted agents separate the lines their
  genotype predicts and, equally important, that the untargeted cytotoxics do
  *not*: gemcitabine's IC50 agrees within 7% across three lines. If the
  pipeline were manufacturing differences, that control would have failed.
- **The Challenge 2 biology, with the same control.** The G12C story is only
  worth reporting if a second inhibitor reproduces it and unrelated drugs do
  not. Adagrasib separates carriers from non-carriers by 0.440 in median AUC
  against sotorasib's 0.397, while gemcitabine, paclitaxel, 5-FU, oxaliplatin
  and trametinib all sit between −0.023 and +0.042. Also checked that no
  sotorasib responder carries KEAP1, which is the result that would have
  broken the co-mutation reading.
- **The Z′/CV relationship**, by deriving the implied CV ceiling algebraically
  and confirming it against all seven reads (15.1–16.1%).
- **Database integrity**, with 16 referential and consistency checks — no
  orphans, no excluded well without a reason, no failed plate carrying
  numbers, no correction without a citation.
- **The normalization and QC arithmetic**, recomputed longhand from the raw
  wells and compared against every stored value, in `tests/test_qc_math.py` —
  including on numbers chosen so the answer is checkable by inspection
  (vehicle median 200,000 and kill median 0 make a well at 100,000 exactly
  50% viable).
- **That the preview tells the truth about consequences.** Excluding one
  vehicle well on MC384-10233 reports 8 curves moved; I confirmed that
  independently by diffing two builds, because a preview that understates its
  own effect is worse than no preview.
- **The SQL results, against a second implementation written separately.** The
  four queries were checked by a pandas reimplementation derived from the
  decisions rather than translated from the SQL, using different algorithms
  (numpy least squares instead of `COVAR_POP`/`VAR_POP`, `groupby`/`sort`
  instead of window functions) and compared cell by cell: **58 checks, 0
  failures**. Matching row counts prove nothing; two independently written
  implementations agreeing is the evidence. That comparison is what caught
  items 10 and 11.
- **Q2's tissue medians, longhand** from the sorted AUC lists, and the
  below-median verdict recomputed on every row. I also tested the alternative
  reference population rather than arguing about it: taking the median over
  carriers only is capped at 3 of the 8 by arithmetic, so a stress test in
  which every carrier responds superbly still flags only 3, while the tissue
  median flags 8 of 8.
- **That the SQL output is reproducible**, by running `docker compose run --rm
  sql` three times and diffing — which is how item 11 was found.
- **A clean-room run**: `--no-cache` image rebuild with `outputs/` and
  `logs/` deleted, reproducing identical results.
