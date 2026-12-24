# AI Usage

## Tools

| Tool | What I used it for |
|---|---|
| **Claude Code** (Anthropic), in an IDE | Essentially all of the implementation, and the structure around it: module layout, the app's screens, the test suite, QC-rule versioning |
| **Perplexity** | Literature and background — what trametinib and sotorasib target, what an activating MAP2K1 mutation implies for a MEK inhibitor, how Z′ and CTG assays behave |
| **Phylo** | Breaking a problem into an ordered series of steps before starting, and generating options to react to |

No others. I made the judgment calls about the data and the design; they wrote
the code, found the background and ran the checks I asked for.

**About 6–8 hours**, against the 6 the brief suggests. The core — pipeline, QC,
fitting, the DuckDB load, the four required app outputs, the tests — was
finished and passing before any stretch item started; upload/withdraw,
multi-well edits, well flagging and the cross-model view came after, in that
order, and would have been cut in reverse.

## How I used them

**Good for speed, coverage and structure.** The AI wrote most of the code
against a specification I set, which is the only reason a pipeline, an app, a
test suite, four SQL queries and a written investigation all fit in the time.
It was also useful on things that are structural rather than scientific: how to
lay out the app's screens, how to pin a test to a hand-computed number instead
of to whatever the code currently returns, how to version the QC rules so a
stored verdict traces to the rule that produced it (**D17**).

**Not good for deciding anything.** Left to itself the model *will* pick an
option, justify it fluently and move on — and the justification arrives at the
same confidence whether it is sound or invented. So every judgment call was
mine, stated before the code was written. `DECISIONS.md` records 20 data, 18
design, 10 SQL and 5 open-problem decisions with the alternatives spelled out.

**The clearest case is the IC50.** The pipeline reported the *relative* IC50 —
the curve's own inflection point — while censoring on the *absolute* criterion
of crossing 50% of vehicle. Nobody had decided that; the two definitions had
simply been used in different places. On ORG-CR-031 / trametinib the relative
value is **0.318 µM**, which reads as a potent drug, while the observed Emax is
**51.7%**, the curve never crosses 50%, and the absolute IC50 is censored at
**>1 µM**. The two part company by more than 1.15× on **27 of the 29**
measurable curves. I found it by asking what the IC50 definition actually was
and where I had agreed to it. The absolute IC50 is now the reported number,
never extrapolated (**D15**); the censoring rule follows from it (**D18**).

**It overstates by default, and it does not think like a scientist.** This was
the consistent failure, not an occasional one — a *fitted* plateau reported as
the observed Emax (item 1), a correlation quoted at "r ≥ 0.9998 for every
compound" when paclitaxel is **0.727** on the rows the query actually fits, and
a conflicting gemcitabine row arbitrated by a curve fitted *on gemcitabine*,
the referee contaminated by the defendant (item 5). None of that is a coding
mistake; it is reasoning that stops at the first plausible answer.

**A standing rule that came out of it:** no correction is applied on a bench
note alone. Every annotation in `config/annotations.yaml` names a check in
`pipeline/verification.py`, and the change applies only if that check passes
against the data. My requirement; the AI implemented it.

**Challenge 2 — the SQL was written for me, the cleaning was not.** The
database declares no keys, so every relationship is implied by column names. I
decided how to resolve that: normalise identifiers before any join (**S1**),
exclude the model with results but no registry entry (**S2**), arbitrate two
conflicting rows against a curve fitted only on unsuspect rows (**S4**), define
a tissue median over all models of the tissue rather than carriers only
(**S6**). I also required q4's checks be rules over the schema rather than
lookups of findings we already knew — and had to enforce that twice (items 6
and 7).

