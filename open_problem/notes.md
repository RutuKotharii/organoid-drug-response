# ORG-CR-031 — working notes

Working behind `memo.md`. Tables reproduce from `open_problem/analysis/`.

**TL;DR** — Two separate problems. **(A)** The 4 nM headline came from R1, a
Z'=0.36 plate that disagrees with R2 in *both directions* across several
compounds; the defensible spring figure is R2's **60.6 nM**. **(B)** Between P8
and P17, **MAP2K1 p.Q56P rose 4% → 28% VAF** while six other variants stayed
flat, and trametinib alone shifted **≥16.5×** while four unrelated compounds
moved 1.5–2.3×. Open confounders: trametinib stock / dispensing (T12, U1) and
seeding density (T4).

**Decision required:** which trametinib result is real; whether and how to tell
the partner before Thursday; what to run next.

**R3 is not just a row in a CSV — I rebuilt it from the raw export.** Autumn
run R3 is the same physical plate as Challenge 1's **MC384-10235**, so the
Challenge 1 pipeline reprocesses it from raw RLU and independently reproduces
`run_history.csv` on all eight compounds (Z′ 0.777 vs 0.78; trametinib `>1 µM`,
Emax 51.7% vs 53.1%; AUC 0.923 vs 0.925). It does so only after detecting,
from the control wells alone, that the plate was read **180° out** — something
`run_history.csv` never records. So the autumn resistance result is confirmed
outside the lab's own analysis, and the plate that produced it had an
orientation fault nobody logged. See **O0** in `DECISIONS.md`.

**Approach:**
1. Merge all five files into one timeline before forming a hypothesis.
2. List every candidate cause — technical, biological, process — before judging any.
3. Use one property of the experimental design to eliminate whole classes at once.
4. Test the surviving cause against data not used to build it.
5. Re-run the conclusion without the weakest plate.
6. State separately what the data shows and what remains inference.

---

## 1. Schematic of events

```
2026     Feb    Mar      Apr     May    Jun    Jul    Aug    Sep      Oct     Nov
          │      │        │       │      │      │      │      │        │       │
CELLS   P3─────P6──P7──P8─P9────P10────P11───P12────P13──P14─P15─────P16───P17─P18
        thaw    │       │  └────── maintenance 1:3, 18-28d gaps ─────┘    │     │
       (only    │       │            ~15 d/doubling                   1:6 │ 1:6 │
        thaw)   │       │                                        "much faster"
      ──────────┼───────┼──────────────────────────────────────────────┼─────┼───
SCREENS        R1      R2                                             R3     R4
             3.6 nM  60.6 nM                                       >1000   >1000
             Emax10%  Emax17%                                      Emax53% Emax58%
             Z' 0.36  Z' 0.71                                      Z' 0.78 Z' 0.69
             1000/well                                             2000/well
      ──────────┼───────┼──────────────────────────────────────────────┼─────┼───
SEQ           SEQ-P8                                               SEQ-P17
         MAP2K1 VAF 0.04                                      MAP2K1 VAF 0.28
            (~8% cells)                                          (~56% cells)

                 └──── ~7 MONTHS, NO SCREEN AND NO SEQUENCING ──────────┘
```

**Changes inside the gap:** Apr 14 maintenance schedule (short-staffed) · Jun 24
basal media M-1189→M-1260 · Aug 19 supplement B-2207→B-2291 · **Sep 8 SOP v4,
seeding 1000→2000** · **Sep 22 PMT replaced, reference plate −38%** · QC rule
v1.2 (Z'≥0.3) → v1.4 (Z'≥0.5) · and the cell population, untracked.

**Decisions on the record:** Apr 2 EH *"Average them?"* → JK *"lead with the March
number"* · **May 21 nomination to partner at 4 nM** · Oct 6 EH, smudged labels
rack 2, CR-031 beside CR-013, *"I think I sorted them out"* · Oct 27 RS *"growing
much faster than it used to"* · Nov 7 JK *"other drugs look about the same as
spring."*

Two things follow from the dates alone: the discordance existed **in April**, a
month before the nomination; and MAP2K1 was already detectable in the **March**
pellet.

---

## 2. Two gaps, not one

