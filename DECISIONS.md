# Decision Log

Judgment calls about the data and the design, recorded as I made them.

Findings came from `exploration/explore_data.py`, a read-only script that walks
every raw input and compares what the data shows against what the paperwork
claims. It reported **54 findings** (17 ERROR, 24 WARN, 13 INFO). Reproduce with:

```bash
docker compose run --rm pipeline python exploration/explore_data.py
```

Entries marked **(planned)** are decided but not yet implemented; they are
updated as the pipeline is built.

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
- **Where it's handled:** `pipeline/parse_reader.py` (planned), logged as a
  correction.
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
- **Where it's handled:** `pipeline/parse_reader.py` (planned); the superseded
  read is loaded but flagged, not deleted.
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
- **Where it's handled:** `pipeline/parse_run_sheet.py` (planned).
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
- **Where it's handled:** `pipeline/parse_run_sheet.py` (planned).
- **How a scientist can see it:** a `corrections` row per resolved date naming
  the instrument timestamp used as the tiebreaker.

### D5: Identifiers deviate from the canonical format on almost every row

- **What I observed:** 11 format violations across `run_sheet.csv`. Barcodes:
  `mc384-10234` (case), `MC384 10235` (space), `MC38410236` (no separator),
  `MC384-10237 ` (trailing space). Models: `org_lu_22` (underscores and
  unpadded), `ORG-CR-31` (unpadded), `ORGPA007` (no separators). Layouts: `A`,
  `Layout A`, `B`, `layout b`.
- **What I chose and why:** canonicalize all three to the formats in
  `docs/data_guide.md` — strip non-alphanumerics, upper-case, zero-pad the
  numeric suffix to three digits, re-insert separators. Each canonicalization
  is logged. Where the result is not in the registry the row is **not**
  silently accepted (that is what caught D3).
- **Where it's handled:** `pipeline/identifiers.py` (planned).

### D6: Concentration units are inconsistent, including two different "micro" characters

- **What I observed:** `plate_layouts.xlsx` uses four unit spellings in LAYOUT-A
  alone: `nM`, `uM`, `µM` (U+00B5 MICRO SIGN) and `μM` (U+03BC GREEK SMALL
  LETTER MU, on the olaparib row). The two mu characters are visually identical
  but are different code points.
- **Why it matters:** a plain `== "µM"` comparison silently misses the olaparib
  row, which would then be dropped or mis-scaled by a factor of 1,000.
- **What I chose and why:** normalize every concentration to **micromolar
  (µM)**, mapping both mu code points to ASCII `u` before comparison, and fail
  loudly on any unit the converter does not recognise rather than defaulting.
- **Where it's handled:** `pipeline/units.py` (planned), with a test covering
  both mu characters.

### D7: The same compound appears under several names

- **What I observed:** `Trametinb` (misspelled, LAYOUT-A row A), `Gemcitabine `
  (trailing space), `osimertinib` (lower-case while every other entry is
  capitalized), and `5-FU` in LAYOUT-A versus `5-Fluorouracil` in LAYOUT-B for
  the same drug. Trametinib and olaparib appear in both layouts.
- **What I chose and why:** an explicit alias table mapping every observed
  spelling, plus the three-letter plate-map codes, onto one canonical name.
  Unknown spellings raise rather than pass through, so a new typo is caught
  instead of creating a phantom compound. Without this, `5-FU` and
  `5-Fluorouracil` become two compounds and their results never combine.
- **Where it's handled:** `pipeline/compounds.py` (planned).

### D8: The two layouts run their dilution series in opposite directions

- **What I observed:** LAYOUT-A's notes say *"Highest concentration in the
  FIRST column of each block (col 3 and col 13), then stepping down."*
  LAYOUT-B's say *"LOWEST concentration in the first column of each block (col
  2 and col 14); concentration increases left to right."* Both are confirmed by
  the data: on MC384-10233 column 3 reads 83,748 against 236,602 at column 12,
  while on MC384-10238 column 11 reads 40,984 against 153,534 at column 2.
  Separately, **palbociclib uses a 1:2 dilution while every other LAYOUT-B
  compound uses 1:3**.