**Challenge 3 — I used it to order the evidence, not to read it.** I asked for
the timeline across four files laid out in sequence so nothing was missed. The
decision it forced was mine: whether R1, the spring run at **Z′ 0.36**, counts.
It passed the rule in force then (v1.2, Z′ ≥ 0.3), fails the rule now (v1.4,
Z′ ≥ 0.5), and disagrees with R2 in *both* directions. The AI's first pass
pooled both spring runs for **≥68×**; dropping R1 gives **≥16.5×** — pooling
made the finding look stronger by leaning on the plate we trust least (items
9–12).

| Component | Mostly AI / Mixed / Mostly me | Notes |
|---|---|---|
| Reader export parser | Mostly AI | I specified the behaviours: column numbers read from the header, not assumed 1–24; both reads of a re-read plate kept; no token ever coerced to a number. |
| Normalization + QC | Mixed | I set the rules (Z′ ≥ 0.5, vehicle must exceed kill, minimum control wells, no averaging of replicates) and removed two thresholds that could not work. |
| Curve fitting | Mixed | Absolute-vs-relative IC50, censoring and the no-outlier-rejection stance are mine; the 4PL and leave-one-out code are the AI's. |
| Database schema + load | Mostly AI | I specified that failed plates stay as `excluded_plate_failed` rows, so a failed assay stays distinguishable from one never run. |
| App | Mixed | Architecture mine, settled before any app code: append-only ledger, database as a rebuilt mirror of it, the app calling the pipeline's `build()` rather than its own fitting code, every edit previewed before it commits (**A1–A18**). The AI wrote the Streamlit screens against that. |
| Challenge 2 SQL | Mixed | Every judgment call mine (**S1–S10**); the AI wrote the SQL and ran the comparisons I asked for. |
| Challenge 3 | Mixed | The frame and every elimination mine (**O0–O4**): causes enumerated before any was preferred, then eliminated against the internal-control rule. The AI ran the arithmetic and wrote the nine scripts in `open_problem/analysis/`. |
| Tests | Mixed | I asked for tests pinned to hand-computed numbers. `tests/test_qc_math.py` recomputes normalization and Z′ longhand against what the pipeline stored. |

## Where the AI was wrong

**1. A fitted number reported as a measured one.** A table and chart labelled
"Emax" carried `fit_bottom_pct`, the *fitted* lower plateau. ORG-LU-014 /
osimertinib showed 21.7% when the observed median at the top dose was 83.0%. A
4PL always returns a `bottom`, even where no data went near it. Reporting it
**understated resistance in exactly the lines whose resistance mattered**, and
systematically: the mean gap between fitted floor and observed Emax is **4.2
points on the 29 curves that cross 50%, and 15.8 on the 11 that never do** —
the fit drifts furthest where there is least data to hold it down. Hence the
`plateau_observed` column (10 of 40 curves fail it) and `emax_viability_pct`
reporting the observed median instead. On those 10 the two differ by 21.7
points.

**2. Thresholds that sounded rigorous and could not fire.** A vehicle-CV limit
of 20%: on this assay Z′ ≥ 0.5 already implies a vehicle CV under about 16%
(measured cap 15.1–16.1% across all seven reads), so it could never fail a
plate Z′ had passed. And a rule flagging plates with >20% of treatment wells
above 100% viability: it fired on 4 of 7 reads **including the two healthiest**
(Z′ 0.797 and 0.812) and on **neither plate that actually failed**, because at
the inert end of a dilution series about half the wells sit above 100% by
construction. Both removed.

**3. Confident claims about the repository that nobody had checked against the
repository.** It justified a decision by citing two test functions by name;
they did not exist. Its hand-computed QC test used the population standard
deviation where the pipeline uses the sample one — the test failed and the
pipeline was right (Z′ 0.801 vs 0.797, harmless until a plate sits near the 0.5
threshold, so the choice is now pinned by a test). Plausible evidence that
cannot be checked is the most dangerous output of these tools.

**4. A chart that silently stopped showing part of the data.** The
dose-response plot's y-axis was hard-coded to `[-5, 125]`. The real maximum
viability here is **200.0%**, so **24 wells** were drawn off-screen. Nothing was
clipped or deleted — the database was correct and the plot looked normal
without them. I found it by asking for the range of `viability_pct`, not by
looking at the chart. The axis is part of the pipeline: a plot that cannot show
a value has dropped it as surely as a filter would.