| gap | size | same cells? |
|---|---|---|
| **A. R1 vs R2**, within spring | 17× | yes — 2 passages apart, same density, same QC rule |
| **B. spring vs autumn** | ≥16.5× | no — 11 passages, ~7 months |

Separate explanations, and A decides which spring number baselines B.

### Gap A — R1 is a noisy plate

| compound | R1 | R2 | R1/R2 |
|---|---|---|---|
| trametinib | 0.00356 | 0.0606 | **0.06× — R1 far more potent** |
| gemcitabine | 0.13 | 0.029 | **4.48× — R1 far less potent** |
| 5-fluorouracil | 55.0 | 22.1 | **2.49× — R1 less potent** |
| oxaliplatin | 3.18 | 4.26 | 0.75× |
| paclitaxel | 0.0108 | 0.0104 | 1.04× |

R1 disagrees with R2 **in both directions** on three of five compounds. Two
passages cannot make one drug 17× stronger and another 4.5× weaker — that is
scatter, not biology. R1 also carries the worst Z' in the file (0.36) and is the
only plate failing the current v1.4 rule.

**Defensible spring baseline: R2 — 60.6 nM, Emax 17%, Z' 0.71.**

### Gap B — re-baselined on R2

| compound | R2 | autumn mean | fold |
|---|---|---|---|
| **trametinib** | 0.0606 | >1 | **≥16.5×** |
| oxaliplatin | 4.26 | 9.85 | 2.31× |
| gemcitabine | 0.029 | 0.055 | 1.89× |
| paclitaxel | 0.0104 | 0.0184 | 1.77× |
| 5-fluorouracil | 22.1 | 34.1 | 1.54× |

**Shared technical envelope: 1.5–2.3×. Trametinib: ≥16.5×.** Every number quoted
later comes from these two tables.

---

## 3. Candidate causes

**Instrument** — T1 PMT replacement · T2 noise floor/saturation · T3 software update
**Assay** — T4 density 1000→2000 · T5 assay duration · T6 dose ladder/censoring · T7 layout or well-mapping error · T8 analysis fit · T9 QC threshold moved
**Reagent** — T10 media lot · T11 supplement lot · **T12 trametinib stock degraded**
**Culture/identity** — C1 sample swap · C2 live cross-contamination · C3 mycoplasma · **C4 clonal drift**
**Mechanism** — **B1 mutation in the drug's target** · B2 PI3K bypass · B3 non-genetic adaptive · B4 copy-number change
**Process** — P1 selective reporting · P2 transcription error
**Unreported** — U1–U6, §7

Adjudicated in §5. Three too thin for the table: *passage number per se* is the
clock, not a cause — the mechanism is C4. *P2 transcription error* fails because
two independent spring runs agree in direction and Emax tracks IC50. *Absence of
a bridging experiment* is a process failure (§8), not a cause of the shift.

---

## 4. The eliminating rule

All eight compounds ran **on the same plate, same cell suspension, same detector,
same day.**

> Anything shared across the plate moves all eight. Anything specific to
> trametinib's target moves one.

A property of the design, not a judgement call, so it disposes of whole classes
at once rather than one suspect at a time. §2 supplies the numbers; JK reached
the same read independently on Nov 7 from the raw curves.

**Standing caveat:** both autumn trametinib IC50s are `>`-censored — 1 µM is the
top dose, not a measurement — so every fold involving them is a lower bound.
Where it matters the argument runs on **Emax**, which needs no curve fit and is
never censored.

---

## 5. Elimination

