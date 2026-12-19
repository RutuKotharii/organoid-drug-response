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
options and the trade-offs, and I chose. That is why `DECISIONS.md` has 19
data decisions with the alternatives written out: those are a record of
choices I made, not of code that was generated.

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
| App | Mostly AI | Built against requirements I set. |
| Tests | Mixed | I asked for tests pinned to hand-computed numbers rather than to whatever the code currently returns. |
| SQL | Mostly AI | Reviewed by me for portability. |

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
was shown as 21.8% when the wells never read below 83.0%. The conclusion
happened to survive, but the figures were fitted extrapolations presented as
measurements. This led to the `plateau_observed` column, which now marks the
10 of 40 curves where the fitted plateau is not supported by data.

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
- **The Z′/CV relationship**, by deriving the implied CV ceiling algebraically
  and confirming it against all seven reads (15.1–16.1%).
- **Database integrity**, with 16 referential and consistency checks — no
  orphans, no excluded well without a reason, no failed plate carrying
  numbers, no correction without a citation.
- **A clean-room run**: `--no-cache` image rebuild with `outputs/` and
  `logs/` deleted, reproducing identical results.