- **Why it matters:** this is the most dangerous trap in the dataset. Assuming
  one direction produces curves that still look plausible but have the
  concentration axis reversed, so every LAYOUT-B IC50 would be wrong without
  anything obviously breaking. A hardcoded dilution ratio would likewise
  corrupt only palbociclib.
- **What I chose and why:** read direction and dilution factor per compound
  from the sheet; never assume. The pipeline additionally verifies that signal
  falls at the end of the block it believes is the top dose, and flags the
  plate when it does not (this is what caught D1).
- **Where it's handled:** `pipeline/parse_layouts.py` (planned).

### D9: The reader writes two different non-numeric tokens, meaning different things

- **What I observed:** `OVRFLW` at MC384-10233 wells **F17 and F18**, and `-`
  at MC384-10238 well **K7**.
- **What I chose and why:** treat them differently, because they mean different
  things. `OVRFLW` means signal exceeded the detector range, which is real
  information: the well was at least as bright as the maximum, i.e. essentially
  no killing. `-` is a measurement failure carrying no information. Both are
  excluded from curve fitting, both get a `corrections` row, but the recorded
  reason differs. Neither is coerced to zero — treating an overflow as zero
  would invert its meaning entirely.
- **Where it's handled:** `pipeline/parse_reader.py` (planned), with a parser
  test for both tokens.

### D10: Row P of MC384-10234 is a plate artifact; row O of the same plate is real biology

- **What I observed:** row P's median is **111,452** against a plate median of
  207,236 (54%). Critically its own **vehicle** wells read 157,764 against a
  plate vehicle median of 222,903 (71%). Row O is also low (165,054, 80%) but
  its vehicle wells are normal. `bench_notes.md` (Mon 11/2, JK): *"Row P of
  10234 looked dry when I checked at 5pm, the plate was on the bottom shelf
  right next to the fan."*
- **What I chose and why:** exclude row P, keep row O. The discriminator is
  that **a drug cannot dim the vehicle control wells**: if a row's own DMSO
  wells are depressed, the cause is physical. Row O is the osimertinib pair and
  ORG-LU-022 is an EGFR L858R line, so a strong response there is exactly what
  the biology predicts. Excluding both rows would throw away a true result;
  excluding neither would report a dried row as drug response.
- **Three further checks, all run against the data:**
  1. *Row P's vehicle deficit is unique to row P.* Every other row's vehicle
     median sits between 0.93x and 1.13x the plate median; row P is at
     **0.708x** (157,764 vs 222,903), against a 0.80 threshold
     (`row_vehicle_artifact_fraction`). It is not a marginal call.
  2. *The matched-dose comparison.* Rows O and P are replicate osimertinib
     rows at identical concentrations. Row P reads lower at **all 10 of 10**
     doses, mean **23.0 pp**, worst **42.8 pp**. Replicate rows should be
     exchangeable; a one-sided deficit at every dose is an artifact
     signature, not scatter. The deficit is small at the top dose (+5.1 pp,
     where both rows are at the floor) and large at the bottom (+42.8 pp),
     i.e. proportional signal loss — which is what fewer live cells and so
     less ATP looks like, and what drying would produce.
  3. *Excluding it tightens QC.* Vehicle CV falls **11.0% -> 8.2%** and Z'
     rises **0.654 -> 0.742** when row P is dropped.
- **The honest limit of the anchor argument.** Row P's two dried vehicle
  wells do drag the 100% anchor down, but only from 227,480 to 222,903 —
  a **2.0%** shift. That biases every viability on the plate upward
  slightly, so it is a real reason to exclude; it is not on its own a
  decisive one. The case rests on the bench note plus checks 1 and 2.