| cause | verdict | evidence | what it does *not* settle |
|---|---|---|---|
| T1 PMT | out | Reference plate stable post-repair, 0.61× → 0.62×. Viability is a ratio to vehicle on the same plate, so uniform gain cancels. Raw RLU 2 × 0.62 ≈ 1.24 predicted vs 1.19 observed | Not that the reader is clean at *low* signal — though low-signal wells are where drugs worked, and those barely moved. **Raw RLU across eras misleads**: it rose 20% because seeding doubled, exonerating the reader for the wrong reason. The reference plate is the yardstick |
| T2 noise/saturation | out | Signal rose, stayed mid-range | Per-well check impossible — no raw data |
| T3 software | out | "Export format unchanged"; hits all 8; Dec-01 update postdates every run | — |
| **T4 density** | **contributes, not the cause** | Hits all 8; oxaliplatin and paclitaxel plausibly *are* this effect | **Not that density is harmless.** Never bridged, and trametinib is cytostatic hence density-sensitive. Live confounder; gets its own arm in check 4 |
| T5 duration | out | 4 days seed→read in all four runs | — |
| T6 ladder/censoring | out | R2 crossed 50% at 0.061 µM, far below autumn's 1 µM top; comparison holds in the overlap | No true autumn IC50 — lower bound only |
| T7 layout | out | LAYOUT-A throughout; a well swap would flip a second drug oppositely. None did | — |
| T8 analysis fit | out | v1.2→v1.4 changes the QC pass mark; R2 ran under v1.2 and already disagreed with R1 | Fitting code not auditable from the packet |
| T9 QC threshold | **upheld — against R1** | Gap A | Explains Gap A only |
| T10/11 lots | out | Hit all 8; Gap A predates both changes; viability rose 87→95% | Vendor CoA is not a functional check — weak residual |
| **T12 trametinib stock** | **not excluded** | — | **The only technical cause inherently specific to one drug, so §4 cannot touch it.** No stock, aliquot-age or freeze-thaw record in the packet. R3+R4 agreeing does not clear it — same week, plausibly the same stock |
| C1 sample swap | out, two ways | (i) culture log shows **one thaw only** (Feb 2, P3) — continuous line, never from rack 2; (ii) all four germline SNPs match P8→P17 (TP53 P72R .50/.51, MTHFR 1.0/1.0, HFE .49/.50, CYP2C19 .52/.48) | **Closed for these runs, open for the bank**: P15 vials were frozen *into* rack 2 on Sep 14. Future thaws from there need fingerprinting |
| C2 cross-contamination | unlikely | Germline VAFs clean at 0.49–0.52 | A contaminant under ~10% would hide |
| C3 mycoplasma | unlikely, untested | Not drug-specific; classically hits nucleoside analogues hardest, and gemcitabine is among the most stable here | **No mycoplasma data in the packet.** Unlikely ≠ excluded |
| **C4/B1 MAP2K1 expansion** | **best fit** | §6 | Consistent, not proven — §9 |
| B2 PI3K bypass | out | PIK3CA E545K flat 0.21→0.19; present in spring when the model was sensitive | Doesn't exclude PI3K as a combination target later |
| B3 adaptive/non-genetic | possible | — | **Invisible to a DNA panel**, so not excluded. Separable: genetic resistance persists through drug-free re-expansion, adaptive decays |
| B4 copy-number | untested | — | **A VAF panel cannot see amplification.** Would add to the account, not contradict it |
| P1 selective reporting | **confirmed** | Apr 2 channel log; the nominated figure came off the plate that fails current QC | Explains the headline, not Gap B. **Separate failure** |

---

## 6. What survives

One somatic variant moved. The rest held to ±0.02 at comparable depth
(470–610×), so this is not a noisy run or general instability.

| gene | P8 | P17 | fold |
|---|---|---|---|
| APC p.R1450* | 0.470 | 0.490 | 1.0× |
| TP53 p.R273H | 0.910 | 0.930 | 1.0× |
| KRAS p.G12D | 0.440 | 0.460 | 1.0× |
| SMAD4 p.R361H | 0.330 | 0.350 | 1.1× |
| PIK3CA p.E545K | 0.210 | 0.190 | 0.9× |
| FBXW7 p.R465C | 0.120 | 0.100 | 0.8× |
| **MAP2K1 p.Q56P** | **0.040** | **0.280** | **7.0×** |

MAP2K1 encodes MEK1 — trametinib's target. Q56P is a reported activating MEK1
mutation associated with MEK-inhibitor resistance. Pathway context fits: the
model is KRAS G12D, so MAPK is constitutively on and trametinib acts downstream
of it; activating MEK1 restores the signal.

Resistant fraction ≈ 2 × VAF: **~8% → ~56%**. *Assumes heterozygous and
diploid at this locus* — in an aneuploid CRC organoid that is an approximation,
and no copy-number data exists to check it (B4). Treat ~56% as "roughly half",
not a measured fraction.

### Why this is the hypothesis — three independent lines

