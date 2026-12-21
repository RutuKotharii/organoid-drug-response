-- Q3. Compound summary: models tested, models with a censored IC50, median AUC.
--
-- "Make sure every model counts once" drives three things:
--   1. IDs are normalised, so ORG-CR-207 and org-cr-207 are one model.
--   2. Byte-identical duplicate rows are collapsed before aggregating.
--   3. Aggregation runs over CURRENT results (one row per model x compound),
--      not over every release, so re-tested models are not weighted more.
--
-- A censored IC50 means viability never fell by half at the top tested dose, so
-- the value is a floor (10 uM for most compounds, 30 for olaparib, 1 for
-- osimertinib), not a measurement. That is why this reports median AUC, which
-- is always measured, rather than median IC50.

with cleaned as (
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
    select *
    from scored
    qualify row_number() over (
        partition by model_id, compound, release_id
        order by curve_residual asc, auc asc
    ) = 1
),

current_result as (
    select *
    from resolved
    qualify row_number() over (
        partition by model_id, compound
        order by released_at desc
    ) = 1
)

select
    compound,
    count(distinct model_id) as n_models_tested,
    -- COUNT(DISTINCT CASE ...) rather than COUNT_IF: portable to BigQuery, and
    -- it counts models rather than rows even if the grain ever slips.
    count(distinct case when ic50_censored then model_id end) as n_models_ic50_censored,
    median(auc) as median_auc
from current_result
group by compound
order by compound
