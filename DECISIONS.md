# Decision Log

Judgment calls about the data and the design, recorded as I made them.

Findings came from `exploration/explore_data.py`, a read-only script comparing
what the data shows against what the paperwork claims — **54 findings**
(17 ERROR, 24 WARN, 13 INFO). Reproduce with
`docker compose run --rm pipeline python exploration/explore_data.py`.

Every entry names the module implementing it and where a scientist can check
it.

## At a glance

Twenty data decisions and eighteen design decisions, plus ten for the SQL
(**S1–S10**) and five for the open problem (**O0–O4**). The one-line version
of the data decisions:

| # | Decision | Verified by |
|---|---|---|
| **D1** | MC384-10235 was read 180° out; detect from the data and rotate | controls inverted: vehicle 6,174 vs kill 251,729 |
| **D2** | MC384-10236 was read twice; keep the warm re-read, mark the cold one superseded | 19.4 °C read is 39% dimmer plate-wide |
| **D3** | `ORG-OV-091` does not exist; correct to `ORG-OV-019` | registry + bench note + BRCA1/olaparib response |
| **D4** | Date conventions are mixed *within* one file; resolve each row separately | instrument timestamps, which no human typed |
| **D5** | Canonicalize every identifier; refuse what will not resolve | 11 format violations; refusing is what caught D3 |
| **D6** | Normalize to µM, mapping **both** Unicode mu characters | U+00B5 and U+03BC both present |
| **D7** | Explicit compound alias table, no prefix matching | `PTX` shares no prefix with `Paclitaxel` |
| **D8** | Read dilution direction per layout; never assume | the two layouts run in opposite directions |
| **D9** | `OVRFLW` and `-` mean different things; neither becomes zero | overflow means *no* killing — zero would invert it |
| **D10** | Exclude row P of MC384-10234; keep row O | row P's own vehicle wells at 0.708× plate median |
| **D11** | MC384-10239 was never read; load as `discarded` | no reader data exists for it |
| **D12** | Bench notes enter as hand-written annotations, each gated on a check | a note is a claim, not an instruction |
| **D13** | A layout revision binds only plates treated after its date | change-log rows are not in date order |
| **D14** | Failed plates stay in the database with NULL metrics | else "failed" looks like "never run" |
| **D15** | IC50 means the **absolute** IC50, never extrapolated | the two definitions differ on 27 of the 29 measurable curves |
| **D16** | Cell-free wells are a QC check, not a background subtraction | subtraction cancels exactly in two-point normalization |
| **D17** | Removed two QC rules that could not work | one was unreachable; one fired on the healthiest plates |
| **D18** | Censor from the curve's values; label extrapolated plateaus | a pinned parameter censored a curve that crossed 50% |
| **D19** | Insert by column name, never positionally | names matched, order did not — values were misaligned |
| **D20** | AUC integrates observed medians; it ranks models, not compounds | range-normalised: olaparib to 30 µM vs osimertinib to 1 µM |

**S1–S10** cover Challenge 2's SQL: identifier normalization, which models
count, how duplicate and conflicting records are resolved, which population
defines a tissue median, portability to BigQuery, and reproducible output.
They are listed in their own section below.

**O0–O4** cover Challenge 3's discordant model: that its autumn run R3 is the
same plate as Challenge 1's MC384-10235 and so validates this pipeline against
the packet's own numbers, which spring run is a usable baseline, how censored
IC50s are handled, why two low-depth variant calls are ignored, and where the
evidence stops short of proving a mechanism. They are listed in their own
section below; the working is in `open_problem/notes.md`.

Design decisions **A1–A5** cover the stack, the read-only data mount, parsing
the layouts twice and cross-checking, JSON Lines logging, and the explicit
4PL fit. **A6–A12** cover the app: the ledger that outlives the database,
preview-before-commit, validation shared with the pipeline, honest rendering,
and where grid sizes and reason catalogs live. **A13–A15** cover excluding
many wells at once, uploading and withdrawing reader exports, and rehearsing
an edit before recording it. **A16** adds flagging a well without excluding
it, **A17** what the log records and why a preview writes one line, and
**A18** why a note-driven flag runs its check but is not gated on it.

---

## Data decisions

### D1: Plate MC384-10235 was read in the wrong orientation

- **What I observed:** `bench_notes.md` (Fri 11/6, JK): *"10235 went into the
  reader rotated (A1 at the back-right corner) — only noticed after the read."*
  The data confirms it independently. LAYOUT-A puts vehicle (DMSO) in columns
  1–2 and staurosporine in 23–24, but on this plate the median vehicle well
  reads **6,174 RLU** against a kill-control median of **251,729 RLU** — the
  controls are exactly inverted. The dose gradient agrees: signal bottoms out
  at columns 10–12 and 20–22, which under a 180° flip map onto columns 13–15
  and 3–5, precisely where LAYOUT-A's two high-dose blocks begin.
- **Options I considered:** (a) drop the plate; (b) trust the bench note and
  rotate; (c) infer orientation from the data alone and rotate.
- **What I chose and why:** (c), with the bench note as corroboration. The
  pipeline detects inverted controls on its own and applies the 180° transform
  `(row, col) -> (P-row, 25-col)`. Deriving it from the data means the check
  still works on a future plate whose rotation nobody wrote down. Dropping the
  plate would discard the only ORG-CR-031 run in the batch.
- **Why it must be fixed:** uncorrected, every well on this plate is assigned
  the wrong compound and the wrong concentration.
- **Where it's handled:** `pipeline/verification.py::controls_inverted` (the check),
  `pipeline/transform.py::detect_rotation` (the 180 transform).
- **How a scientist can see it:** a `corrections` row for the plate, plus the
  orientation flag shown on the plate's QC panel in the app.

### D2: Plate MC384-10236 was read twice; only the second read is valid

- **What I observed:** the plate appears in both `LS9_20261107_1015.txt` (read
  10:17:05, chamber **19.4 °C**, median signal **96,084**) and
  `LS9_20261107_1048.txt` (read 10:50:14, chamber **23.6 °C**, median signal
  **157,267**). `bench_notes.md` (Sat 11/7, RS) explains: *"Realised I put
  10236 in before the 10-min room-temp equilibration, so I re-read it about 30
  min later."* Every other plate in the batch read between 23.2 and 24.1 °C.
- **Options I considered:** (a) keep both and average; (b) keep the first;
  (c) keep the re-read and mark the first superseded.
- **What I chose and why:** (c). Luminescence is temperature-dependent, and
  the cold read is ~39% dimmer across the whole plate — a known instrument
  artifact, not a property of the sample. Averaging a bad read with a good one
  just moves the error. Keeping both would silently double-count the plate.
- **Where it's handled:** `pipeline/verification.py::colder_read_is_dimmer`,
  `pipeline/transform.py::choose_reads`; the superseded read is loaded and
  flagged, never deleted.
- **How a scientist can see it:** both reads appear in the database with the
  cold one marked superseded and the reason recorded.

### D3: Run-sheet model ID `ORG-OV-091` does not exist

- **What I observed:** `run_sheet.csv` line 7 gives `ORG-OV-091` for plate
  MC384-10238. No such model is in `model_registry.csv`; `ORG-OV-019` is.
  `bench_notes.md` (3 Nov, EH): *"10238 is the OV-019 line — I think the ID on
  the run sheet is wrong, please double-check."*
- **Options I considered:** (a) reject the plate as unidentifiable; (b) correct
  to ORG-OV-019 on the strength of the note; (c) correct only if independent
  evidence agrees.
- **What I chose and why:** (c), and the independent evidence does agree.
  ORG-OV-019 is a BRCA1 high-grade serous line, and on this plate the olaparib
  rows fall to roughly 25% viability at the top dose — the response a
  BRCA1-mutant model should give to a PARP inhibitor. Digit transposition
  (019 → 091) explains the typo. Three sources concur, so the correction is
  made rather than the plate discarded.
- **Where it's handled:** `pipeline/parse_run_sheet.py`, gated on
  `verification.py::model_absent_from_registry`.
- **How a scientist can see it:** a `corrections` row recording the old value,
  the new value, and all three supporting sources.

### D4: Slashed dates are ambiguous, and the two conventions are mixed

- **What I observed:** `run_sheet.csv` uses three date formats. Line 2 is ISO.
  Line 3 reads `11/2/2026`, `11/3/2026`, `11/6/2026`. Lines 4 and 7 read
  `02/11/2026`, `03/11/2026`, `06/11/2026` and `03/11/2026`, `04/11/2026`,
  `07/11/2026`. Every slashed value is a valid date under **both** readings, so
  nine fields are genuinely ambiguous.
- **Options I considered:** (a) assume one convention for the file; (b) assume
  the locale; (c) resolve each row against an independent timestamp.
- **What I chose and why:** (c). Each reader export carries its own read
  timestamp, which no human typed. Line 3's `11/6/2026` matches the instrument
  only as **month/day**; lines 4 and 7 match only as **day/month**. The two
  conventions really are mixed within one file, so assuming a single convention
  would have silently mis-dated three runs.
- **Where it's handled:** `pipeline/parse_run_sheet.py::_resolve_date`.
- **How a scientist can see it:** a `corrections` row per resolved date naming
  the instrument timestamp used as the tiebreaker.

### D5: Identifiers deviate from the canonical format on almost every row

- **What I observed:** 11 format violations across `run_sheet.csv`. Barcodes:
  `mc384-10234` (case), `MC384 10235` (space), `MC38410236` (no separator),
  `MC384-10237 ` (trailing space). Models: `org_lu_22` (underscores and
  unpadded), `ORG-CR-31` (unpadded), `ORGPA007` (no separators). Layouts: `A`,
  `Layout A`, `B`, `layout b`.
- **Options I considered:** (a) accept the raw strings and join on them;
  (b) a hand-written lookup of every observed spelling; (c) a rule-based
  canonicalizer that normalises shape and refuses anything it cannot resolve.
- **What I chose and why:** canonicalize all three to the formats in
  `docs/data_guide.md` — strip non-alphanumerics, upper-case, zero-pad the
  numeric suffix to three digits, re-insert separators. Each canonicalization
  is logged. Where the result is not in the registry the row is **not**
  silently accepted (that is what caught D3).
- **Where it's handled:** `pipeline/config.py` (`canonical_model`,
  `canonical_plate`, `canonical_layout`).
- **How a scientist can see it:** one `corrections` row per canonicalization,
  each naming the source file and line.

### D6: Concentration units are inconsistent, including two different "micro" characters

- **What I observed:** `plate_layouts.xlsx` uses four unit spellings in LAYOUT-A
  alone: `nM`, `uM`, `µM` (U+00B5 MICRO SIGN) and `μM` (U+03BC GREEK SMALL
  LETTER MU, on the olaparib row). The two mu characters are visually identical
  but are different code points.
- **Why it matters:** a plain `== "µM"` comparison silently misses the olaparib
  row, which would then be dropped or mis-scaled by a factor of 1,000.
- **Options I considered:** (a) compare unit strings directly; (b) strip
  all non-ascii and hope; (c) map both mu code points explicitly and refuse
  unknown units.
