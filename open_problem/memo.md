# ORG-CR-031 — trametinib discordance
**To:** Dr. Ana Reyes · **Re:** Thursday's partner meeting · **2026-12-23**

## Bottom line
**Believe both screens** — each measured the population in front of it; the population changed
in between. Separately: **the 4 nM figure should never have been the headline** — it came from
our weakest plate (Z' 0.36, fails current QC). The defensible spring number is **~60 nM**.

![Only trametinib moved far; the MEK1 subclone tracks it](figures/discordance.png)

At top dose the model then killed **83%** of cells; the autumn runs kill **42–47%** — close to
the fraction still sensitive. Over ~6 months on reduced maintenance, cells carrying activating
**MEK1 (MAP2K1 p.Q56P)**, trametinib's own target, grew from **~8% to ~56%** (VAF 0.04 → 0.28)
while every other mutation stayed flat. Already 4% in March, *before* we nominated.

## What else we considered
| explanation | for | against | verdict |
|---|---|---|---|
| PMT replaced, −38% | swapped mid-programme | ref plate stable; viability is a within-plate ratio | out |
| Density 1000→2000 | real change, never bridged | would move all 8 compounds, not one | contributes |
| Wrong cells | labels smudged, never verified | germline identical; never re-thawed | out |
| Noisy spring plate | worst Z'; disagrees with R2 both ways | — | explains the 4 nM only |
| Degraded stock / dispensing | only cause hitting one compound | **untested** | **open** |

**Confidence.** Autumn measurement — high (two concordant runs). Model has changed — reasonably
high. Mutation is the cause — moderate, **not proven**: the last row would look identical.

## What to tell the partner
Ask for two weeks, lead with what looks recoverable — but the 4 nM correction goes in the same
message; held back it becomes "they knew and didn't say."
> Our re-screens of CR-031 don't match the spring result; we'd like two weeks before drawing
> conclusions. We think the model drifted in culture rather than was mischaracterised — the
> mutation that would explain it was already at low level in March, so the frozen early-passage
> stock should still be sensitive, and that's what we're testing. One correction meanwhile: the
> 4 nM came from our weakest plate; it should have been ~60 nM.

If early passage confirms, raise the upside then — a matched sensitive/resistant pair from one
patient with a known mechanism may suit a MEK *combination* study better.

## Next three checks
1. **Free, today.** Did any other model on the autumn plates also lose trametinib, and how old is the stock? → *Another flip means a shared reagent or dispensing fault, not biology.*
2. **Two weeks, one plate.** Passage-4 vial (**rack 3**, not smudged rack 2) beside the current culture — fresh trametinib both arms, **both densities**. → *Old sensitive + current resistant confirms; any other outcome means we were wrong.*
3. **In parallel.** ddPCR MEK1 across banked passages (P4, P15, live). → *Flat throughout and the explanation collapses.*

## To stop this recurring
A **discordance gate at nomination** — no model reaches a partner unless two runs pass *current*
QC and agree within 3×. On 21 May this refuses CR-031 on both counts. `prevention.md` has the
pseudocode and the post-commitment re-validation trigger.
