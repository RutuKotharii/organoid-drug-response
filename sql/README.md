# Challenge 2: Genomics + Drug Response SQL

```bash
docker compose run --rm sql      # writes outputs/sql/q1.csv .. q4.csv
```

Four queries against `data/genomics.duckdb`, opened read-only so the packet
stays byte-identical. Output is deterministic: three consecutive runs produce
byte-identical CSVs.

| File | Rows | Answers |
|---|---|---|
| `q1.sql` | 511 | the current record for each model × compound |
| `q2.sql` | 8 | KRAS G12C carriers and their sotorasib response |
| `q3.sql` | 10 | per-compound summary |
| `q4.sql` | 79 | data-quality findings, 17 rule-based checks |

Exploration that produced the findings:
`docker compose run --rm sql python exploration/explore_genomics.py`.

**Checked against a second implementation.** `sql/crosscheck.py` re-derives all
four answers in pandas from the decisions below rather than by translating the
SQL — numpy least squares in place of `COVAR_POP`/`VAR_POP`, `groupby`/`sort`
in place of window functions, set algebra in place of anti-joins — and compares
cell by cell. Matching row counts prove nothing; two implementations written
by different routes agreeing is the evidence.

```bash
docker compose run --rm --entrypoint python pipeline sql/crosscheck.py
# 100 checks, 0 failures - the SQL and this reimplementation agree
```

---

## The shared cleaning chain

`q1`, `q2` and `q3` each open with the same ~40-line chain, repeated rather
than factored out so every file runs standalone and pastes straight into a
BigQuery console. **In production this would be one materialised
`drug_response_current` table rebuilt on each release**, which is also what
makes q2 and q3 cheap (see partitioning, below).

1. `UPPER(TRIM(model_id))` — folds the lower-cased IDs onto their registered model.
2. `SELECT DISTINCT` — collapses byte-identical duplicate rows.
3. Inner join to `models` — only registered models count.
4. Reference curve → arbitrate rows that disagree within one release.
5. Rank by `released_at DESC` — keep the newest record per model × compound.
6. Null any impossible value that survives into a current record.

**Why "current" is resolved per pair and never per release.** Releases are
partial, overlapping refreshes, not cumulative snapshots: of the pairs in
R2026.1, 104 are absent from R2026.2, and of those in R2026.2, 191 are absent
from R2026.3. No release is a superset of the one before.

| Release | Pairs published | Still current |
|---|---|---|
| R2026.1 | 195 | 102 |
| R2026.2 | 303 | 191 |[^1]
| R2026.3 | 218 | 218 |

[^1]: Counted over registered models, which is the basis every query uses.
    R2026.2 published 305 pairs in total; the extra two belong to `ORG-LU-999`,
    which has no row in `models`.

So **57% of "current" results predate the latest release.** `q3`'s summary
necessarily mixes vintages; `q4` records this split as three `info` rows so the
caveat travels with the data.

### The reference curve, and its limits

Within a compound, AUC is near-deterministic in `ln(IC50)`. The chain fits that
line per compound and uses it once: to decide which of two rows that disagree
within a release is self-consistent.

It is fitted **only on rows that are not themselves suspect** — valid AUC, not
part of a conflicting duplicate — so the arbitrator cannot be swayed by the
record it is judging. On that reference set the weakest correlation across the
ten compounds is **r = 0.99983**. Fitted on everything instead, gemcitabine's
r would be 0.934, dragged down by the very row being arbitrated; that
circularity is the reason for the screen.

This matters for exactly one record in this database (see q4 below). It is a
tie-break, not a model of the biology, and it is never used to impute a value.
The screen tightens the margin but does not change the call: fitted on
everything, the residuals are 0.0078 against 0.2022; fitted on the screened
set, 0.0003 against 0.2103. Both pick 0.356, so the arbitration does not
depend on this choice.

---

## Q1 — Current results

