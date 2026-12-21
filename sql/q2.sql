-- Q2. Targeted therapy response: KRAS G12C carriers (VAF >= 0.10) and whether
-- their current sotorasib AUC is below the median sotorasib AUC for their tissue.
--
-- Lower AUC = more sensitive. Sotorasib binds the cysteine created by G12C, so
-- carriers are expected to respond and non-carriers are not.
--
-- Returns ALL qualifying carriers with a below_tissue_median flag, so the
-- non-responders are visible too (both of them carry KEAP1 p.G333C, a known
-- resistance co-mutation for KRAS G12C inhibitors in lung cancer).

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
),

sotorasib_current as (
    select
        cr.model_id,
        m.tissue,
        cr.auc,
        cr.ic50_um,
        cr.ic50_censored,
        cr.release_id
    from current_result cr
    join models m
      on cr.model_id = m.model_id
    where cr.compound = 'sotorasib'
),

tissue_median as (
    -- The reference is every registered model of that tissue with a current
    -- sotorasib result, which is the literal reading of "for their tissue".
    -- (Excluding the carriers themselves moves lung 0.875 -> 0.880 and changes
    -- no row's verdict, so the answer does not hinge on this choice.)
    select
        tissue,
        median(auc) as tissue_median_auc,
        count(*) as n_models_in_tissue
    from sotorasib_current
    group by tissue
),

g12c_carriers as (
    -- The same mutation is recorded three ways: p.G12C, bare G12C, and
    -- p.Gly12Cys (three-letter code). Stripping the 'p.' prefix and upper-casing
    -- folds all three together; without this ORG-LU-430 is missed entirely.
    -- One row per model: ORG-LU-430 has G12C recorded twice (VAF 0.344 and
    -- 0.535), so the model qualifies on its highest call.
    select
        upper(trim(model_id)) as model_id,
        max(vaf) as max_vaf,
        count(*) as n_g12c_calls
    from variants
    where gene = 'KRAS'
      and upper(replace(protein_change, 'p.', '')) in ('G12C', 'GLY12CYS')
    group by upper(trim(model_id))
    having max(vaf) >= 0.10
)

select
    g.model_id,
    s.tissue,
    g.max_vaf,
    g.n_g12c_calls,
    s.auc as sotorasib_auc,
    s.ic50_um as sotorasib_ic50_um,
    s.ic50_censored as sotorasib_ic50_censored,
    t.tissue_median_auc,
    t.n_models_in_tissue,
    s.auc < t.tissue_median_auc as below_tissue_median
from g12c_carriers g
join models m
  on g.model_id = m.model_id          -- registered models only
left join sotorasib_current s
  on g.model_id = s.model_id          -- left join: a carrier with no sotorasib
left join tissue_median t             -- result still appears, flag NULL
  on s.tissue = t.tissue
order by below_tissue_median desc, s.tissue, s.auc