- **This is a judgement call.** A reasonable analyst could keep-and-flag
  instead. What tips it to exclusion is the combination: a cause recorded at
  the bench *before* anyone looked at the numbers, a one-sided direction, and
  contaminated anchors. Any one alone would have justified only a flag.
- **Scope:** the exclusion is keyed to plate MC384-10234 only. Row P on other
  plates is healthy and stays in.
- **Where it's handled:** `config/annotations.yaml` (the claim),
  `pipeline/verification.py::row_vehicle_depressed` (the check),
  `pipeline/transform.py::build_plate` (applies it only if the check passes).
- **How a scientist can see it:** the 24 wells stay in `well_reads` marked
  excluded and never deleted, with a `corrections` row carrying the bench-note
  quote and the measured numbers, so a reviewer can recompute with them
  included. They are visible on the app heatmap with the exclusion reason.
- **I initially got this wrong, twice.** The first version excluded on the
  bench note alone. The second added the verification check but a variable
  shadowing bug in `row_vehicle_depressed` made the well lookup always come up
  empty, so the check silently returned `passed=False` for every plate and row
  P was *not* excluded — the pipeline raised an `exclusion_unverified` flag
  instead. The flag is what caught it.

### D11: Plate MC384-10239 was never read

- **What I observed:** on the run sheet with seeding date 2026-11-03, empty
  treated and read dates, comment *"dropped plate during transfer - discarded"*,
  corroborated by `bench_notes.md` (Wed 11/4, RS). No reader export exists.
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
- **Where it's handled:** `pipeline/annotations.yaml` (planned).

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
- **I initially got this wrong:** my first pass recorded the out-of-order rows
  as a cosmetic nuisance and missed the temporal-validity question entirely.

### D14: A plate that fails QC is recorded, not deleted

- **What I observed:** two reads fail the QC gate. MC384-10237 (ORG-BR-045)
  has **Z' 0.193** and vehicle CV 25.1%; the superseded cold read of
  MC384-10236 has **Z' 0.184** and CV 25.8%. Both are far below the v1.4
  threshold of 0.5.
- **What I chose and why:** a failed plate contributes **no numbers** to any
  curve, but it is never dropped from the database. Its wells and its
  `plate_qc` row are kept with the FAIL verdict and the reason string, and a
  `dose_response` row is still written for every model x compound with
  `fit_status = 'excluded_plate_failed'` and IC50, Emax and AUC left NULL.
  The alternative — writing no row at all — makes a **failed** assay
  indistinguishable from one that was **never run**, which is the more
  damaging ambiguity: a reader querying for ORG-BR-045 + trametinib would get
  an empty result either way and could not tell whether to go and look for
  the data or to go and re-run it.