**Result:** 511 model × compound pairs. There are 513 distinct pairs in the
table; the other two belong to `ORG-LU-999`, which is not in `models`.

**Interpretation:** this is the "what do we currently believe about each model
and compound" table the other queries build on. The naive version of this query
returns 521 rows, because `ORG-CR-207` and `org-cr-207` look like two models —
and the lower-cased spelling carries *all eight* of that model's newest
records, so the naive answer also reports stale June data for it.

**DuckDB vs BigQuery:** nothing to change. `QUALIFY` works in both. Ordering is
by `released_at`, never `release_id`, because as a string `'R2026.10' <
'R2026.2'` — a trap this data does not yet contain but a tenth release would.
`COVAR_POP`/`VAR_POP` are used rather than DuckDB's `REGR_SLOPE`, which
BigQuery lacks.

**Partition and cluster:** partitioning does not help this query *as written*.
Finding the latest record per pair requires reading every release, so there is
no partition to prune. Clustering `drug_response` by `(model_id, compound)`
helps modestly — BigQuery's documented wins are filter pruning and aggregation,
and this query filters nothing, so the benefit is only a smaller shuffle for
the `PARTITION BY model_id, compound` window.

The real optimisation is to stop recomputing this: materialise the result as
`drug_response_current` on each release, and let q2 and q3 read that instead.
That changes the question rather than removing it — maintaining the
materialised table incrementally reads only the newest release, so
`WHERE released_at = @release` wants pruning on release, which either a
`DATE(released_at)` partition or a clustering key led by `release_id` will
give. Which to choose is not a size decision at any scale this schema
plausibly reaches; see *If the data were three orders of magnitude larger*.

---

## Q2 — KRAS G12C and sotorasib

**Result:** 8 models carry KRAS G12C at VAF ≥ 0.10. **Six have a sotorasib AUC
below their tissue median.**

| Model | Tissue | VAF | AUC | Tissue median | Below |
|---|---|---|---|---|---|
| ORG-CR-512 | Colorectal | 0.380 | 0.408 | 0.841 | ✅ |
| ORG-CR-202 | Colorectal | 0.428 | 0.410 | 0.841 | ✅ |
| ORG-LU-430 | Lung | 0.535 | 0.447 | 0.875 | ✅ |
| ORG-LU-640 | Lung | 0.327 | 0.466 | 0.875 | ✅ |
| ORG-LU-585 | Lung | 0.523 | 0.491 | 0.875 | ✅ |
| ORG-PA-128 | Pancreas | 0.301 | 0.398 | 0.846 | ✅ |
| ORG-LU-863 | Lung | 0.516 | 0.912 | 0.875 | ❌ |
| ORG-LU-552 | Lung | 0.309 | 0.990 | 0.875 | ❌ |

**Interpretation:** the genotype predicts the phenotype. Lower AUC means more
sensitive, and the six responders sit at roughly half their tissue's median,
which is what a covalent G12C inhibitor should do.

**Two checks that would have falsified this, and don't.** Adagrasib is a
different molecule against the same target, so it should reproduce the split
independently — it does, slightly more strongly. The untargeted agents should
*not* separate carriers at all; if they did, the signal would be a property of
the cohort rather than of KRAS. They don't:

All ten compounds, not a selection — a control is only a control if nothing
is dropped from it:

| Compound | Carriers | Non-carriers | Separation |
|---|---|---|---|
| adagrasib | 0.404 | 0.844 | **+0.440** |
| sotorasib | 0.457 | 0.854 | **+0.397** |
| trametinib | 0.522 | 0.564 | +0.042 |
| alpelisib | 0.713 | 0.748 | +0.035 |
| paclitaxel | 0.530 | 0.553 | +0.023 |
| osimertinib | 0.851 | 0.865 | +0.014 |
| gemcitabine | 0.444 | 0.452 | +0.008 |
| 5-fluorouracil | 0.643 | 0.620 | −0.023 |
| oxaliplatin | 0.617 | 0.594 | −0.023 |
| olaparib | 0.825 | 0.781 | −0.044 |