- **What I chose and why:** normalize every concentration to **micromolar
  (µM)**, mapping both mu code points to ASCII `u` before comparison, and fail
  loudly on any unit the converter does not recognise rather than defaulting.
- **Where it's handled:** `pipeline/config.py::to_micromolar`.
- **How a scientist can see it:** `tests/test_canonicalization.py` covers both
  mu code points and asserts an unknown unit raises.

### D7: The same compound appears under several names

- **What I observed:** `Trametinb` (misspelled, LAYOUT-A row A), `Gemcitabine `
  (trailing space), `osimertinib` (lower-case while every other entry is
  capitalized), and `5-FU` in LAYOUT-A versus `5-Fluorouracil` in LAYOUT-B for
  the same drug. Trametinib and olaparib appear in both layouts.
- **Options I considered:** (a) fuzzy/prefix matching; (b) lower-case and
  strip punctuation only; (c) an explicit alias table that raises on anything
  unknown. Prefix matching fails outright here: `PTX` shares no prefix with
  `Paclitaxel`.
- **What I chose and why:** an explicit alias table mapping every observed
  spelling, plus the three-letter plate-map codes, onto one canonical name.
  Unknown spellings raise rather than pass through, so a new typo is caught
  instead of creating a phantom compound. Without this, `5-FU` and
  `5-Fluorouracil` become two compounds and their results never combine.
- **Where it's handled:** `pipeline/config.py::canonical_compound`, table in
  `config/mappings.yaml`.
- **How a scientist can see it:** `layout_wells.compound` holds one canonical
  name per drug; an unmapped spelling stops the run.

### D8: The two layouts run their dilution series in opposite directions

- **What I observed:** LAYOUT-A's notes say *"Highest concentration in the
  FIRST column of each block (col 3 and col 13), then stepping down."*
  LAYOUT-B's say *"LOWEST concentration in the first column of each block (col
  2 and col 14); concentration increases left to right."* Both are confirmed by
  the data: on MC384-10233 column 3 reads 83,748 against 236,602 at column 12,
  while on MC384-10238 column 11 reads 40,984 against 153,534 at column 2.
  Separately, **palbociclib uses a 1:2 dilution while every other LAYOUT-B
  compound uses 1:3**.
- **Options I considered:** (a) assume high-dose-first for both layouts;
  (b) read the direction from each sheet's prose; (c) read it from the prose
  AND verify against where the signal actually falls.
- **Why it matters:** this is the most dangerous trap in the dataset. Assuming
  one direction produces curves that still look plausible but have the
  concentration axis reversed, so every LAYOUT-B IC50 would be wrong without
  anything obviously breaking. A hardcoded dilution ratio would likewise
  corrupt only palbociclib.
- **What I chose and why:** read direction and dilution factor per compound
  from the sheet; never assume. The pipeline additionally verifies that signal
  falls at the end of the block it believes is the top dose, and flags the
  plate when it does not (this is what caught D1).
- **Where it's handled:** `pipeline/parse_layouts.py` (`_read_direction`,
  `_parse_dilution`), cross-checked against the visual plate map.
- **How a scientist can see it:** `layout_wells` stores the concentration per
  well, so the direction is visible in the table itself.

### D9: The reader writes two different non-numeric tokens, meaning different things

- **What I observed:** `OVRFLW` at MC384-10233 wells **F17 and F18**, and `-`
  at MC384-10238 well **K7**.
- **Options I considered:** (a) coerce both to zero; (b) drop both wells
  silently; (c) keep both as typed tokens with `raw_rlu` NULL and distinct
  recorded reasons.
- **What I chose and why:** treat them differently, because they mean different
  things. `OVRFLW` means signal exceeded the detector range, which is real
  information: the well was at least as bright as the maximum, i.e. essentially
  no killing. `-` is a measurement failure carrying no information. Both are
  excluded from curve fitting, both get a `corrections` row, but the recorded
  reason differs. Neither is coerced to zero — treating an overflow as zero
  would invert its meaning entirely.
- **Where it's handled:** `pipeline/parse_reader.py`, tokens defined in
  `config/mappings.yaml`.
- **How a scientist can see it:** `well_reads.token` keeps the literal token
  and `raw_rlu` stays NULL; `tests/test_reader_parsing.py` asserts neither
  token is ever coerced to a number.

### D10: Row P of MC384-10234 is a plate artifact; row O of the same plate is real biology

- **What I observed:** row P's median is **111,452** against a plate median of
  207,236 (54%). Critically its own **vehicle** wells read 157,764 against a
  plate vehicle median of 222,903 (71%). Row O is also low (165,054, 80%) but
  its vehicle wells are normal. `bench_notes.md` (Mon 11/2, JK): *"Row P of
  10234 looked dry when I checked at 5pm, the plate was on the bottom shelf
  right next to the fan."*
- **Options I considered:** (a) exclude the whole plate; (b) exclude rows O
  and P together; (c) exclude row P only; (d) keep everything and flag.
- **What I chose and why:** exclude row P, keep row O. The discriminator is
  that **a drug cannot dim the vehicle control wells**: if a row's own DMSO
  wells are depressed, the cause is physical. Row O is the osimertinib pair and
  ORG-LU-022 is an EGFR L858R line, so a strong response there is exactly what
  the biology predicts. Excluding both rows would throw away a true result;
  excluding neither would report a dried row as drug response.
- **Three further checks against the data:**
  1. *Unique to row P.* Every other row's vehicle median is 0.93x-1.13x the
     plate median; row P is **0.708x**, against a 0.80 threshold. Not marginal.
  2. *Matched doses.* Rows O and P are replicate osimertinib rows. Row P reads
     lower at **all 10 of 10** doses (mean 23.0 pp, worst 42.8 pp). A
     one-sided deficit at every dose is an artifact signature, not scatter —
     and it is proportional (small at the floor, large at low dose), which is
     what fewer live cells and less ATP look like.
  3. *It tightens QC.* Vehicle CV 11.0% -> 8.2%, Z' 0.654 -> 0.742.
- **The anchor argument is the weakest of the four.** The dried wells shift
  the 100% anchor only 227,480 -> 222,903, a **2.0%** bias. Real, but not
  decisive on its own; the case rests on the bench note plus checks 1 and 2.
- **This is a judgement call.** Keep-and-flag would be defensible. What tips
  it is the combination: a cause recorded at the bench *before* anyone saw
  the numbers, a one-sided direction, and contaminated anchors.
- **Scope:** the exclusion is keyed to plate MC384-10234 only. Row P on other
  plates is healthy and stays in.
- **Where it's handled:** `config/annotations.yaml` (the claim),
  `pipeline/verification.py::row_vehicle_depressed` (the check),
  `pipeline/transform.py::build_plate` (applies it only if the check passes).
- **How a scientist can see it:** the 24 wells stay in `well_reads` marked
  excluded and never deleted, with a `corrections` row carrying the bench-note
  quote and the measured numbers, so a reviewer can recompute with them
  included. They are visible on the app heatmap with the exclusion reason.

### D11: Plate MC384-10239 was never read

- **What I observed:** on the run sheet with seeding date 2026-11-03, empty
  treated and read dates, comment *"dropped plate during transfer - discarded"*,
  corroborated by `bench_notes.md` (Wed 11/4, RS). No reader export exists.
- **Options I considered:** (a) drop the row from the run sheet entirely;
  (b) load it as a normal run with no data; (c) load it with an explicit
  `discarded` status so "run and discarded" stays distinct from "never run".
- **What I chose and why:** load it as a registered run with status `discarded`
  rather than dropping the row. A plate that was seeded and lost is part of the
  experimental record, and its absence from the results should be explainable
  rather than invisible.

### D12: Bench notes are carried in as a hand-written annotation file

- **What I observed:** `bench_notes.md` holds facts available nowhere else: the
  rotation (D1), the dry row (D10), the wrong model ID (D3) and the re-read
  (D2). Keyword triage finds 11 candidate lines across 7 categories.
- **Options I considered:** (a) regex/NLP rules over the Markdown; (b) a
  hand-written structured annotations file citing each note; (c) ignore them.
- **What I chose and why:** (b). The notes are informal prose written by three
  people with inconsistent dates and phrasing; rules over them would be fragile
  and would fail silently on the next batch. A YAML file keyed by plate, where
  each entry cites the note line it came from, is explicit, reviewable,
  testable, and honest about the fact that a human did the interpretation.
  Automated triage still runs, so a note nobody annotated gets surfaced rather
  than missed.
- **Where it's handled:** `config/annotations.yaml` (the claims),
  `pipeline/annotations.py` (loading and triage),
  `pipeline/verification.py` (the checks each claim must pass).

### D13: A layout revision is only valid for plates treated after its date

- **What I observed:** the workbook's "Change log" sheet records
  *2026-03-02 — Layout A rev 2: swapped erlotinib for osimertinib*,
  *2026-10-21 — Layout A rev 3: paclitaxel top conc changed to 100 nM*, and
  *2026-09-30 — Created Layout B*. The workbook holds only the **current**
  state of each layout, so applying it to a plate treated earlier would assign
  concentrations — or, before rev 2, an entirely different drug in rows O/P —
  that were never actually used.
- **A second trap:** the rows are **not in date order** (2026-09-30 is listed
  after 2026-10-21). Code that takes the last row as the latest revision gets
  the wrong answer, so entries are sorted by date.
- **Options I considered:** (a) ignore the change log as cosmetic; (b) take
  the last row as current; (c) sort by effective date and validate each
  plate's treatment date against the revision in force.
- **What I chose and why:** parse the change log, derive each layout's current
  revision and the date it took effect, and check every plate's treatment date
  against it. All six plates in this batch were treated 2026-11-03/04, after
  every revision, so the current sheet legitimately applies — but that is now
  verified rather than assumed. The sheet's own header (*"Rev 3 · last edited
  by JK 2026-10-21"*) is cross-checked against the change log, and a
  disagreement warns.
- **Wider consequence:** rev 3 means paclitaxel's dose range **differs between
  the spring and autumn screens**, which is a genuine confounder for any
  cross-season comparison of paclitaxel (not of trametinib).
- **Where it's handled:** `pipeline/parse_layouts.py`
  (`parse_change_log`, `Layout.validate_treatment_date`).
- **How a scientist can see it:** the revision and its effective date are
  stored with each layout and shown alongside results.

### D14: A plate that fails QC is recorded, not deleted

- **What I observed:** two reads fail the QC gate. MC384-10237 (ORG-BR-045)
  has **Z' 0.193** and vehicle CV 25.1%; the superseded cold read of
  MC384-10236 has **Z' 0.184** and CV 25.8%. Both are far below the v1.4
  threshold of 0.5.
- **Options I considered:** (a) delete the plate's rows entirely; (b) write
  the curves anyway with a warning; (c) keep the wells and QC row, and write
  results rows with NULL metrics and an explicit status.