**(1) It is the only variant that moved**, and it is in the drug's own target
gene. Six others held to ±0.02 at comparable depth.

**(2) Plateau check** — at saturating drug, surviving fraction should approximate
the resistant fraction. Emax is the right metric here (§4 caveat).

| run | Emax observed | 2×VAF at that passage |
|---|---|---|
| R3 | 53.1% | ~56% |
| R4 | 57.6% | ~56% |
| R2 | 17.0% | ~8% |
| R1 | 10.0% | ~8% |

The autumn end lands close. **The spring end agrees in direction only** — 17% vs
~8% is loose, and with a small subclone the plateau is sensitive to assay floor.
Supports the mechanism without proving it.

**(3) Growth rate corroborates, and was noticed independently.** The culture
reached **3.87 days/doubling at P18** — the fastest in the entire record (spring
5.0, summer maintenance ~15). Activating MEK1 drives proliferation, so a sweeping
MEK-activated clone predicts exactly this. RS logged *"growing much faster than
it used to"* on 27 Oct, **before** anyone suspected resistance, which makes it an
unprompted observation rather than a post-hoc fit. The ~6-month maintenance
regime (1:3 splits at 18–28 day gaps, repeated confluence) is a plausible
selection pressure for such a clone, though its role is not demonstrable here.

Each line is weak alone — one variant moving could be drift, a plateau could be
assay floor, faster growth could be media. Together they point one way, and no
technical cause on the board predicts all three.

---

## 7. Possibilities the packet cannot show

| | how to settle it |
|---|---|
| **U1 dispensing error on the trametinib channel** | **Same signature as T12.** Both close in check 4 — fresh stock, fresh dispense, both arms one plate |
| U2 wrong compound in the source well | LC-MS on the stock |
| U3 organoid fragment size at seeding — "2000 cells" assumes an accurate post-dissociation count; few-large vs many-small differ at the same nominal number | Not a field anywhere. Needs imaging or an SOP spec |
| U4 edge / evaporation | Needs raw well-level RLU |
| **U5 BME / Matrigel lot — not logged at all**, only basal media and supplement. First-order variable for organoids | Schema gap, not just a packet gap |
| **No data of any kind on the P4 vial** — never sequenced, never screened. The "early passage is still sensitive" expectation is inference from P8 being only 4%, not a measurement | Check 4 is the first time it is tested |
| U6 incubator position | Unrecorded |

None explains the MAP2K1 shift, so none displaces the conclusion.

---

## 8. What the process got right, wrong, and missed

Organisational observations — the data findings are above and not repeated here.

**Right, and what makes this solvable at all:** two independent autumn runs
before anyone escalated · **pellets banked and sequenced at both timepoints** —
without SEQ-031-P8 there is no before-picture · backup vials at P4 and P15 ·
reference plate checks either side of the repair · negative-control compounds in
the panel, flat throughout · people spoke up: JK flagged the low Z' on the day,
EH queried the cherry-pick and reported the smudged labels unprompted.

**Wrong:** no uncertainty travelled with the number to the partner — a point
estimate from n=1 of 2 discordant runs · the SOP v4 density change and the PMT
repair each crossed a screen boundary with no bridging or cross-validation run;
reference plates check the machine, nothing checked the assay · the QC threshold
moved and historical data was never re-flagged, so "PASS" means two different
things in one table · the model ran 11 passages and ~7 months without
re-characterisation before the partner committed.

**Missed:** MAP2K1 Q56P was already at VAF 0.04 in the March pellet — a weak
signal, but the kind a rule catches and a person does not · "I think I sorted
them out" was never converted into a check · nobody asked why the line suddenly
needed 1:6 splits.

---

## 9. Hypothesis — know vs suspect

> **Both screens are probably measuring honestly.** R2 describes a largely
> sensitive population; the autumn runs describe one roughly half resistant. The
> likeliest driver is expansion of a MAP2K1 Q56P subclone from ~8% to ~56% during
> ~6 months of maintenance culture. The 4 nM headline is a separate problem — it
> came from a plate that fails current QC.