Medians of current AUC; positive separation means carriers are **more**
sensitive. 6–8 carriers and 40–47 non-carriers per compound. The two G12C
inhibitors separate by ~0.4; the other eight all fall within ±0.044, which is
the noise floor this cohort can resolve.

**The two carriers that do *not* respond both carry KEAP1 p.G333C** — a
co-mutation reported to predict poor response to G12C inhibitors in NSCLC. Six
models in the cohort carry KEAP1; only these two are also G12C carriers, and
no responder carries it. The direction is right and the association is clean,
but **n = 2**: this is hypothesis-generating, not a finding. It is the line
worth taking to the bench, not the line worth acting on.

**The colorectal result does not match the clinic.** `ORG-CR-512` (0.408) and
`ORG-CR-202` (0.410) are the two most sensitive colorectal models here, but
colorectal G12C tumours respond poorly to sotorasib monotherapy in patients —
EGFR feedback reactivates the pathway, which is why trials pair it with
cetuximab. Organoids in monoculture have no such feedback. Read this table as
target engagement, not as predicted clinical benefit.

Two models are excluded, both deliberately. `ORG-LU-631` carries G12C at VAF
0.061, below the threshold, consistent with a small subclone. Note that its
AUC of 0.720 *is* below the lung median of 0.875 — the 0.10 cutoff is what
makes this answer six models rather than seven, so it is a real choice and not
a formality. `ORG-LU-999` has the most sensitive sotorasib result in the
database (AUC 0.380) but no registry entry, so it has no tissue to be compared
against; it is reported in q4 instead.

**A naive query finds only four of the six.** It misses `ORG-LU-430`, whose
G12C is spelled `p.Gly12Cys` on one row and `G12C` on another, and
`ORG-PA-128`, whose variants are filed under `org-pa-128`.

**Why the median is taken over all models of the tissue.** The question asks
for "the median sotorasib AUC for their tissue", and the reference needs to be
something other than the group under test. Taking it over carriers only is
self-referential: with 1–5 carriers per tissue, **at most 3 of the 8 could ever
fall below their own median**, whatever the drug does. Under that definition
ORG-PA-128 is the sole pancreatic carrier, so it *is* its own median, and the
most sensitive pancreatic model in the dataset would be reported as a
non-responder. As a sensitivity check, computing the median over **non-carriers
only** — a reference with no contamination at all — shifts each tissue median
by ≤ 0.0025 and returns **the same six models**.

**DuckDB vs BigQuery:** `median(auc)` is the one real incompatibility in this
submission. BigQuery has no `MEDIAN`; use
`PERCENTILE_CONT(auc, 0.5) OVER (PARTITION BY tissue)` or
`APPROX_QUANTILES(auc, 2)[OFFSET(1)]`. There is no spelling that runs in both —
DuckDB rejects BigQuery's syntax, and BigQuery has no `WITHIN GROUP`. Matching
the three G12C spellings uses `UPPER(REPLACE(protein_change, 'p.', '')) IN
(...)` rather than a regex, specifically so that `REGEXP_MATCHES` vs
`REGEXP_CONTAINS` never arises.

**Partition and cluster:** cluster `variants` by `(gene, model_id)` — this
query filters hard on `gene = 'KRAS'`, and that is the only predicate that
removes most of the table. There is no date column worth partitioning on.
`models` is 60 rows: a dimension table, left alone. For the drug side, read
`drug_response_current` and filter `compound = 'sotorasib'` — served by the
`compound` clustering proposed in Q3, **not** by Q1's `(model_id, compound)`.
BigQuery clustering is prefix-ordered: a key of `(model_id, compound)` prunes
on `model_id`, or on `model_id` *and* `compound` together, but a predicate on
`compound` alone prunes nothing. Which column goes first is the whole
decision, and it is why the history table and the current table want
different keys.

