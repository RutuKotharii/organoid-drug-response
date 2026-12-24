# Prevention — a discordance gate at nomination

**The failure to prevent is not "a model drifted."** Models drift; that is what
they do. The failure is that **a number nobody could reproduce left the building**
and a partner committed resources to it. On 21 May the lab already held two runs
that differed 17×. Nothing stopped the better-looking one being quoted.

## The rule

> Before a model/compound pair can be nominated to a partner, published, or
> written into a report, it must have **at least two runs that pass current QC**
> whose IC50s agree within **3×**. Otherwise the system blocks it and names what
> to resolve.

```python
def nomination_gate(model_id, compound, window_days=90):
    runs = lims.runs(model_id, compound, since=today() - window_days)
    runs = [r for r in runs if passes_current_qc(r)]   # re-evaluated, not stored

    if len(runs) < 2:
        block(f"{model_id}/{compound}: {len(runs)} QC-passing run(s). Need 2.")

    ic50s  = [r.ic50 for r in runs if r.qualifier == "="]   # censored excluded
    spread = max(ic50s) / min(ic50s)
    if spread > 3:
        block(f"{model_id}/{compound}: {len(ic50s)} runs differ {spread:.0f}× "
              f"({fmt(ic50s)}). Re-run before nominating — do not average.")

    return median(ic50s), spread, [r.run_id for r in runs]   # ship the spread too
```

**On 21 May this blocks CR-031/trametinib on both conditions.** The spread: 3.6 nM
(Z' 0.36) vs 60.6 nM (Z' 0.71) is 17×. The QC currency: under today's rule only
one of the two runs passes at all, so the "two concordant runs" requirement fails
as well. The lab would have run a third plate in April instead of discovering the
problem in November.

Three details that make it work rather than annoy:

- **`passes_current_qc` re-evaluates, it does not read a stored flag.** R1 was
  stamped PASS under v1.2 (Z'≥0.3) and would fail v1.4 (Z'≥0.5). A stored boolean
  silently means different things in different eras; a recomputed one does not.
- **Censored values are excluded from the spread**, never treated as numbers. A
  `>1 µM` is not an IC50.
- **The gate returns the spread, not just a point estimate.** The partner should
  have received "60 nM, two runs, 17× spread" — at which point the conversation
  happens in May, for free.

It blocks nothing internal. Exploratory analysis, dashboards and lab discussion
are untouched; it fires only at the moment a number becomes a commitment.

## Where it plugs in

One function in the screening LIMS, called from the nomination/report path. In
the existing Streamlit app it is a badge on the model page — green with the
median, or amber with "2 runs, 17× apart — resolve before nominating" — plus a
block on export. Roughly a day's work.

## Two cheaper siblings, if the full gate is too much process

| | what it does | would it have caught this? |
|---|---|---|
| **QC-rule versioning** | Store the Z' rule alongside each run and recompute on read, so a run that fails the *current* rule is visibly non-current in every view | Yes — R1 would have carried a "fails v1.4" mark from the day the rule changed |
| **VAF-drift alert** | On re-sequencing, diff against the previous snapshot and flag any cancer-gene change >2× | Yes — MAP2K1 0.04 → 0.28 fires on 3 Nov, four days *before* the first autumn run |
| **Passage/age stamp on every reported number** | Show "P8, 14 Mar" beside any IC50 that leaves the lab, so staleness is visible without a gate | Partly — the May nomination would have carried "P6, 18 Mar", prompting the question |

The VAF alert is the cheapest and the only one that catches the biology rather
than the reporting. The gate is the one that would have protected
the partner relationship.

## The gate does not fix the seven-month gap — and a staleness rule wouldn't have either

The obvious complement is to refuse stale data at nomination. I checked whether
that would have caught this, and **it would not**: on 21 May the supporting run
was 50 days old and 2 passages behind, inside any threshold a lab would actually
accept. Tightening it to 30 days or 2 passages until it fires would be fitting
the rule to this one anecdote, and would block most honest nominations.

The exposure here was not stale data at nomination — it was **seven months of
reliance after** it. So the complement is a clock that runs *after* commitment:

> Once a model is nominated, it carries a **re-validation trigger**. When it
> crosses a passage threshold, returns from maintenance, or passes 6 months, a
> single-compound re-screen is scheduled automatically and the partner-facing
> record is marked provisional until it clears.

On this timeline that fires when CR-031 comes off maintenance on 5 Oct — one
reference plate, before the autumn screen, and the conversation with the partner
happens then rather than after the fact.

Separately, a **bridging run** whenever an assay parameter changes would have
covered the SOP v4 density change and the PMT repair, neither of which received
one. That costs lab time; the gate costs about a day of engineering, which is why
the gate is the one to build first.