**5. A number the query itself disproved, and a circular method under it.**
`q1.sql` claimed the AUC/log(IC50) relationship held at "r >= 0.9998 for every
compound". On the rows the query actually fits, paclitaxel is **0.727** and
gemcitabine **0.934**; 0.9998 was true only after the two corrupt rows were
removed. Worse, the curve arbitrating the one conflicting record was fitted *on
gemcitabine*, and gemcitabine's r was low **because of the very row being
judged**. The verdict was never in doubt (residuals 0.0078 vs 0.2022), but the
justification was circular. The reference curve is now fitted only on unsuspect
rows, which removes the circularity and makes the claim true (weakest r across
ten compounds: 0.99983). A statistic quoted in a comment has to be computed on
the same rows the code uses.

**6. A rule shaped around the answer it was meant to find.** `q4` claims in its
header to use rules rather than a list of known-bad identifiers. It did not,
quite: a conflicting-duplicate branch existed for `copy_number` because
`ORG-BR-333` is one, and an exact-duplicate branch for `variants` because
`ORG-LU-371` is one — a branch exactly where a finding was already known. And
because `ORG-LU-371 / BRCA1 p.Q1395*` is *both* a duplicate and mislabelled, it
was counted twice, inflating the very total it belonged in. Duplicate detection
now runs over all six tables at their stated grain, including the four that
come back clean.

**7. The same flaw one check further on — and this one did miss a finding.**
`q4`'s same-patient check fired when two models from one patient shared *no*
mutation: general-sounding, and not. It caught PT-10036 and PT-10373 and missed
**PT-10644**, whose two pancreatic models carry different KRAS codon-12 alleles
(G12C+G12R vs G12V) and different TP53 hotspots (Y220C vs R273H). One shared
SMAD4 passenger cleared a threshold of "shares nothing", though disagreeing on
two truncal drivers is the stronger evidence of a swapped sample. Unlike item
6, this cost a real finding — and `DECISIONS.md` had been calling PT-10644
flagged when the query did not flag it. A second rule now tests for conflicting
alleles in a shared gene. **A rule that happens to catch the cases you already
know is not thereby a rule; the way to tell is to ask what it would miss.**

**8. Biology stated past its evidence.** The KEAP1 co-mutation finding rests on
**n = 2** and was written without that number. Osimertinib's two EGFR-mutant
models were called "exactly the ones that respond" when five results are
uncensored — they are the two most sensitive by a wide margin, which is the
true and sufficient claim. And the colorectal G12C models were reported as the
most sensitive in their tissue with no mention that colorectal G12C tumours
respond poorly to sotorasib monotherapy in patients, through EGFR feedback that
organoids in monoculture cannot reproduce. None of the numbers were wrong; the
confidence around them was.

**9. Anchoring on the first plausible suspect.** The plate reader's PMT was
replaced mid-programme and the post-repair reference plate reads 0.61× the old
baseline, which the AI led with for several turns. It cannot be the cause:
viability is a within-plate ratio, so a uniform detector change cancels. What settled it was reconciling the raw RLU
rather than describing it — 2.0× seeding × 0.61× detector predicts **1.220
against 1.1912 observed, a 2.4% error**. The trap underneath: raw RLU *rose*
19% between screens, which looks like it exonerates the reader for entirely the
wrong reason — seeding had doubled.

**10. A mechanism built on a single sequencing read.** It drafted ARID1A
p.Q1306fs as the resistance mechanism — a frameshift in a tumour suppressor,
appearing only at the later passage. It rests on **one alt read at 40× depth**.
The draft gave the VAF (0.025) without the depth, which is exactly what makes
such a call look like a real subclone. NOTCH1 p.A465T (3 reads at 150×) is the
same shape. **O3** records the rule.