---

## Q3 — Compound summary

| Compound | Models | Censored IC50 | Median AUC |
|---|---|---|---|
| 5-fluorouracil | 52 | 0 | 0.6210 |
| adagrasib | 52 | 40 | 0.8350 |
| alpelisib | 54 | 19 | 0.7475 |
| gemcitabine | 52 | 0 | 0.4500 |
| olaparib | 52 | 28 | 0.7905 |
| osimertinib | 49 | 44 | 0.8640 |
| oxaliplatin | 51 | 0 | 0.5960 |
| paclitaxel | 50 | 0 | 0.5445 |
| sotorasib | 52 | 42 | 0.8500 |
| trametinib | 47 | 0 | 0.5600 |

**Interpretation:** the cytotoxics behave like cytotoxics — gemcitabine
(0.4500) and paclitaxel (0.5445) are broadly active with nothing censored,
because they kill most cells at some dose. The targeted agents are mostly
censored, which is the expected shape: only the matching genotype responds.
Osimertinib is censored in 44 of 49 models because this cohort contains just
two EGFR-mutant models — and those two are the two most sensitive by a wide
margin: `ORG-CR-491` (exon 19 deletion) at 0.463 and `ORG-BR-809` (L858R) at
0.466, against 0.734–0.762 for the three other uncensored models.

**Median AUC, not median IC50, is deliberate.** A censored IC50 is a floor (the
top tested dose: 10 µM, 30 for olaparib, 1 for osimertinib), not a measurement,
so it cannot be averaged. 248 of 722 rows carry such a placeholder. AUC is
measured on every curve.

**"Every model counts once"** required all three cleaning steps. Counting rows
across releases gives sotorasib 58 "censored" against 52 models tested;
`ORG-CR-207` would be counted twice; and the duplicate rows would double-weight
two models in the median.

**DuckDB vs BigQuery:** `median()` as in Q2. The censored count uses
`COUNT(DISTINCT CASE WHEN ic50_censored THEN model_id END)` rather than
`COUNT_IF` — DuckDB spells it `count_if` and BigQuery `COUNTIF`, and the
`CASE` form both runs everywhere and counts models rather than rows.

**Partition and cluster:** this query reads the whole current table and
aggregates by compound, so pruning cannot help. Cluster
`drug_response_current` by `compound`: BigQuery's clustering co-locates each
compound's blocks, which is what a `GROUP BY compound` over a wide table
benefits from.

---

## Q4 — Data quality

**Result:** 79 findings from 17 rule-based checks.

| Tier | Rows | Meaning |
|---|---|---|
| `breaks` | 30 | distorts q1–q3 if left uncorrected |
| `error` | 31 | an objective defect q1–q3 happen not to read |
| `review` | 15 | biologically odd; needs a human, not necessarily a defect |
| `info` | 3 | context a reader of q1–q3 needs; not a defect |

`handled_in_queries` marks which findings q1–q3 already correct (30 rows) and
which are only reported (49). The latter are the lab's worklist.

**The headline findings:**

- **`org-cr-207`** holds every record of that model's latest release, and
  **`org-pa-128`** holds that model's KRAS G12C. Both are case typos.
- **`ORG-LU-999`** has two drug results and no registry entry.
- **`ORG-LU-348` / gemcitabine / R2026.3** has two rows with the **same IC50**
  (0.01834) but AUC 0.356 vs 0.566. The reference curve predicts 0.3557 for
  that IC50; the candidates sit 0.0003 and 0.2103 away, and the model's own
  history (0.310 → 0.289) agrees. 0.356 is kept.
- **`ORG-LU-537` / oxaliplatin** is current with IC50 = −0.5 µM. The field is
  nulled; its AUC of 0.562 is valid and retained.
- **`ORG-BR-333` / ERBB2** is stored as both 15/AMP and 2/NEUTRAL — which
  decides that breast model's HER2 status. Not read by q1–q3, so reported only.
