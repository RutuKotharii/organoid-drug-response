-- Q1. Current results: the most recent drug-response record per model x compound.
--
-- The cleaning chain below is repeated in q2.sql and q3.sql so each file runs
-- standalone (and pastes straight into BigQuery). In production this would be
-- one materialised `drug_response_current` table rebuilt on each release.
-- See sql/README.md for the reasoning behind every step.

with cleaned as (
    -- DISTINCT collapses byte-identical duplicate rows within a release.
    -- UPPER/TRIM folds the lower-cased IDs (org-cr-207) onto their registered
    -- model, recovering results that would otherwise look like a separate model.
    select distinct
        upper(trim(model_id)) as model_id,
        compound,
        auc,
        ic50_um,
        ic50_censored,
        release_id,
        released_at
    from drug_response
),

registered as (
    -- Only models in the registry count. This drops ORG-LU-999, which has
    -- results but no row in `models` (so no tissue, patient or genomics).
    select c.*
    from cleaned c
    join models m
      on c.model_id = m.model_id
),

conflicted as (
    -- model x compound x release groups whose rows disagree. Excluded from the
    -- reference curve below so the arbitrator is independent of what it judges.
    select model_id, compound, release_id
    from registered
    group by model_id, compound, release_id
    having count(*) > 1
       and (count(distinct auc) > 1
            or count(distinct ic50_um) > 1
            or count(distinct ic50_censored) > 1)
),

curve as (
    -- Reference curve. Within a compound, AUC is near-deterministic in
    -- ln(IC50). It is fitted only on rows that are not themselves suspect, so
    -- the arbitrator cannot be swayed by the record it is judging: on that
    -- reference set the weakest correlation across the ten compounds is
    -- r = 0.9998. Fitted on everything instead, gemcitabine's r would be 0.934,
    -- dragged down by the very row being arbitrated.
    -- COVAR_POP/VAR_POP rather than REGR_SLOPE: both dialects have them.
    select
        r.compound,
        covar_pop(r.auc, ln(r.ic50_um)) / var_pop(ln(r.ic50_um)) as slope,
        avg(r.auc)
            - (covar_pop(r.auc, ln(r.ic50_um)) / var_pop(ln(r.ic50_um)))
              * avg(ln(r.ic50_um))
          as intercept
    from registered r
    left join conflicted c
      on r.model_id = c.model_id
     and r.compound = c.compound
     and r.release_id = c.release_id
    where r.ic50_censored = false
      and r.ic50_um > 0
      and r.auc between 0 and 1        -- an impossible AUC cannot define the reference
      and c.model_id is null           -- nor can a row that is itself disputed
    group by r.compound
),

scored as (
    select
        r.*,
        case
            when r.ic50_censored = false and r.ic50_um > 0
            then abs(r.auc - (c.intercept + c.slope * ln(r.ic50_um)))
            else 0
        end as curve_residual
    from registered r
    left join curve c
      on r.compound = c.compound
),

resolved as (
    -- Conflicting duplicates inside one release: keep the row whose AUC is
    -- closest to what the reference curve predicts for that row's IC50. The two
    -- ORG-LU-348 rows share an IC50 (0.01834), so the discriminator is the
    -- population curve rather than anything within the row: it predicts 0.3557,
    -- and the candidates sit 0.0003 and 0.2103 away.
    -- `auc` is a deterministic tiebreak so the CSV stays reproducible when
    -- residuals are equal (e.g. both rows censored).
    select *
    from scored
    qualify row_number() over (
        partition by model_id, compound, release_id
        order by curve_residual asc, auc asc
    ) = 1
),

current_result as (
    -- "Current" is resolved per model x compound, NOT per release. Releases are
    -- partial, overlapping refreshes, not cumulative snapshots: 104 pairs in
    -- R2026.1 are absent from R2026.2 and 191 in R2026.2 are absent from
    -- R2026.3, so no release is a superset of the one before. Of the 511 current
    -- pairs, 218 come from R2026.3, 191 from R2026.2 and 102 from R2026.1:
    -- "current" means latest available, not latest release.
    -- Ordering by released_at (not release_id) avoids the string-sort trap where
    -- 'R2026.10' < 'R2026.2'.
    select *
    from resolved
    qualify row_number() over (
        partition by model_id, compound
        order by released_at desc
    ) = 1
)

select
    model_id,
    compound,
    auc,
    -- A concentration cannot be negative. Null the impossible field only; the
    -- AUC in that row is valid and is kept. Raw value reported by q4.
    case when ic50_um <= 0 then null else ic50_um end as ic50_um,
    ic50_censored,
    release_id,
    released_at
from current_result
order by model_id, compound