**11. A recommendation contradicting its own evidence, one message later.**
Asked which frozen vial to thaw, it chose P15 — having just established that
rack 2's labels were smudged and never checked against an identity test. P15 is
in rack 2; P4 is in rack 3. The memo now names the rack for that reason.

**12. A baseline that made the finding look stronger than it is.** The first
pass pooled both spring runs as a geometric mean for **≥68×**, and ≥281×
against the 4 nM plate alone. R1 fails current QC and disagrees with R2 in
*both* directions, so pooling inflates the headline on the plate we trust
least. The defensible figure is **≥16.5×**. The superseded scripts are kept and
labelled rather than deleted, because they are the working.

## What I verified by hand

Most of it was biology, and the method was the same each time: go back to the
document where the claim was made and test it against the data.

- **The bench notes and lab messages.** Not taken on trust: every annotation in
  `config/annotations.yaml` is gated on a check in `pipeline/verification.py`
  and is applied only if that check passes. The claim the whole Challenge 3
  discordance rests on is JK's message of 19 Mar — *"trametinib came out
  beautifully, IC50 ~4 nM! Z′ was a bit low on that plate (0.36) but it
  passes."* It traces to R1, which passed the rule in force then and fails the
  rule now; its co-run sibling R2 puts the same compound at **60.6 nM**. The
  headline was one noisy plate, not the spring baseline.
- **Whether 2×VAF is a carrier fraction at all.** Doubling VAF to get the
  fraction of cells carrying a mutation assumes the locus is heterozygous and
  diploid. Challenge 2 has the copy-number table to test that, and it fails
  often: **32 of the 112 variants with a copy-number call sit in a gene that is
  gained or lost in that same model**. ORG-PA-782 carries TP53 p.R175H at VAF
  0.769 in a gene at **one copy** — doubling it claims 154% of cells. The
  Challenge 3 packet has no copy-number column at all, so for MAP2K1 p.Q56P
  (VAF 0.04 → 0.28, depths 550× and 571×) the 8% → 56% conversion is an
  assumption I could not check. The memo says so rather than reporting it as a
  measurement.
- **The negative controls, in both directions.** A genotype split is only real
  if a second drug against the same target reproduces it and unrelated drugs do
  not. Adagrasib reproduces the G12C split at **+0.440** median AUC against
  sotorasib's **+0.397**, while the other eight compounds sit between
  **−0.044 and +0.042**; gemcitabine's IC50 spans just **7.1%** across three
  lines (0.0379–0.0406 µM). If the pipeline were manufacturing differences,
  those controls would have failed. I also checked that no sotorasib responder
  carries KEAP1 — the result that would have broken the co-mutation reading.
- **The normalization and QC arithmetic, longhand** from the raw wells against
  every stored value (`tests/test_qc_math.py`), including on numbers chosen so
  the answer is checkable by inspection: vehicle median 200,000 and kill median
  0 make a well at 100,000 exactly 50% viable.
- **Every number in the Challenge 3 memo, re-derived from the CSVs** — Z′, the
  spring IC50, both Emax figures, the VAF move, the four co-plated
  fold-changes, the germline match, the thaw count and the rack assignments.
  All sixteen agree. `open_problem/make_figure.py` reads the CSVs and prints
  its derivation, so nothing is typed into the plotting code.
- **The SQL, against a second implementation** — `sql/crosscheck.py`, which
  re-derives all four queries in pandas from the decisions rather than by
  translating the SQL: numpy least squares instead of `COVAR_POP`/`VAR_POP`,
  `groupby`/`sort` instead of window functions, set algebra instead of
  anti-joins. Compared cell by cell: **100 checks, 0 failures**. Matching row
  counts prove nothing; two independent implementations agreeing is the
  evidence. It earned its keep on the first run — against `q4` it disagreed
  once, and `q4` was right: my non-canonical-identifier check swept only
  `drug_response` and missed `org-pa-128` in `variants`. A rule has to run
  everywhere the column exists, which is the same lesson as item 7.