- **`ORG-LU-430` / KRAS G12C** is recorded twice with VAF 0.344 *and* 0.535.
- **`PT-10644`** has two pancreatic models that disagree on both truncal
  drivers: KRAS G12C+G12R vs G12V, TP53 Y220C vs R273H. In PDAC neither can
  differ between two tumours of one patient, so this is the strongest
  sample-swap signal in the database. It is caught by
  `same_patient_conflicting_allele` and **not** by the zero-shared-mutation
  check, because the pair does share SMAD4 D351H — which is why both rules
  exist. Two further pairs share no mutation at all; the detail column names
  each pair's diagnoses, because `PT-10036`'s two models are adenocarcinoma
  and squamous — where two independent primaries is an ordinary explanation,
  not a defect.
- Eight release groups carry results **released before the model was
  established**.
- Eighteen `variant_class` labels contradict their own HGVS notation, in three
  patterns: `*` stop codons filed as frameshift, `fs` filed as nonsense, and
  plain missense filed as nonsense (`STK11 p.D194Y`).

**Duplicate detection runs over every table at its stated grain** —
`drug_response`, `variants`, `models`, `copy_number`, `expression`,
`patients` — including the four where this database is clean. Checking the
zeros is the point: it is what makes these rules rather than a lookup of known
answers. `models` earns its place because a duplicate `model_id` would silently
fan out every join in q1–q3.

**DuckDB vs BigQuery:** `CAST(x AS VARCHAR)` becomes `CAST(x AS STRING)`. Every
`STRING_AGG` carries an `ORDER BY`; without one the aggregation order is
unspecified and the CSV differs between runs on identical data (this actually
happened before it was fixed). Row-identity comparison uses
`COUNT(DISTINCT col) = 1` per column rather than DuckDB's `to_json(t)`, whose
BigQuery equivalent is `TO_JSON_STRING(t)`.

**Partition and cluster:** a data-quality sweep deliberately scans everything,
so neither helps. If this became a scheduled job it should run against one
release at a time — `WHERE released_at = @release`, pruned by a
`DATE(released_at)` partition or a `release_id`-led clustering key — so the
cost stays flat as history accumulates rather than growing with every
release. This is the one query whose cost grows without bound if it is left
unbounded, which makes it the strongest operational argument for partitioning
even though the partitions would be far below the documented size guidance.

---

## Partitioning and clustering: the honest version first

**At this scale, do neither.** `drug_response` is 722 rows and the whole
database is 1.8 MiB. BigQuery bills a 10 MB minimum per table referenced, and
its documentation gives two thresholds that both sit far above this data:
clustering is said to benefit unpartitioned tables **larger than 64 MB**, with
the gain on anything smaller called negligible, and partitioning is advised
against when partitions would hold **less than ~10 GB**, because many small
partitions add metadata that slows queries. (Those are the docs' own labels;
BigQuery defines its size units as binary, 1 GiB = 2³⁰ bytes, so they are read
as 64 MiB and 10 GiB below.) At 1.8 MiB this database is more than 30× below
the lower of the two. Partitioning it would add overhead and save nothing
measurable.

Those two thresholds imply when each design starts paying. Sizing a
`drug_response` row by BigQuery's rules — `STRING` is 2 bytes plus its UTF-8
length, `FLOAT64`/`TIMESTAMP` 8, `BOOL` 1 — and measuring the strings from the
real columns gives **58.2 logical bytes**, so the whole table is 41 KiB. On
that width 64 MiB is **~1.15 M rows** and 10 GiB per partition is **~184 M
rows per release**. Clustering therefore becomes worthwhile in the low
millions — a few thousand models across many more compounds and releases —
while partitioning by release does not earn its metadata until history is two
orders of magnitude larger again. The two designs are not a package, and the
clustering one arrives first by a wide margin.