- **What I chose and why:** (c). A failed plate contributes **no numbers**,
  but is never dropped. Its wells and `plate_qc` row keep the FAIL verdict
  and reason, and a `dose_response` row is still written per model x compound
  with `fit_status = 'excluded_plate_failed'` and NULL metrics. Writing no row
  would make a **failed** assay indistinguishable from one **never run** —
  both return nothing, and the reader cannot tell whether to go looking for
  the data or go re-run it.
- **Flagged-but-passing is the opposite case.** MC384-10238 carries an
  unresolved contamination flag but passes (Z' 0.812), so it **does** feed
  curves with the flag on every result row. Failing QC suppresses numbers;
  a flag travels with them.
- **Re-screen:** ORG-BR-045 needs re-screening against all eight compounds —
  Z' 0.193 means the control populations overlap, so nothing on that plate is
  interpretable. The superseded 10236 cold read does not: the same plate was
  re-read warm 33 minutes later and passes (Z' 0.746).
- **Where it's handled:** `pipeline/qc.py::assess`, `pipeline/fit.py` (the
  gate, logging `plate_failed_excluded_from_curves` with the re-screen
  recommendation), `pipeline/database.py`.
- **How a scientist can see it:** `SELECT * FROM dose_response WHERE
  fit_status = 'excluded_plate_failed'` lists exactly what needs re-running,
  and joins to `plate_qc` for the reason.

### D15: IC50 means the ABSOLUTE IC50, and it is never extrapolated

- **The problem:** there are two quantities both called IC50. The **absolute**
  IC50 is the concentration at which viability crosses 50% of vehicle. The
  **relative** IC50 is the fitted curve's inflection point -- halfway between
  its upper and lower plateaus, wherever those are. They coincide only when a
  drug kills completely.
- **What I observed:** they differ by more than 15% on **27 of the 29** curves
  with a measurable IC50. (37 of all 40 fitted curves differ, but a ratio
  taken against a censored bound is not a real comparison, so 29 is the
  honest denominator.) The clearest case is ORG-CR-031 / trametinib: its
  relative IC50 is **0.32 uM**, which reads as a potent drug — while its Emax
  is **51.7%**, the curve never crosses 50% inside the tested range, and the
  absolute IC50 is censored at **>1 uM**. ORG-LU-022 / trametinib shows the
  same thing with a measurable value: relative **0.249 uM** against absolute
  **0.675 uM**, a **2.7x** gap, lower plateau 46.6%. The gap tracks Emax:
  SN-38 (Emax 8.3-8.6%) differs by 1.1x, palbociclib (Emax 45-47%) by
  3.6-4.5x.
- **Options I considered:** (a) report the relative IC50 (the inflection
  point); (b) report the absolute IC50; (c) report both and let the reader
  choose.
- **What I chose and why:** (b), the **absolute** IC50. In a screen for
  choosing compounds, a drug that never kills more than half the cells is
  weak, and the relative IC50 hides that by rescaling to the drug's own
  plateau — silently mixing potency with efficacy.
- **Censoring:** reported **only where the fitted curve crosses 50% inside
  the tested range**; outside it the value would be extrapolation, so the row
  is `censored` with a `>` or `<` qualifier and `ic50_um` holds the range
  bound, not a measurement. 11 of 48 curves are censored.
- **Stored alongside:** `ic50_relative_um`, `fit_top_pct`, `fit_bottom_pct`
  and `hill_slope`, so any curve can be redrawn without refitting. Each is
  labelled in the schema and carries a DuckDB column comment, so the caveats
  travel with the database file.
- **I had this wrong, and inconsistently.** The first version reported the
  **relative** IC50 while censoring on the **absolute** criterion, so the
  decision whether to report and the number reported used different
  definitions: ORG-CR-031/trametinib came out `>1 uM` while
  ORG-OV-019/palbociclib, with a near-identical plateau, came out `=0.92 uM`,
  in the same column and not comparable.
- **Where it's handled:** `pipeline/fit.py` (`four_param_logistic`,
  `_absolute_ic50`), `pipeline/database.py` (`dose_response`).

### D16: LAYOUT-B's cell-free wells are a QC check, not a background subtraction

- **What I observed:** LAYOUT-B carries 32 `media_only` wells (no cells);
  LAYOUT-A has none. On the LAYOUT-B plates they read **540-802 RLU**, against
  kill controls at 2,900-5,400 and vehicle at 127,000-225,000.
- **Options I considered:** (a) subtract the background from every well
  before normalizing; (b) ignore the wells; (c) use them as a QC check only.
- **Why I do NOT subtract them:** it cannot change any number. Viability is
  `(x - kill) / (vehicle - kill)`, and subtracting a constant background `b`
  from every term gives `((x-b) - (kill-b)) / ((veh-b) - (kill-b))`, which is
  identical. The kill wells already contain the background, so two-point
  normalization cancels it exactly. Subtracting would look conventional and
  change nothing.
- **What I do instead:** use them for the one failure they can actually
  detect. A cell-free well should sit at the detector floor; if it does not,
  something is growing in it, reagent has carried over, or a dispense went
  into the wrong column -- none of which normalization would reveal. The gate
  is `media_to_kill_max_ratio: 0.5`, chosen against an observed range of
  0.14-0.21.
- **A useful result straight away:** MC384-10238, the plate carrying the
  unresolved contamination flag, has cell-free wells at **800 RLU**, in line
  with 10236 (785) and 10237 (802). Its blanks are clean, which is real
  evidence bearing on that flag -- whatever the pending mycoplasma test shows,
  there was no overt growth in the no-cell wells.
- **LAYOUT-A plates store NULL** for these columns, which means "not
  measured", not "measured and fine".
- **Where it's handled:** `pipeline/qc.py::assess`, `config/mappings.yaml`.

### D17: Two QC rules were removed because they could not do their job

Both were in the original rule set and both looked reasonable. Checking them
against the data showed one was mathematically incapable of firing and the
other fired on the wrong plates. Thresholds have to be verified like anything
else.

- **Options I considered:** (a) keep both rules as they were; (b) retune the
  thresholds; (c) remove them as rules, keep the numbers as diagnostics, and
  replace them with a check that can actually fail a bad plate.
- **Vehicle CV > 20%: provably redundant.**
  `Z' = 1 - 3(sd_v + sd_k)/(mean_v - mean_k)`. With S/B around 40 the kill
  mean is ~2.5% of the vehicle mean, so the separation is essentially
  `mean_v` and `Z' >= 0.5` requires `3*sd_v <= mean_v/2`, i.e. **vehicle CV
  <= ~16.7%**. The measured cap across the seven reads is 15.1-16.1%. A 20%
  threshold sits above a ceiling Z' already enforces: it could only restate a
  Z' failure in other words, and never fired independently because it cannot.
- **Kill CV > 20%: removed for the opposite reason.** Those wells sit at the
  detector floor where a large relative spread on a tiny mean is expected. It
  was already marked "noted only" — an admission it was not a rule.