**Know** — direct from the data above: autumn resistance on two concordant good
plates · R1's scatter across multiple compounds · the technical envelope bounded
at 1.5–2.3× · identity confirmed by germline SNPs and an unbroken culture record.
The hypothesis rests on three independent lines (§6): **(1)** MAP2K1 is the only
variant that moved, and it is the drug's target; **(2)** the autumn plateau
matches the implied resistant fraction; **(3)** growth hit a record high,
consistent with activating MEK and flagged before resistance was suspected.

**Suspect:**
- That Q56P *causes* the resistance — association plus known biology; needs ddPCR
  and rechallenge.
- That R1 is largely plate artifact — supported by its scatter and Z', unproven
  without raw curves.
- That maintenance culture drove the expansion — plausible, untested.
- That no drug-specific technical fault contributed — **T12 and U1 remain open.**

**Two failures, to keep apart.** A *biological* one: a subclone swept, which is
what organoids do; the fault was not re-characterising before the partner
committed. A *reporting* one: the partner received 4 nM when ~60 nM was
defensible. The second is independent of the first, would be worth fixing even
had the autumn screen agreed, and is owed to the partner this week regardless of
what any retest shows.

**One asset:** the P4 vials sit in **rack 3**, not the rack in the label
incident. If they check out, the lab holds a matched pair from one patient — an
earlier largely sensitive population and a current largely resistant one. For a
MEK *combination* study that may be worth more than the line originally promised,
though that is the partner's judgement.

---

## 10. What to check first

### Today — desk only, before Thursday

| # | check | changes the conclusion if |
|---|---|---|
| 1 | Screening DB: did any **other** model on the autumn plates lose trametinib sensitivity? | another model flipped → shared reagent or dispensing fault, not biology |
| 2 | Trametinib aliquot age / freeze-thaw log; dose ladders for both layouts | stock aged or repeatedly thawed → T12 live |
| 3 | R1 raw curves — control CV, edge effects, outlier wells | R1 looks clean → Gap A needs another explanation |

### Next 2–4 weeks — wet lab

| # | check | cost | changes the conclusion if |
|---|---|---|---|
| 4 | **One plate, two arms:** thaw **P4 from rack 3**, run beside current P18, **fresh trametinib stock for both**, at **1000 and 2000 cells/well**, ladder to 10 µM | ~2 weeks | P4 also resistant → hypothesis dead. P18 sensitive on fresh stock → it is the drug, memo reverses |
| 5 | ddPCR MAP2K1 Q56P across P4 / P8 / P15 / P17 / P18 | cheap | allele flat across passages → sequencing artifact |
| 6 | pERK ± trametinib in P18 | moderate | pERK fully suppressed but cells survive → Q56P is a passenger |
| 7 | Re-expand P18 drug-free, retest | ~1 month | resistance decays → adaptive (B3), not clonal |

Check 4 is decisive: it closes T12, U1, C4 and T4 together, because both arms
share everything except the cells.

Also worth pulling: **Hill slope / curve shape at P17–P18.** A shallow or biphasic
curve is the signature of a mixed sensitive+resistant population; a steep
monophasic one would weaken the subclone model. Not in the packet.

---

## Appendix — paths considered and dropped

- **Reading the discordance as a single 280× shift.** Comparing R1 and R2 across
  *all* compounds, rather than trametinib alone, splits it into a plate problem
  and an interval problem with different causes.
- **Averaging R1 and R2**, as suggested on Apr 2. ~32 nM describes neither plate;
  averaging discordant runs hides the discordance. A third run was the answer.
- **The PMT as prime suspect.** The −38% is the loudest entry in the packet and
  the obvious first suspect; §5 T1 settles it.
- **Fold-changes computed on raw `ic50_um`.** Produces clean-looking numbers for
  sotorasib / olaparib / osimertinib, all `>`-censored in every run and
  meaningless. `ic50_qualifier` is the easiest column to misuse here.
- **ARID1A p.Q1306fs as mechanism** — new frameshift, chromatin gene, present
  only in the resistant sample. It is **1 alt read at 40× depth**. NOTCH1 at P8 is
  the same shape (3 reads at 150×). Both noise; printing depth beside VAF is what
  distinguishes them.
- Checked, nothing found: operator assignment, plate layout, assay duration,
  viability trend, RLU saturation, reference plate checks, Dec-01 software update
  (postdates every run).