Every size here is **logical** (uncompressed) and in binary units, which is
BigQuery's own convention: it bills on-demand queries on logical bytes
whatever the storage model, and measures in GiB = 2³⁰ bytes. Physical storage
is columnar-compressed and smaller, which lowers the storage bill but not the
query bill, so it does not move any threshold above.

The single highest-value change is not a partition or a cluster at all: it is
**materialising `drug_response_current`**, because Q1's "latest per pair" is
the one operation that must touch all history and the one that every other
query depends on.

### If the data were three orders of magnitude larger

Two scenarios, with each table's width measured from the real columns:

| | models | compounds | releases | `drug_response` | `expression` | `copy_number` |
|---|---|---|---|---|---|---|
| **Biobank** (~5 yr) | 2,000 | 300 | 20 | 12 M / 666 MiB | 40 M / 0.99 GiB | 40 M / 1.3 GiB |
| **Platform** | 10,000 | 1,000 | 40 | 400 M / 21.7 GiB | 200 M / 5.0 GiB | 200 M / 6.4 GiB |

Row widths measured the same way: `drug_response` 58.2 bytes, `copy_number`
34.6, `expression` 26.6. (`expression` and `copy_number` assume the 20-gene
panel becomes transcriptome- and genome-wide — a 1,000× widening, and the
reason they overtake `drug_response` in the nearer scenario despite far fewer
models.)

**Clustering crosses its threshold early and everything crosses it.** Even
the biobank case puts every large table well past 64 MiB, so the keys proposed
per query above — `(model_id, compound)` on history, `compound` on the
current table, `(gene, model_id)` on `variants` and `expression` — are what
actually carry the workload at scale.

**Partitioning by release does not cross its threshold in either scenario.** A
single platform-scale release is 10 M rows ≈ 555 MiB, still 18× under the 10 GiB
guidance; you would need ~184 M rows in one release — roughly 184,000 models
against 1,000 compounds — before size alone justified it. For this schema that
never arrives.

**So the case for partitioning becomes operational, not size-driven, and I
would still probably take it.** The 10 GB guidance exists to prevent metadata
overhead from *many* small partitions; quarterly releases give tens, not
thousands, so that rationale barely bites. What partitioning buys instead is
refresh and retention: rebuilding `drug_response_current` can replace one
partition rather than `MERGE` across 400 M rows, and expiry can drop old
releases without a rewrite. Clustering `release_id` first would prune as well
and cost no partition management — the two are close, and the deciding factor
is how the refresh job is written, not how big the table is. That is a
different answer from "partition because it is large," and the honest one.

---

## Known limitations

- **The BigQuery notes are reasoned, not executed.** Every DuckDB claim here
  was run; there is no BigQuery instance in this container, so the dialect
  equivalents and the partition/cluster designs come from the documented
  semantics rather than from a measured query plan. They should be treated as
  a design argument to review, not as a tested result.
- **`median()` is not portable.** Two of four queries need a one-function edit
  to run on BigQuery. Documented above rather than worked around, because every
  portable alternative is materially less readable.
- **The three-letter amino-acid map covers Gly and Cys only.** It folds
  `p.Gly12Cys` onto `G12C`, which is the only such spelling in this data. A
  future `p.Ala146Thr` would not fold onto `A146T`, and q2 would miss it. The
  `nonstandard_hgvs` check would still flag the spelling, so it would be
  visible — but q4 reporting it is not the same as q2 counting it.
- **Censored rows cannot be checked by the reference curve.** Their IC50 is a
  cap, so a wrong-but-plausible AUC among the 248 censored rows would be
  invisible to every check here.
- **"No variant rows" is ambiguous.** Ten registered models have none, and
  nothing in the schema distinguishes "sequenced, nothing found" from "never
  sequenced". q2 treats them as non-carriers, which is the only option
  available but is not the same as knowing.
- **A value that is wrong but plausible survives everything.** A VAF of 0.40
  that should be 0.04 passes every range, grain and consistency check in q4.