- **Treatment wells above 100% > 20%: removed as a rule, kept as a number.**
  A well above 100% is one brighter than the vehicle median, and at the inert
  end of a dilution series about half are by construction. It fired on **4 of
  7 reads including the two healthiest plates** (Z' 0.797, 0.812) and on
  **neither** that failed — it measured the dilution design and was
  anti-correlated with plate health.
- **What replaced it:** `inert_dose_median_viability_pct` — at doses where
  the drug is demonstrably inert (per-dose median above 80%), those wells are
  untreated in all but name and their median should sit near 100%. A
  two-sided test of the anchor that does not move with the dilution series.
  Observed **94.5-98.8% passing**, **89.0% on the failed cold read**; limit
  15 points.
- **Effect:** five passing reads now carry **no reason text at all** and the
  two failures carry one reason each. Before, four passing plates carried
  warnings, which made the output look as though everything was failing.
- **Both CVs are still stored** — once Z' fails they say which side was
  noisy. Diagnostics, not rules.

### D18: Censoring is decided from the curve's values, and a fitted plateau is labelled when it is extrapolation

Two faults in reporting fitted parameters as if they were measurements.

- **Options I considered:** (a) widen the parameter bounds and hope the
  optimiser stops pegging; (b) compare the midpoint parameter to the range but
  special-case pinned fits; (c) stop using the parameter for the decision and
  evaluate the curve's values at the range edges.
- **Censoring was keyed to a parameter, not the curve.** The rule compared
  the fitted midpoint against the tested range, so when the optimiser pegged
  that parameter at a bound it censored curves that plainly crossed 50%:
  ORG-LU-014/paclitaxel on MC384-10233 read `>0.1 uM` beside its own Emax of
  33.5%. The decision now evaluates the curve **at the lowest and highest
  tested dose** and asks whether 50% falls between them. A parameter can rest
  on a bound; a value at a dose cannot lie.
- **An invariant makes it structural.** `_assert_censoring_consistent`
  refuses any qualifier contradicting the data: `>` with Emax below 50%, or
  `<` with a dose above 50%. The logic prevents both; the assert makes that a
  checked property so a later change cannot reintroduce it. Covered in
  `tests/test_censoring.py` with a synthetic pegged-parameter curve.
- **Tightening the Hill bound from 10 to 5 is not the fix.**
  ORG-CR-031/osimertinib pegged at 10, and now pegs at 5 — a bound moves an
  unidentified fit, it cannot stop one. What matters is reporting it: any
  pinned parameter raises `fit_parameter_pinned_at_bound` and is named in
  `fit_note`.
- **A plateau the data never reached is now labelled.** A 4PL always returns
  a `bottom`; ORG-LU-014/osimertinib fits one at 21.7% from wells that never
  fell below 83.0%. The gap is systematic — mean 4.4 pp on curves that
  crossed 50%, 15.8 pp (worst 61.2) on those that did not. `plateau_observed`
  is false on **10 of 40**.
- **I reported this wrong before fixing it.** A results summary selected
  `fit_bottom_pct` and labelled it "Emax", understating ORG-LU-014's
  osimertinib resistance as 21.8% when the wells read 83.0%. The conclusion
  held; the number was an extrapolation shown as an observation — exactly
  what `plateau_observed` now prevents.

### D19: Database rows are inserted by column name, never positionally

- **What I observed:** the loader used `INSERT INTO <table> SELECT * FROM
  frame`, which lines the frame up with the table **by position**. Adding a
  column to the schema and to the row builder in different places left the
  names matching while the order did not, so values were written into the
  wrong columns. It surfaced only because two adjacent types happened to be
  incompatible (`''` into a `DOUBLE`); had they both been numeric it would
  have loaded silently and been wrong.
- **Options I considered:** (a) keep `SELECT *` and add a row-count check;
  (b) assert the schema and row keys match; (c) insert by explicit column
  name, and refuse when the two disagree.
- **What I chose:** name every column in the insert, and compare the
  schema's columns against the row keys first, raising with the difference
  if they disagree. A mismatch is now an error that says what is wrong
  instead of a corrupted table.
- **Where it's handled:** `pipeline/database.py::load`.

### D20: AUC integrates observed medians, and it ranks models, not compounds

- **The definition:** trapezoidal area under viability-vs-log10(concentration),
  taken from the **median** of the replicate wells at each tested
  concentration, each median clipped to [0, 100], divided by the width of the
  tested log range. The result runs 0-1, where **1 means no effect anywhere**
  and 0 means complete kill at every dose.
- **Options I considered:** (a) integrate the **fitted** 4PL curve, which is
  the GDSC convention and the mainstream choice; (b) integrate the
  **observed** per-dose medians; (c) integrate over raw rather than log
  concentration.
- **What I chose and why:** (b). Integrating the fit would make AUC inherit
  every weakness of the fit — a failed or unidentified fit yields no AUC at
  all. The decisive objection is sharper than that, and it is specific to this
  screen: **`plateau_observed` is false on 10 of 40 curves** (D18), meaning
  the fitted curve descends to a lower plateau the wells never reached.
  ORG-LU-014 / osimertinib fits a bottom of **21.7%** from wells that never
  fell below **83.0%**. Integrating that curve would silently fold the
  extrapolation into the area for **a quarter of the screen**, and AUC would
  stop being a measurement. Integrating the observed points means AUC reports
  only what the wells actually read. Medians rather than means, so one bad
  replicate cannot drag the summary. Log concentration rather than raw,
  because a serial dilution is geometric: on a raw axis the top dose dominates
  the area and the entire low-dose half of the series is compressed into
  almost nothing.
- **This does mean the pipeline reduces the data twice, and AUC is the
  descriptive one.** The 4PL is fitted on **every individual well**
  (`_observations`); AUC integrates **per-dose medians** (`_summarise`). Two
  reductions of one dataset, so AUC and the fitted curve are not guaranteed to
  agree to the last decimal. That is a real cost and the GDSC convention
  avoids it. I accept it because the alternative buys agreement by making AUC
  depend on extrapolated plateaus, and a summary that agrees with the model
  but not with the wells is the wrong trade in a screen whose purpose is
  deciding which compounds are real. **AUC here is descriptive, not a model
  parameter** — that is now stated in the README as well.
- **The clip is a guard, and it is not free.** Wells above 100% viability are
  ordinary at the inert end of a dilution series — a well brighter than the
  vehicle median is noise around the anchor, not growth stimulation. Clipping
  to [0, 100] stops that noise inflating the area, but it is **one-sided**:
  values above 100 are pulled down while values below 0 are rare, so AUC is
  biased **very slightly upward**, toward "no effect", for compounds with a
  long inert tail. Recorded here rather than left for a reader to find.
- **AUC is the only place the pipeline clips, and that asymmetry is
  deliberate.** The fit never sees a clipped value: `_observations` passes raw
  well viabilities, and the 4PL's `top` parameter is bounded at **200**, so
  the fit is explicitly permitted to sit above 100%. D17 takes the same
  position — a well above 100% is normal noise, not a defect. So why clip in
  one place and not the other? Because the two estimators absorb that noise
  differently. The fit estimates four parameters from 20-40 wells, so points
  above 100% are averaged into the `top` estimate and largely cancel. The
  trapezoid has no such mechanism: it takes each median at face value, and a
  single noisy point above 100 contributes real area with nothing to offset
  it. Clipping protects the estimator that cannot defend itself, and leaves
  alone the one that can.
- **The real limitation is that it is range-dependent.** Dividing by the
  tested log span makes AUC the *mean viability across that compound's own
  tested range*. Olaparib was tested to 30 uM and osimertinib to 1 uM, so
  their AUCs are not on the same footing. **Safe for ranking MODELS within one
  compound; not a cross-compound potency measure.** The caveat is in the
  README, in the schema, and as a DuckDB column comment, so it travels with
  the database file rather than only with the documentation.
- **What I would add with more time:** a **fixed-window AUC** alongside this
  one — choose a concentration window every compound shares and integrate only
  there. That gives two numbers that each do one job: the range-normalised AUC
  for ranking models within a compound, and a fixed-window AUC that is
  genuinely comparable across compounds. Two unambiguous numbers beat one
  number carrying a footnote, because the footnote does not survive being
  pasted into a spreadsheet.
- **Where it's handled:** `pipeline/fit.py::_auc`; `pipeline/database.py`
  (`dose_response.auc` and its column comment).

---

## Design decisions

### A1: Python + Streamlit in a single Docker image

- **Decision:** one `python:3.12-slim` image; the four compose services differ
  only by command.
- **Why:** the graders install nothing and run five fixed commands. One image
  builds once and makes it impossible for the app to drift from the pipeline
  that builds its database.
- **Trade-offs:** the image carries Streamlit even for the tests run. Negligible
  here; Streamlit also costs some layout control versus a bespoke front end.

### A2: `data/` is mounted read-only

- **Decision:** `./data:/work/data:ro`; all output goes to `outputs/` and `logs/`.
- **Why:** the submission checklist requires
  `shasum -a 256 -c data/MANIFEST.sha256` to report every file `OK`. A
  read-only mount makes accidental modification impossible rather than
  unlikely. The pipeline and the test suite both assert the mount really is
  read-only.
- **Trade-offs:** none of consequence.

### A3: Layouts are parsed twice and cross-checked

- **Decision:** compound identity is read from the visual plate map, the
  concentration series is computed from the prose table, and the two are
  verified against each other.
- **Why:** the spreadsheet is hand-maintained and its change log shows it is
  edited in place. A hand edit that updates one half and not the other is the
  realistic failure mode, and only a cross-check catches it.
- **Trade-offs:** more code than reading either half alone.

### A4: Structured logs as JSON Lines

- **Decision:** `logs/pipeline.jsonl`, one object per line, plus
  human-readable console output.
- **Why:** queryable after the fact (a correction count per plate is one SQL
  query), and nests context like file/plate/well cleanly.
- **Trade-offs:** less pleasant to read raw than logfmt.

### A5: Curve fitting with an explicit 4-parameter log-logistic model

- **Decision:** `scipy.optimize.curve_fit` against a hand-written 4PL (top,
  bottom, IC50, Hill slope).
- **Why:** full control over bounds, starting values and non-convergence, and
  every term is explainable. Several compounds here genuinely never reach 50%
  inhibition at the top tested dose, so the fit must be able to report a
  censored IC50 rather than extrapolate one.
- **Trade-offs:** more code than a library wrapper; no confidence intervals
  without extra work.

### A6: Manual edits live in an append-only ledger; the database is a mirror

- **Decision:** every edit made in the app is appended to
  `outputs/manual_entries.jsonl` as one JSON object per line. The pipeline
  replays that file at the start of every run. The `audit_log` table and the
  `manual_exclusions_current` view are **rebuilt from the ledger**, never
  written to directly.
- **Options considered:** (a) write the exclusion straight into `well_reads`;
  (b) a `manual_exclusions` table that the app inserts into and the pipeline
  reads; (c) an append-only event log replayed into both.
- **Why (c):** the requirement is that manual edits survive a rebuild, and
  `database.load()` *replaces the database file* with a new one. Anything
  stored only in DuckDB is destroyed by the next run — (a) and (b) both fail
  the requirement, and (a) additionally destroys the original reading.
  Replay also gives undo for free: an exclusion and its later restoration are
  two events, and latest-wins resolves them. The history is never rewritten,
  so "who excluded this, and did anyone put it back" is answerable.
- **What this buys:** the database is disposable. Delete
  `outputs/organoid.duckdb`, rebuild, and every edit returns.
  `tests/test_manual_edits.py` asserts exactly that, and a second test asserts
  the pipeline never deletes a well row.
- **Trade-offs:** replay cost grows with history (irrelevant at this scale),
  and a single-process writer with no lock — recorded as a known limitation.

### A7: The app computes nothing; it calls the pipeline

- **Decision:** `pipeline/run.py` was refactored to expose
  `build(extra_exclusions=..., apply_ledger=...) -> Artifacts`. The app calls
  it. There is no fitting, normalization or QC code in `app/`.
- **Why:** a second copy of the 4PL in the display layer is the failure where
  the app and the pipeline disagree and both look right. The guarantee worth
  having is not "the app is careful" but "the app *cannot* produce a number a
  clean rebuild would not". Calling the same function is the only way to get
  it. A full rebuild takes **2.8 s**, which is what makes this affordable.
- **Trade-offs:** every edit reruns everything. Wrong at 100× the data; right
  here, and the reason is recorded rather than assumed.

### A8: Preview before commit, and the preview shows every curve that moves

- **Decision:** committing an exclusion is two steps. **Preview** runs the real
  pipeline with the candidate edit applied and diffs the result against the
  current database — every curve whose IC50, Emax or AUC changes, and every QC
  verdict that flips. Only then is **Commit** offered.
- **Why:** the consequence of an exclusion is routinely larger than it looks.
  Excluding one vehicle well on MC384-10233 moves **eight curves**, because the
  vehicle median is the plate's 100% anchor. An analyst who thinks they are
  touching one well is wrong, and only showing them can fix that.
- **Rejected:** previewing only the curve containing the excluded well. That is
  the intuitive scope and it is precisely the one that hides control wells —
  the most consequential exclusions there are.
- **Trade-offs:** two clicks instead of one, and two pipeline runs instead of
  one.

### A9: Validation is one module, shared by the app and the pipeline

- **Decision:** `pipeline/validation.py` holds every input rule. The app calls
  it before writing an event; the pipeline calls it again on replay.
- **Why:** an event that was valid when written can stop being valid — the
  plate it names may be gone. Validating only at the UI means replay trusts
  input it can no longer check. Validating in both places with one module means
  the rules cannot drift apart.
- **How failures behave:** a refused replay event does not crash the run and is
  not silently dropped. It raises a flag, is counted in the run summary as
  `manual edits REFUSED`, and the run continues.
- **Detail worth recording:** a mistyped model ID is **blocked with near
  matches offered**, not auto-corrected. Canonicalization that changes what the
  user typed is shown and requires confirmation. Guessing on a scientist's
  behalf is how D3 (`ORG-OV-091` → `ORG-OV-019`) would have gone wrong silently.

### A10: A manual exclusion is recorded as unverified, and the pipeline's reason wins

- **Decision:** manual exclusions are stored with `rule = manual_exclude_well`
  and **`verified = False`**, with the evidence field reading *"bench
  observation; not checkable from the RLU values, which is why a person
  recorded it"*. Where the pipeline has already excluded a well for its own
  verified reason, that reason is kept and the manual one does not overwrite it.
- **Why:** D12 established that a claim gated on a passing check and a claim
  nobody can check are different kinds of thing. A human's bench observation is
  the second kind. Recording it as `verified = True` would launder an
  unverifiable assertion into the same column as a checked one, and the whole
  point of that column is that the difference stays visible.
- **Trade-offs:** none. It costs a column and preserves a distinction.

### A11: The app renders what was measured, never a tidier version of it

- **Decision:** a censored IC50 renders as `> 10 µM`, not as a number; a curve
  with no usable fit says *no fit*, not blank; an Emax from a curve that never
  plateaued is labelled; anything touched by a manual edit is marked **EDITED**
  on screen, in tables **and in CSV exports**; flag codes render as sentences
  from a catalog in `config/mappings.yaml`.
- **Why:** every one of these is a place where the honest answer is less
  convenient than the tidy one. A blank reads as "no effect", a bare code reads
  as noise, and an export that drops the EDITED marker is how an edited number
  re-enters an analysis as though it were raw.
- **Excluded wells are drawn, not dropped** — red outlines on the heatmap, red
  crosses on the curve. A well that vanishes is indistinguishable from a well
  that never existed, which is selection bias with no record of itself.

### A12: Grid dimensions and reason catalogs come from config, not from code

- **Decision:** the 16×24 well grid is read from `reader.grid_rows` /
  `grid_cols`; the exclusion-reason list, the flag sentences and the
  compound→target map live under `app:` in `config/mappings.yaml`.
- **Why:** the grid had been hard-coded in two modules while config already
  declared it — two sources of truth for one fact, and a 96-well plate would
  have found them. The reason catalog is in config because its eight entries
  are drawn from defects that actually occurred here, and the next lab's list
  will differ. None of this should require editing Python.

### A13: Several wells can be excluded or restored in one action, all or nothing

- **Observed:** the one real plate defect in this dataset, row P of
  MC384-10234 (D10), is 24 wells with a single cause. One-well-at-a-time entry
  meant 24 confirmations, 24 chances to type the reason differently, and an
  easy way to miss a well.
- **Decision:** the well picker takes several wells, with **Whole row** and
  **Whole column** shortcuts. One reason, one preview, one confirmation. Each
  well is still written as its own ledger event, all sharing a `batch_id`.
  Restoring is symmetric: several wells, or a whole batch, at once.
- **All or nothing.** If any well in a batch is invalid (already excluded, not
  on the plate), nothing is recorded and the message names every offending
  well. Recording the valid part would make what was recorded differ from what
  was previewed.
- **Rejected:** one event naming many wells. It would have made restoring a
  single well of a batch a special case in the replay, the audit trail and
  the `manual_exclusions_current` view. Per-well events with a shared id keep
  every existing path unchanged; `audit_log.batch_id` is the only schema
  change.
- **Rejected for now:** selecting wells by dragging on the heatmap. More
  natural, but Streamlit 1.40's chart selection is newer and much harder to
  test; it stays on the list below.
- **Also changed:** the preview is voided whenever its inputs change, so
  **Apply** can never record a selection other than the one previewed. The
  picker offers only the read of a plate that counts, because MC384-10236 was
  read twice (D2) and used to list every well twice with two viabilities.

### A14: Reader exports can be uploaded in the app, and an upload can be withdrawn

- **Decision:** **Data entry → Upload a reader export** parses the file with
  the pipeline's own parser, previews the QC verdict and every curve it adds
  or changes, and records it only on **Apply**. Refused at upload, with a
  message: a file that is not an export or is cut off, empty, binary or over
  5 MB; a plate that is not registered; a read already loaded; the same file
  twice; a name that clashes with an original export.
- **Where files go:** `outputs/uploads/<first 12 hex of SHA-256>/<name>`. Not
  `data/raw/reader_exports/`: `data/` is mounted read-only (A2) and must stay
  byte-identical to the packet. Content-addressed folders mean a re-upload or
  two files with one name can never overwrite anything.
- **What counts is decided by the ledger, not the folder.** A file is read only
  while an `upload_export` event is in force for it *and* its SHA-256 still
  matches. A file edited or deleted on disk afterwards is not loaded, raises a
  flag needing confirmation, and the rest of the build carries on. A stray
  file nobody uploaded is ignored.
- **Re-reads are allowed, with a warning and an undo.** A plate that already
  has reader data gets the rule D2 already applies: the latest read counts and
  the earlier one is kept, superseded. The preview says this before anything
  is recorded. **Withdrawing** appends a `withdraw_export` event and deletes
  nothing; the earlier read counts again, and both events stay in the audit
  trail. Deleting the file was rejected because the history would then record
  an upload whose contents could no longer be checked.
- **Hand exclusions on a withdrawn plate:** if the withdrawn export was a
  plate's only data, exclusions recorded on it no longer have anything to
  apply to. The withdraw preview says so, and on rebuild each raises the
  existing `ledger_record_refused` flag rather than vanishing; they apply
  again if the export is re-uploaded. A quieter "dormant" state was rejected
  as a second, less visible kind of "not applied".
- **A plate with no registered run** stops the pipeline when it comes from
  `data/` (unchanged: never guess a plate's model). When it comes from an
  upload it is dropped and flagged instead, because a registration can stop
  replaying later and one upload must not then make the database unbuildable.

### A15: An edit is rehearsed before it is recorded

- **Decision:** **Apply** does not write anything until it has run the whole
  edit against scratch copies of the database and the ledger. If the rehearsal
  fails, nothing is recorded and the failure is reported as a message. The
  same holds for an upload: the file is parsed and loaded in rehearsal before
  it is accepted.
- **Why a rehearsal and not more validation:** validating one failure mode at
  a time only ever covers the failure modes someone thought of. Running the
  real operation against throwaway copies covers the ones nobody predicted,
  because the test is the operation itself.
- **What it protects:** the load used to replace the database in place, so a
  file that parsed but failed half-way through loading left no database at
  all and every later rebuild failed the same way. The new database is now
  swapped in only once it is complete, which makes a failed rebuild a no-op
  rather than a loss.
- **Trade-off:** every edit now costs a full pipeline run twice over. At 2,688
  wells that is a few seconds; at 100x the data the rehearsal would need to be
  narrowed to the plates the edit touches.
- **Pinned by:** `tests/test_rebuild_failures.py`.

### A16: A well can be flagged without being excluded

- **Decision:** a second kind of well event, `flag_well` / `unflag_well`,
  recorded in the same ledger with the same rules as an exclusion -- initials,
  a reason, all or nothing, one event per well sharing a batch number -- but
  read by nothing that computes. A flagged well stays in normalization, QC and
  every fit. It is drawn as an amber diamond on the plate map and an amber
  ring on the dose-response plot, listed under the curve, in the audit trail
  and in a `well_flags_current` view.
- **Why:** the brief asks that a technician can "flag or exclude" wells, and
  until now the only way to record doubt was to drop the well. Someone not
  prepared to drop it recorded nothing, and an unrecorded doubt is the failure
  A6–A11 exist to prevent. This was the largest gap on the app worklist.
- **Flags and exclusions are separate histories.** Both "currently in force"
  views pick the latest event per well; ranked across both kinds, a flag
  recorded after an exclusion would have made the exclusion vanish from
  `manual_exclusions_current`. Each view now ranks only its own events, and
  clearing a flag never restores an excluded well. Both are tested.
- **No preview build.** A flag changes no number, so its preview runs no
  pipeline; it says that, and what will be recorded. A flag is also not a
  correction -- it does not appear in the `corrections` table -- because it
  changes no data.
- **Trade-off:** a flag never feeds the QC verdict. A plate with many flagged
  wells still passes on its numbers. That is deliberate (a flag is a
  question, not an answer) but it means a reviewer has to look at the flags.

### A17: What the log records, and why a preview writes one line

- **Decision:** on top of A4, every line carries a `run_id` and `run_kind`;
  every input file gets one `input_file` line with counts in and out; every
  stage's `stage complete` line has counts in and out; and plate, file, well
  and read time are fields of their own on every line, corrections included,
  rather than words in a message or parts of a packed key.
- **Why:** Challenge 1 asks that every input file processed and every data
  correction be logged, with structured context. A review found four places
  this was only nearly true. The five non-reader inputs each had a summary
  line, but none named its file or said how much had come in. Some stages logged what they produced but not what they were
  given, so a dropped record left no trace. Twenty-two log calls were
  `%`-formatted, putting the plate inside the text. Corrections named their
  plate only as part of `MC384-10233:F17`.
- **Previews:** the app previews an edit by running the whole pipeline. That
  wrote the run's corrections to the log -- 51 lines per preview, plus one
  for the proposed exclusion -- for a run that was never applied. A cancelled
  preview made the log claim a correction that never happened. A preview now
  runs in its own context and writes a single `preview computed; nothing
  applied` line. A real rebuild gets a new `run_id` and starts the file
  afresh, so the log always describes the database on disk.
- **Pinned by:** `tests/test_logging_requirements.py`.
- **Trade-off:** one file per run means a rebuild discards the previous run's
  log. The ledger and `audit_log` keep the history of edits, so what is lost
  is only the previous run's diagnostics.

### A18: A note-driven flag is checked, but not gated on the check

- **Decision:** a `flag` annotation in `config/annotations.yaml` may name a
  `verified_by` check, exactly as a `correction` does, and the check runs --
  but the flag is raised either way. Only the *evidence string* depends on the
  result. A `correction` is the opposite: it is gated, and an unverified
  correction is not applied.
- **Why the two differ:** a correction changes a number, so it has to earn
  that right from the data. A flag changes nothing -- it tells a reader where
  to look. Gating it would mean that a note the data cannot confirm produces
  silence, which is the worst of the three possible outcomes: worse than a
  flag the reader can dismiss, and worse than no note at all, because the
  reader would not know a note existed.
- **What it took.** `replicate_rows_disagree` was a stub returning "see
  `plate_qc`" with no numbers, and the flag path in `parse_run_sheet.py` never
  called `run_check` at all, so `flags.verification` was empty for every flag
  in the database. The flag path runs before the layout is joined and before
  anything is normalized, so it *cannot* compute viability. The check now runs
  in `transform.build_plate`, where the read and the layout are both in hand.
- **The check re-derives its own arithmetic** from the raw grid -- control
  medians, rotation, per-well normalization -- rather than reading
  `plate_qc` back. That makes it an independent second implementation of the
  same quantity: it agrees with `qc.py::_replicate_disagreement` to 0.05
  points on MC384-10237 (23.56 against 23.6), which is a real cross-check
  rather than a tautology.
- **It reports a negative honestly.** On MC384-10237 the gap is under the
  gate, so the evidence says so in those words -- the measured gap, both row
  medians, the threshold it fell under, and that the plate's QC verdict rests
  on Z' instead. A flag whose check did not fire says that, rather than
  nothing. `contamination_unresolved` names no check, and its evidence stays
  empty rather than inventing one.
- **Pinned by:** `tests/test_replicate_evidence.py` (8 tests), including a
  synthetic over-gate plate to prove the positive branch fires.
- **Trade-off:** the same quantity is now computed in two places and could
  drift. The test that compares them to 0.05 points is what stops that, and
  it fails loudly if either side changes.

---

## SQL decisions (Challenge 2)

`data/genomics.duckdb` is independent of the Challenge 1 plates. Findings came
from `exploration/explore_genomics.py`, a read-only script that infers problems
from the data rather than hardcoding known-bad identifiers — **26 findings**
(20 ERROR, 4 WARN, 2 INFO). Reproduce with
`docker compose run --rm sql python exploration/explore_genomics.py`.

The database declares **zero primary or foreign keys**, so every relationship
is implied by column names alone. That is the root of most of what follows.

| # | Decision | Verified by |
|---|---|---|
| **S1** | Normalize every `model_id` with `UPPER(TRIM())` before any join | `org-cr-207` holds all 8 of that model's newest records; `org-pa-128` holds its KRAS G12C |
| **S2** | Only registered models count; `ORG-LU-999` is reported, not analysed | 2 drug results, no row in `models`, no tissue, no genomics |
| **S3** | Collapse byte-identical duplicate rows | 3 pairs in `drug_response`, 1 in `variants` |
| **S4** | Arbitrate conflicting rows with a reference curve fitted on unsuspect rows | ORG-LU-348: same IC50, AUC 0.356 vs 0.566; curve predicts 0.3557 |
| **S5** | Null the impossible field, keep the row | ORG-LU-537 oxaliplatin IC50 −0.5 µM, AUC 0.562 valid |
| **S6** | Q2's tissue median is taken over all models of the tissue | carriers-only is capped at 3 of 8 by arithmetic, whatever the drug does |
| **S7** | Q3 counts and medians come from current records, one value per model | row counts give sotorasib 58 "censored" against 52 models |
| **S8** | Q4's duplicate rules run over every table, including the clean ones | checking the zeros is what makes them rules, not a lookup |

### S1: Identifiers differ only by case, and the lower-cased ones carry the newest data

- **Decision:** `UPPER(TRIM(model_id))` everywhere before joining or grouping.
- **Evidence it is the same organoid, not a different one:** ORG-CR-207's
  lower-cased R2026.3 rows continue its own series smoothly (olaparib 0.797 →
  0.799 → 0.803) and repeat an IC50 exactly (5-FU 26.08 in both R2026.2 and
  R2026.3). ORG-PA-128's lower-cased variant rows say KRAS G12C, and its
  upper-cased drug rows show it responding to *both* G12C inhibitors
  (sotorasib 0.398, adagrasib 0.379) — genotype and phenotype agree.
- **Why a rule and not a fix list:** a `CASE WHEN model_id = 'org-cr-207'`
  mapping would handle these two and miss the next one. Normalizing also
  catches whitespace, which this data does not yet have.
- **Checked for collisions:** upper-casing merges no two distinct models and
  creates no new duplicate key.
- **Cost:** wrapping a join key in a function defeats clustering in BigQuery.
  At production scale you clean identifiers once at load, not per query.

### S2: Results exist for a model that is not in the registry

- **Decision:** `ORG-LU-999` is excluded from q1, q2 and q3, and reported in q4.
- **Why:** it has no tissue, so it cannot be compared against a tissue median,
  and no genomics, so it cannot be classified as a carrier. Counting it as a
  "model" in q3 would mean counting something the lab's own registry does not
  recognise.
- **What is lost:** its sotorasib AUC of 0.380 is the most sensitive result in
  the database. If it is a real unregistered model, that is a genuine finding
  being set aside. It appears only in R2026.2 and was never re-released, and
  "999" reads like a placeholder, but none of that is conclusive.
- **Trade-off:** one rule — *only registered models count* — applied identically
  in all three queries, at the price of discarding two possibly-real results.

### S3: Some rows are stored twice

- **Decision:** `SELECT DISTINCT` over the normalized columns, before ranking.
- **Evidence:** ORG-BR-836/alpelisib/R2026.3, ORG-OV-176/5-FU/R2026.2 and
  ORG-LU-631/alpelisib/R2026.1 each appear twice with identical values. The
  first two are current records, so without this q1 returns two rows for one
  pair and q3 double-weights those models in the median.
- **Why it is safe:** the rows are indistinguishable in every column. Nothing
  is chosen and nothing is lost.

### S4: Two rows in one release disagree, and one of them is identifiable

- **Decision:** keep the row whose AUC matches what the reference curve
  predicts for that row's IC50. For ORG-LU-348/gemcitabine/R2026.3 that is
  **0.356**, not 0.566.
- **Evidence, four independent lines:** both rows carry the *same* IC50
  (0.01834), so at least one AUC does not belong to it; the curve predicts
  0.3557 and the candidates sit 0.0003 and 0.2103 away; for 0.566 to be right
  the IC50 would have to be ≈0.12 µM, seven times what is stored; and the
  model's own history (0.310 → 0.289) fits 0.356, while 0.566 would be a jump
  of +0.277 when only 3 of 209 release-to-release changes exceed 0.15.
- **The curve is fitted only on rows that are not themselves suspect** — valid
  AUC, not part of a conflicting duplicate. This was a correction: fitted on
  everything, gemcitabine's r is 0.934, dragged down by the very row being
  judged. On the screened reference set the weakest correlation across all ten
  compounds is r = 0.99983.
- **What this does not claim:** the two rows share an IC50, so the
  discriminator is the population curve, not anything internal to the row.
- **Why not quarantine it:** nulling the AUC (keeping the pair but excluding it
  from the median) is the defensible alternative and costs almost nothing here
  — gemcitabine's median moves 0.4500 vs 0.4510. Refusing to choose when four
  independent checks agree discards information rather than protecting against
  anything.
- **Alternative considered and rejected:** letting `ROW_NUMBER()` pick
  arbitrarily. With no tiebreak the output is non-deterministic — `q1.csv`
  would differ between runs on identical data — and the conflict would be
  invisible.

### S5: An impossible value reaches a current record

- **Decision:** null the offending field; keep the row and its valid fields.
- **Evidence:** ORG-LU-537/oxaliplatin's current record has IC50 = −0.5 µM. A
  concentration cannot be negative. Its AUC of 0.562 implies ≈3.5 µM, sitting
  between its March (4.203) and June (2.708) measurements, so the AUC behaves
  like a real measurement and only the IC50 field is corrupt.
- **Why not drop the pair:** oxaliplatin would lose a model from q3 (51 → 50)
  despite the model having been tested and having a valid AUC.
- **Why not impute ≈3.5 µM:** that is a computed guess presented as a
  measurement. q4 records both the raw −0.5 and the AUC-implied value, so the
  lab knows what to refit; the results table does not carry an invented number.
- **Why no `qc_note` column on q1:** the correction is recorded in q4 with the
  raw value, and q1 stays a clean results table.

### S6: Which models define "the median for their tissue"

- **Decision:** every registered model of that tissue with a current sotorasib
  result — 4 to 15 models per tissue.
- **Why not carriers only:** it is self-referential. For *n* values the count
  strictly below their own median is at most ⌊n/2⌋, so with 2 colorectal, 5
  lung and 1 pancreatic carrier **at most 3 of the 8 could ever be flagged**,
  no matter how well sotorasib works. The observed answer under that definition
  is exactly 3. A stress test makes it concrete: give every carrier a superb
  response (AUC 0.05–0.15) and the tissue-median definition flags 8 of 8 while
  the carriers-only definition still flags 3. It also makes ORG-PA-128 — the
  sole pancreatic carrier and the most sensitive pancreatic model in the
  dataset — its own median, and therefore a non-responder.
- **Sensitivity check:** the fair objection to the tissue median is that
  carriers sit inside their own reference. Measured, that shifts each median by
  ≤ 0.0025 against responder gaps of ≈0.4, and a non-carrier reference returns
  **the same six models**. The result does not depend on the choice.
- **One row per model:** ORG-LU-430 has G12C recorded twice (VAF 0.344 and
  0.535); the model qualifies on its highest call, and q4 reports the
  disagreement.

### S7: What "tested" and "censored" mean in the summary

- **Decision:** both come from the model's current record, one value per model.
- **Why not "censored in any release":** 11 pairs changed censoring status
  between releases, and 10 of them sit at AUC 0.74–0.81, right at the threshold
  where a curve crosses or fails to cross 50% at the top dose. Counting those
  as censored inflates the numbers with threshold noise. The eleventh,
  ORG-CR-202/sotorasib, changed genuinely (0.84 censored → 0.41), and its own
  adagrasib result agrees — counting its superseded March value would report a
  G12C responder as resistant.
- **Why median AUC rather than median IC50:** 248 of 722 rows carry a censored
  IC50, which is the top tested dose rather than a measurement.
- **Worth revisiting with more information:** averaging each model's AUC across
  releases before taking the median would use all the data, and would be right
  *if* releases are independent repeat experiments. Nothing in the packet says
  whether they are re-runs or re-analyses of the same raw data, and if they are
  re-analyses, averaging a corrected value with the value it corrected is
  simply wrong. Left as current-record-only, and worth one question to the lab.

### S8: Data-quality rules are written for the schema, not for the answers

- **Decision:** duplicate detection runs over all six tables at their stated
  grain — `drug_response`, `variants`, `models`, `copy_number`, `expression`,
  `patients` — even though four of them are clean.
- **Why:** the first version had a branch only where a finding was already
  known: conflicting duplicates for `copy_number` because ORG-BR-333 is one,
  exact duplicates for `variants` because ORG-LU-371 is one. No output was
  wrong, but the rules had been shaped around the answers they were supposed to
  discover, which is the thing the rule-based approach exists to avoid. The
  verification script now asserts the expected count for every table including
  the zeros.
- **`models` earns its place** even at zero findings: a duplicate `model_id`
  would silently fan out every join in q1–q3.
- **The same mistake recurred in the same-patient check**, and was found the
  same way. The original rule fired when two models from one patient shared
  *no* mutation. That caught PT-10036 and PT-10373 but missed PT-10644, whose
  two PDAC models carry different KRAS codon-12 alleles and different TP53
  hotspots while sharing SMAD4 D351H — one shared passenger was enough to pass
  a rule built around "shares nothing". Sharing a gene but not its allele is
  the harder contradiction for truncal drivers, so
  `same_patient_conflicting_allele` now tests for that directly, and the
  zero-shared rule names each pair's diagnoses: PT-10036's two models are
  adenocarcinoma and squamous, where independent primaries is an ordinary
  explanation and the old blanket wording ("truncal drivers would normally
  match") overstated the case.
- **Tiers:** `breaks` (30 rows) distorts q1–q3; `error` (31) is an objective
  defect those queries do not read; `review` (15) is biologically odd and needs
  a human; `info` (3) is context, not a defect. `handled_in_queries` separates
  the 30 findings the queries correct from the 49 that remain open.

### S9: Portability was designed in, and one gap could not be closed

- **Decision:** avoid every DuckDB-only construct the queries could do without,
  and document the one that remains.
- **Avoided:** `count_if`/`COUNTIF`, `regexp_matches`/`REGEXP_CONTAINS`,
  tuple `IN (SELECT ...)`, `SELECT * EXCLUDE`, `to_json()`, and `REGR_SLOPE`
  (replaced by `COVAR_POP`/`VAR_POP`, which both dialects have). `QUALIFY`
  works in both and is kept.
- **Not closable:** `median()`. BigQuery has no `MEDIAN`, DuckDB rejects
  BigQuery's `PERCENTILE_CONT(x, 0.5) OVER ()`, and BigQuery has no
  `WITHIN GROUP`. Two of four queries need a one-function edit.
- **Verified equivalent:** the portable formulation was tested against the
  original and returns identical results.

### S10: The output has to be reproducible, and at first it was not

- **Decision:** a deterministic `ORDER BY` in every file, and an `ORDER BY`
  inside every `STRING_AGG`.
- **Evidence:** before this, two consecutive runs on identical data produced
  different `q4.csv` files. The findings were the same, but `STRING_AGG`
  without `ORDER BY` leaves aggregation order unspecified, so detail strings
  varied. Three consecutive runs are now byte-identical.
- **Why it matters:** diffing output across releases is the main reason to
  write these results to CSV at all, and it is useless if the file churns on
  its own.

---

## Open-problem decisions (Challenge 3)

`data/open_problem/` is independent of the Challenge 2 database, and almost
independent of the Challenge 1 plates — **except on one plate, and that
exception is useful.** The working is in `open_problem/notes.md`; the scripts
in `open_problem/analysis/` reproduce every number, and
`open_problem/make_figure.py` derives the figure from the CSVs rather than
from values held in code.

The central constraint is that all 8 compounds ran on the same plate, from the
same cell suspension, on the same detector, on the same day. Any plate-shared
cause must therefore move all 8, and only a target-specific cause moves one.
That rule does most of the elimination below — and **O4** is where it runs out.

| # | Decision | Verified by |
|---|---|---|
| **O0** | Run R3 is the same plate as Challenge 1's MC384-10235; use the overlap to validate my own pipeline | all 8 compounds agree with `run_history.csv`, after a rotation the packet never records |
| **O1** | R1 is not a usable baseline; the spring number is R2's **60.6 nM**, not 4 nM | Z' 0.36, the only run failing current QC; disagrees with R2 in *both* directions |
| **O2** | Censored (`>`) IC50s are never averaged or used in fold arithmetic | 3 of 8 compounds are `>` in all four runs; trametinib's shift is a bound, **>=16.5x** |
| **O3** | A variant called on a handful of reads is not evidence | ARID1A p.Q1306fs is **1 alt read at 40x**; NOTCH1 p.A465T is 3 at 150x |
| **O4** | The mechanism is reported as moderate confidence, with two causes left open | the internal-control rule is structurally blind to a one-compound cause |

### O0: Run R3 *is* MC384-10235, which validates the Challenge 1 pipeline

- **What I observed:** `run_history.csv`'s autumn run **R3** and Challenge 1's
  plate **MC384-10235** are the same physical plate — same model
  (ORG-CR-031), same barcode, same read date (2026-11-06), same layout. The
  packet therefore hands me a reference analysis of a plate my own pipeline
  builds from raw RLU, which is an end-to-end check against numbers the
  pipeline never sees.
- **Confirmed independently of the metadata:** the two packets agree through
  the wet-lab record, not just the barcode. Challenge 1's bench note (2 Nov,
  EH) says 10235 was seeded *"from the P17 flask, the one Raj split 1:6 last
  week"*; Challenge 3's `culture_log.csv` records P17 split **1:6 on 26 Oct by
  RS**, noted *"Very dense, faster than usual"*. Same material, same passage —
  and that is the passage whose growth anomaly is the third evidence line in
  **O4**.
- **What I chose:** treat it as exactly that, and report the comparison.

| | my pipeline | `run_history.csv` R3 |
|---|---|---|
| Z′ | 0.777 | 0.78 |
| vehicle mean RLU | 250,820 | 250,800 |
| trametinib | **>1 µM**, Emax 51.7%, AUC 0.923 | **>1 µM**, Emax 53.1%, AUC 0.925 |
| gemcitabine | 0.0406 µM, Emax 18.8% | 0.0444 µM, Emax 20.8% |
| paclitaxel | 0.0172 µM, Emax 35.5% | 0.0179 µM, Emax 36.4% |
| all 8 compounds | every censoring qualifier (`>1`, `>10`, `>30`, `=`) matches | — |

- **Agreement:** Emax within 0.5–2.6 points and AUC within 0.011 across all
  eight. The residual differences are my fitting choices (**D15** absolute
  IC50, **D20** observed-median AUC), not disagreement about the data.
- **Why this is worth more than a sanity check:** this plate was read 180° out
  (**D1**) and `run_history.csv` records no such thing. The pipeline detects
  the rotation from the control wells alone and corrects it before joining the
  layout. Had it not, row A's trametinib wells would carry row P's
  osimertinib readings and **none** of the eight rows above would line up. The
  agreement is simultaneous evidence that the rotation call is right and that
  the whole chain — parse → rotate → normalize → QC → fit — reproduces an
  independent analysis.
- **Consequence for Challenge 3:** Ana's autumn result does not rest on the
  lab's own analysis. I reproduced the trametinib resistance from the raw
  export independently, which is why the memo treats the autumn measurement as
  high confidence.

### O1: The 4 nM headline came from the weakest plate

- **Decision:** drop R1 from the spring baseline. The defensible spring IC50 is
  R2's **60.6 nM**, and the discordance is **>=16.5x**, not 280x.
- **Evidence it is noise and not a trend:** R1 and R2 are the same cells two
  passages apart, and they disagree in *both* directions — trametinib 0.06x
  and oxaliplatin 0.75x, but gemcitabine 4.48x and 5-FU 2.49x. A real
  biological shift moves one way; scatter moves both.
- **QC history:** R1's Z' of 0.36 passed the v1.2 rule in force at the time
  (pass if >= 0.3) and fails the v1.4 rule now (pass if >= 0.5). It is the only
  one of the four runs that today's bar would reject.
- **Alternative rejected:** pooling R1 and R2 as a geometric mean, which is
  what my first pass did. It raises the headline to >=68x — that is, it makes
  the finding look *stronger* by including a plate we do not trust. The
  `>=68x` and `>=281x` lines in `analysis/step2_internal_controls.py` are left
  in place, marked superseded, because they are part of the working.
- **What is lost:** the 4 nM figure is the number the partner acted on. Saying
  it should never have been the headline is a correction we have to make
  ourselves, and the memo makes it.

### O2: Censored values are bounds, not measurements

- **Decision:** `>`-qualified IC50s are excluded from every fold-change. Emax
  carries the argument instead, since it needs no curve fit and is never
  censored.
- **Why it matters:** sotorasib, olaparib and osimertinib are `>` in all four
  runs, so their fold-changes are *uninformative*, not reassuring. This is why
  the memo says "co-plated compounds moved <= 2.3x" rather than "the other
  seven were normal" — only four of the seven can be compared at all.
- **Consequence for the headline:** trametinib's autumn IC50 is `>1 uM`, so
  **>=16.5x** is a lower bound and is written that way everywhere, including
  the arrowhead in the figure.
- **Continuous with Challenge 1:** the same rule as **D15** and **D18** —
  never extrapolate past the top dose, and never let a bound masquerade as a
  point estimate.

### O3: Two variant calls that were nearly the answer

- **Decision:** ignore ARID1A p.Q1306fs and NOTCH1 p.A465T.
- **Evidence:** ARID1A is a frameshift in a tumour suppressor appearing only at
  P17 — mechanistically seductive, and it rests on **one alt read at 40x
  depth**. NOTCH1 p.A465T is 3 reads at 150x. Neither is distinguishable from
  sequencing error.
- **How it was caught:** by printing depth beside VAF rather than reading VAF
  alone. On VAF alone (0.025 and 0.02) both look like small real subclones.
- **The contrast that makes MAP2K1 credible:** it moves 0.04 → 0.28 on calls
  of 550× and 571× depth, while the six variants seen at both passages all
  hold to ±0.02 (APC, FBXW7, KRAS, PIK3CA, SMAD4, TP53).

### O4: Where the argument stops

- **Decision:** name MAP2K1 p.Q56P as the hypothesis, not the conclusion, and
  keep two causes explicitly open — a degraded trametinib stock, and a
  dispensing fault on that one channel.
- **Why those two survive:** they are the only causes that are inherently
  specific to one compound, which is exactly what the internal-control rule
  cannot see. The packet holds no stock lot, aliquot or freeze–thaw records,
  so neither can be tested from the data at all.
- **What supports the mutation (three independent lines):** it is the only
  variant that moved, and it sits in the drug's own target; the autumn plateau
  (42–47% killed) matches the sensitive fraction implied by the VAF (~44%);
  and growth accelerated through the autumn to 3.87 days/doubling at P18, the
  fastest in the whole record. Both growth observations predate any suspicion
  of resistance — RS flagged it in the messages on 27 Oct, and the P18 split
  was logged on 5 Nov, the day before R3 was read.
- **Where those lines are weak, stated rather than smoothed:** the second line
  is loose at the spring end (17% observed against ~8% predicted, small
  numbers either way), and the 2×VAF conversion assumes heterozygous and
  diploid at this locus with no copy-number data in the packet to check it.
- **How it is reported:** autumn measurement high confidence, model has changed
  reasonably high, mutation as the cause **moderate and not proven**. The memo
  states all three separately rather than collapsing them into one number.

---

## Problems found but not fixed

| Problem | Where | Affects reported results? | What I'd do |
|---|---|---|---|
| Multichannel was sticking during CTG addition; replicate rows of the same compound disagree badly — SN-38 rows E and F are dosed identically yet their median viabilities are **64.8% and 41.2%**, a **23.6 point** gap (median raw RLU 147,412 vs 95,772) | MC384-10237, bench notes Sat 11/7 | **Yes** — inflates variance and distorts this plate's fits | The check **is** implemented twice, independently — `qc.py::_replicate_disagreement` from transformed wells and `verification.py::replicate_rows_disagree` from the raw grid, which agree to 0.05 points — but neither fires here: 23.6 sits just under the `replicate_row_max_gap_pct: 25` gate. The near miss is **reported rather than hidden**: the plate's `uneven_reagent_dispense` flag carries the measured gap, both row medians and the gate it fell under, so a reader sees 23.6-against-25 instead of an unexplained caveat. The plate fails on Z′ 0.193 regardless, so no reported number is affected — but it fails for the wrong reason. The gate was set by convention, not from the observed spread (the other six reads in this batch sit at 3.0–7.4 points, so 10237 is a 3× outlier the gate still misses). Retune it against that distribution so the dispensing fault is caught on its own evidence. I did not retune it here: a threshold tuned to make one plate fail, on one batch, is fitted to the plate rather than to the assay |
| Mycoplasma test still pending; flask looked cloudy before seeding | ORG-OV-019 / MC384-10238, bench notes Wed 11/4 | **Unknown** — contamination would invalidate the whole plate | Cannot be resolved from the data. Surface it as a caveat on every ORG-OV-019 result and block release until the result is in |
| LAYOUT-B provides only **one** vehicle well per row (col 1 rows A–H, col 24 rows I–P), so the per-row artifact test used in D10 rests on n=1 | `plate_layouts.xlsx` LAYOUT-B | Weakens detection, does not change values | The test gave contradictory verdicts on MC384-10236 rows E/F across its two reads, which is itself the evidence it is underpowered. Use a column-neighbour comparison for LAYOUT-B instead |
| Operator attribution conflicts between sources: the run sheet names RS for 10236/10237, the bench notes say EH seeded them and RS read them | `run_sheet.csv` vs `bench_notes.md` | No | Split the single operator field into seeded_by / treated_by / read_by. Recorded as-is for now with the discrepancy noted |
| LAYOUT-B has media-only background wells (cols 12–13); LAYOUT-A has none | `plate_layouts.xlsx` | Minor, systematic | Background subtraction is possible for B only. Skipped for consistency across layouts; revisit if background proves non-trivial |
| `OVRFLW` at F17/F18 sits mid-series, where viability should be high but not saturating, while other wells on the plate read up to 296,745 without overflowing | MC384-10233 | No (2 wells, excluded) | Worth asking the lab whether AUTO gain changed mid-plate |
| ORG-CR-013 is in the registry but was never plated in this batch | `model_registry.csv` | No | Nothing — not an error |
| Humidity pan nearly empty (incubator 3); −80 freezer B alarm with *"temps fine, nothing moved"* | bench notes 11/2 and 11/5 | No | The humidity note is the likely cause of D10 and is recorded there. The freezer alarm is genuinely noise |
| `ORG-LU-999` has two drug-response results and no row in `models` | `genomics.duckdb` | **Yes** — excluded from q1–q3 | Its sotorasib AUC 0.380 is the most sensitive in the database. Ask the lab whether it is an unregistered model or a placeholder. Cannot be resolved from the data: no tissue, no patient, no genomics, and it appears in one release only |
| `ORG-BR-333` / ERBB2 is stored as both **15 / AMP** and **2 / NEUTRAL** | `genomics.duckdb` `copy_number` | No — q1–q3 do not read copy number | This decides that breast model's HER2 status, which is clinically decisive, so it is the highest-priority item on the q4 worklist despite not touching any reported number. Needs the source call re-pulled, not a tiebreak rule |
| `PT-10644`'s two pancreatic models disagree on both truncal drivers (KRAS G12C+G12R vs G12V, TP53 Y220C vs R273H) while sharing SMAD4 D351H | `genomics.duckdb` `models` + `variants` | No | Two tumours from one patient normally share truncal drivers. Either a wrong `patient_id` or a sample mix-up. Reported as `review`; only the lab's records can settle it |
| Eight release groups carry drug results **released before the model was established** | `genomics.duckdb` | No | Either `established_date` is wrong or an ID was reused. Reported, not corrected — guessing which field is wrong would be inventing provenance |
| Eighteen `variant_class` labels contradict their own HGVS notation (every `*` filed as frameshift, every `fs` filed as nonsense) | `genomics.duckdb` `variants` | No — q1–q3 do not read `variant_class` | Systematic, so it is an annotation-pipeline bug rather than typing errors. Fix upstream; deriving the class from the notation in the query would paper over it |
| `ORG-LU-430`'s KRAS G12C is recorded twice with **VAF 0.344 and 0.535** | `genomics.duckdb` `variants` | Slightly — q2 reports the higher call | Both are far above the 0.10 threshold so the verdict is unaffected, but a 1.6× disagreement for one mutation in one model means two sequencing runs or two pipeline versions. Needs the source VCFs |
| VAF 1.3 (impossible), TPM −4.2 (impossible), 10 models with no variant rows, `ORG-OV-759` with no expression rows | `genomics.duckdb` | No | All reported by q4. The missing rows are the awkward ones: nothing distinguishes "sequenced, nothing found" from "never sequenced" |
| Trametinib stock age, lot and freeze–thaw history are recorded nowhere in the packet | `data/open_problem/` | **Yes** — one of the two causes left open in **O4** | A degraded stock, or a fault on one dispense channel, is the only class of cause that hits one compound and leaves the other seven intact — precisely what the internal-control rule cannot test. Pull the stock records and re-run with fresh compound (check 2 in `open_problem/memo.md`) |
| The frozen P4 vial has never been sequenced or screened | `culture_log.csv` | No — but the main recommendation rests on it | The memo predicts P4 is still sensitive. That is a prediction, not a measurement, and it is the whole point of check 2. If P4 is already resistant, the drift hypothesis is wrong |
| The 2×VAF → "% of cells carrying" conversion assumes heterozygous and diploid at the MAP2K1 locus | `sequencing_snapshots.csv` | Presentation only — panel B of the figure | No copy-number data exists in the packet to check it. ~56% should be read as "roughly half", not as a measured fraction. ddPCR with a copy-number control would settle it |
| Rack 2's vial labels were smudged and have never been checked against an identity fingerprint | `lab_messages.md`, 10/6 | No -- the live culture is confirmed by 4 germline SNPs and was thawed only once | The culture in question never came from rack 2, so a sample swap is dead as an explanation *here*. The rack is still mislabelled, and the next thaw from it is a real risk. Fingerprint those vials before using them |

---

## If I had more time

In priority order:

1. **Retune the replicate-agreement gate from the observed spread.** The rule
   exists and feeds the verdict, but at 25% it misses the one plate it was
   written for: MC384-10237's worst row gap is 23.6%, and the plate fails on
   Z′ instead. Healthy reads in this batch sit at 3.0–7.4%, so a gate in the
   mid-teens would catch the dispensing fault on its own evidence. I left it
   alone because setting a threshold from a single plate fits the threshold to
   that plate; with several batches I would set it from the distribution.
2. **Report how well each curve was actually fitted.** `dose_response` carries
   no goodness-of-fit measure at all, and **10 of the 40 fitted curves have a
   plateau the wells never reached** (`plateau_observed = false`) — so the
   table can carry a fitted floor nothing in the data supports, and a reader
   cannot tell a well-determined curve from a poorly-determined one. An RMSE
   or residual column would put that in the table rather than leaving it to
   `fit_note` and the pinned-parameter flag (**D18**). The matching addition
   is an interval on the IC50, **but it has to be labelled for what it
   measures**: these are technical replicates on one plate, so a bootstrap
   interval will look narrow and will describe **well-to-well noise, not
   biological repeatability**. An interval a reader mistakes for the second
   kind is worse than none, because it makes a single-plate result look
   reproducible.

   *Deliberately not on this list: multi-start optimisation.* `curve_fit` does
   run from a single seeded guess, which is a real theoretical risk. But the
   leave-one-out check says these fits are stable — dropping the most deviant
   well moves the IC50 by a median of **1.009×** and at worst **1.050×** — so
   nothing in this dataset suggests a curve settled in a bad optimum. I would
   add it when a fit looked suspect, not on principle.
3. **Split the operator field** into seeded / treated / read, which would
   resolve the conflict above instead of recording it.
4. **A plate-level reference control.** Nothing in this batch ties plates to a
   common baseline, so every cross-plate comparison rests on the assumption
   that vehicle wells are equivalent across plates — an assumption nothing
   here tests. The lab already has the habit for the *instrument*:
   `instrument_log.csv` shows reference-plate checks at 1.02× baseline in
   June and 0.61×/0.62× after the PMT swap, which is how a detector change
   was caught and quantified. The assay has no equivalent, so a plate that
   drifts biologically cannot be separated from one that drifts technically.
   A shared control line, seeded on every plate, would make that separable.
5. **Ask the lab three questions about `genomics.duckdb`** before trusting
   q3's summary further: are releases independent repeat experiments or
   re-analyses of the same raw data (S7 turns on this); what is `ORG-LU-999`;
   and which ERBB2 call for `ORG-BR-333` is correct. None can be answered from
   the data, and the first changes how the median should be computed.
6. **Declare the keys.** The database has no primary or foreign keys at all, so
   every integrity property q4 checks is one a constraint could have enforced
   at write time. In BigQuery, which has no enforced constraints either, the
   equivalent is an assertion step in the load job that fails the release
   rather than publishing a table q4 then has to find the problems in.
7. **Make the bench-note triage a gate.** Today it is advisory; it should block
   a release when a note matches a category that has no corresponding
   annotation, so an unread note cannot pass silently.
8. **Challenge 3's next steps are experiments, not code.** They are in
   `open_problem/memo.md`: three checks in priority order, each written with
   the result that would change the conclusion. The one engineering item is
   the discordance gate sketched in `open_problem/prevention.md` — block a
   nomination when a model has fewer than two QC-passing runs in a 90-day
   window, or when its measured IC50s spread wider than 3×. Building it means
   re-evaluating QC **at query time** rather than trusting a stored verdict,
   which is the same rule-versioning problem as **D17**: R1 passed under v1.2
   and fails under v1.4, and only a re-evaluated gate notices.

### On the app specifically

**The app is interactive to read and not to act on, and closing that gap is
the thing I would do first.** Every chart is Plotly (`app/charts.py`), so a
scientist can already hover a well on the plate heatmap, zoom a dose-response
curve and read a value straight off it — but to *do* anything about that well
they must leave the chart and find it again in a `selectbox`. Reading happens
on the figure, acting happens in a dropdown, and the gap between the two is
exactly where the wrong well gets picked. This is wiring rather than a
redesign: `streamlit==1.40.2` already ships `st.plotly_chart(..., on_select=)`,
and the exclusion path behind it (preview, reason, ledger append, rebuild)
would not change at all. Items 1, 2 and 4 below are that same idea in three
places.

The rest, ordered by what a working scientist would feel first. Every one is an
event type or a widget on machinery that already exists. Two earlier entries
have since been built — flagging (**A16**) and multi-well exclusion (**A13**).

| # | What to add | Why it matters |
|---|---|---|
| 1 | **Click the well on the heatmap to exclude it** | You spot an outlier on the plate map, then have to find it again in a dropdown. The eye has already done the work; the hand should not repeat it. Wrong-well selection is the likeliest data-entry error here and this removes the step where it happens |
| 2 | **Draw the preview, don't only tabulate it** | Preview reports the before/after numbers but not the shape. Overlaying the two curves would show *how* the fit moved, which is what tells a scientist whether the exclusion fixed a point or bent the curve |
| 3 | **Surface refused replay events in the app** | A refused edit raises a flag and is counted in the CLI summary, but someone who only ever opens the app has to notice a flag to find out their edit did not apply. It should say so where they made it |
| 4 | **Undo straight from the audit trail** | Restoring a well means switching tabs and re-identifying it. The row that records the edit is where the person is looking when they decide to reverse it |
| 5 | **A reviewable QC override** | A plate that fails is failed; a human who disagrees must edit `config/mappings.yaml` and rerun. That is auditable but slow, and it pushes a scientific judgment into a config file. An override event — reason required, flagged, never silent — belongs in the ledger |
| 6 | **Real authentication, and a lock on the ledger** | The identity is self-attested and one process appends without a lock. Together these make the audit trail an honest record of a cooperative lab, not evidence against a hostile one, and they are what must change before a second person uses it |
| 7 | **Let a re-read shed exclusions that were about the old read** | A hand exclusion follows the plate, so it applies to every read of it, including a re-read uploaded later (A14). Right for a cracked well, wrong for a read artefact the re-read fixed. Recording which read an exclusion was made on, and asking on upload whether to carry it over, would close it |