- **Flagged-but-passing is a different case.** MC384-10238 carries an
  unresolved contamination flag but passes QC (Z' 0.812), so it **does** feed
  curves, with `contamination_unresolved` carried on every one of its result
  rows. Failing QC suppresses numbers; a flag travels with them.
- **Re-screen recommendation:** **ORG-BR-045 should be re-screened against all
  eight compounds on a fresh plate.** The failure is plate-level — a Z' of
  0.193 means the vehicle and kill populations overlap, so nothing on that
  plate is interpretable — and it says nothing about the model or the
  compounds. The superseded MC384-10236 cold read needs no re-screen: the
  same plate was re-read warm 33 minutes later and that read passes
  (Z' 0.746), so the data already exists.
- **Where it's handled:** `pipeline/qc.py::assess` (verdict),
  `pipeline/fit.py` (the gate, logging event
  `plate_failed_excluded_from_curves` with the per-curve re-screen
  recommendation), `pipeline/database.py` (the NULL-valued rows).
- **How a scientist can see it:** `SELECT * FROM dose_response WHERE
  fit_status = 'excluded_plate_failed'` lists exactly what needs re-running,
  and joins to `plate_qc` for the reason.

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

---

## Problems found but not fixed

| Problem | Where | Affects reported results? | What I'd do |
|---|---|---|---|
| Multichannel was sticking during CTG addition; replicate rows of the same compound disagree badly — SN-38 rows E and F read 112,891 vs 72,716 (a 55% gap) | MC384-10237, bench notes Sat 11/7 | **Yes** — inflates variance and distorts this plate's fits | Add replicate-row agreement as a QC metric and fail the plate on it. Currently expected to fail on Z′ anyway, so results are flagged, just not for this specific reason |
| Mycoplasma test still pending; flask looked cloudy before seeding | ORG-OV-019 / MC384-10238, bench notes Wed 11/4 | **Unknown** — contamination would invalidate the whole plate | Cannot be resolved from the data. Surface it as a caveat on every ORG-OV-019 result and block release until the result is in |
| LAYOUT-B provides only **one** vehicle well per row (col 1 rows A–H, col 24 rows I–P), so the per-row artifact test used in D10 rests on n=1 | `plate_layouts.xlsx` LAYOUT-B | Weakens detection, does not change values | The test gave contradictory verdicts on MC384-10236 rows E/F across its two reads, which is itself the evidence it is underpowered. Use a column-neighbour comparison for LAYOUT-B instead |
| Operator attribution conflicts between sources: the run sheet names RS for 10236/10237, the bench notes say EH seeded them and RS read them | `run_sheet.csv` vs `bench_notes.md` | No | Split the single operator field into seeded_by / treated_by / read_by. Recorded as-is for now with the discrepancy noted |
| LAYOUT-B has media-only background wells (cols 12–13); LAYOUT-A has none | `plate_layouts.xlsx` | Minor, systematic | Background subtraction is possible for B only. Skipped for consistency across layouts; revisit if background proves non-trivial |
| `OVRFLW` at F17/F18 sits mid-series, where viability should be high but not saturating, while other wells on the plate read up to 296,745 without overflowing | MC384-10233 | No (2 wells, excluded) | Worth asking the lab whether AUTO gain changed mid-plate |
| ~~Change log rows out of chronological order~~ | — | — | **Reclassified — see D13.** I first called this cosmetic. It is not: it is a parsing trap, and the change log also governs whether a layout may be applied to a plate at all |
| ORG-CR-013 is in the registry but was never plated in this batch | `model_registry.csv` | No | Nothing — not an error |
| Humidity pan nearly empty (incubator 3); −80 freezer B alarm with *"temps fine, nothing moved"* | bench notes 11/2 and 11/5 | No | The humidity note is the likely cause of D10 and is recorded there. The freezer alarm is genuinely noise |
| My own exploration script reported two **false** prose-vs-plate-map mismatches (`Paclitaxel`/`PTX`, `5-Fluorouracil`/`5FU`) | `exploration/explore_data.py` | No — exploration only | The naive "first three characters match" heuristic is wrong because abbreviations are not prefixes. The pipeline uses the explicit alias table from D7 instead; the script is left unpolished as it is not a deliverable |

---

## If I had more time

In priority order:

1. **Replicate-row agreement as a first-class QC metric.** It is the only check
   that would have caught the MC384-10237 dispensing problem on its own,
   without the bench note.
2. **Propagate uncertainty into the results table.** IC50 point estimates
   without confidence intervals invite over-reading, particularly for the
   censored fits.
3. **Split the operator field** into seeded / treated / read, which would
   resolve the conflict above instead of recording it.
4. **A plate-level reference control.** Nothing in this batch ties plates to a
   common baseline, so cross-plate comparisons rest on the assumption that
   vehicle wells are equivalent across plates.
5. **Make the bench-note triage a gate.** Today it is advisory; it should block
   a release when a note matches a category that has no corresponding
   annotation, so an unread note cannot pass silently.
