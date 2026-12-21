-- Q4. Data quality: records that break or distort q1-q3, plus every other
-- integrity problem found in the database.
--
-- Every check is a RULE, not a list of known-bad identifiers, so it would catch
-- the same classes of problem in a new release. Duplicate detection in
-- particular runs over every table at its stated grain, including the tables
-- where this database happens to be clean. Severity tiers:
--
--   breaks  - distorts q1, q2 or q3 if left uncorrected
--   error   - an objective defect that q1-q3 happen not to read
--   review  - biologically odd; needs a human, not necessarily a defect
--   info    - context a reader of q1-q3 needs; not a defect at all
--
-- `handled_in_queries` says whether q1-q3 already correct the problem. The rows
-- marked "no" are the open worklist for the lab (see DECISIONS.md).
--
-- Every string_agg carries an ORDER BY. Without one the aggregation order is
-- unspecified, so the CSV would differ between runs on identical data.
-- One statement, because the runner writes a single result set per file.
-- Portability: `cast(... as varchar)` becomes `CAST(... AS STRING)` in BigQuery.

with normalised as (
    select distinct
        upper(trim(model_id)) as model_id,
        compound, auc, ic50_um, ic50_censored, release_id, released_at
    from drug_response
),

ranked as (
    -- Same "latest release per model x compound" rule q1 uses, so "current"
    -- means the same thing in both files.
    select
        n.*,
        row_number() over (
            partition by n.model_id, n.compound
            order by n.released_at desc
        ) as recency_rank
    from normalised n
    join models m on n.model_id = m.model_id
),

-- De-duplicated sources for the row-level checks below. A source row that is
-- itself duplicated is reported ONCE, by duplicate_exact; without this it would
-- also be double-reported by every other check that happens to match it
-- (ORG-LU-371 BRCA1 p.Q1395* is stored twice and is also mislabelled).
variant_rows as (
    select distinct model_id, gene, protein_change, variant_class, vaf
    from variants
),

copy_number_rows as (
    select distinct model_id, gene, copy_number, cn_call
    from copy_number
),

variant_norm as (
    select
        upper(trim(model_id)) as model_id,
        gene,
        protein_change,
        variant_class,
        vaf,
        replace(replace(replace(protein_change, 'p.', ''), 'Gly', 'G'), 'Cys', 'C')
          as mutation_key
    from variant_rows
),

patient_gene_alleles as (
    -- One row per (patient, model, gene) carrying that model's allele set for
    -- the gene, so two models from one patient can be compared gene by gene.
    -- The inner DISTINCT is what lets STRING_AGG keep an ORDER BY: DISTINCT
    -- inside the aggregate would leave the order unspecified.
    select patient_id, model_id, gene,
           string_agg(mutation_key, '+' order by mutation_key) as alleles
    from (
        select distinct m.patient_id, v.model_id, v.gene, v.mutation_key
        from variant_norm v
        join models m on v.model_id = m.model_id
    )
    group by patient_id, model_id, gene
),

grain_rows as (
    -- Every table projected to (its stated grain, a fingerprint of its values),
    -- so duplicate detection below runs over ALL of them symmetrically rather
    -- than only where a finding is already known to exist. Without this the
    -- rule set would be quietly shaped around the answers it should discover.
    select 'drug_response' as table_name, 'breaks' as severity,
           'yes: deduplicated, and conflicts arbitrated by the reference curve'
             as handled_in_queries,
           model_id || ' / ' || compound || ' / ' || release_id as record,
           coalesce(cast(auc as varchar), 'NULL') || '|'
             || coalesce(cast(ic50_um as varchar), 'NULL') || '|'
             || coalesce(cast(ic50_censored as varchar), 'NULL') as value_fingerprint
    from drug_response
    union all
    select 'variants', 'breaks', 'yes: q2 folds notations and takes max(vaf) per model',
           model_id || ' / ' || gene || ' ' || protein_change,
           coalesce(cast(vaf as varchar), 'NULL') || '|'
             || coalesce(variant_class, 'NULL')
    from variants
    union all
    select 'models', 'breaks', 'no: none present (a duplicate here would fan out every join)',
           model_id,
           coalesce(patient_id, 'NULL') || '|' || coalesce(tissue, 'NULL') || '|'
             || coalesce(diagnosis, 'NULL') || '|'
             || coalesce(cast(established_date as varchar), 'NULL')
    from models
    union all
    select 'copy_number', 'error', 'no: copy_number not read by q1-q3',
           model_id || ' / ' || gene,
           coalesce(cast(copy_number as varchar), 'NULL') || '|' || coalesce(cn_call, 'NULL')
    from copy_number
    union all
    select 'expression', 'error', 'no: expression not read by q1-q3',
           model_id || ' / ' || gene,
           coalesce(cast(tpm as varchar), 'NULL')
    from expression
    union all
    select 'patients', 'error', 'no: patients not read by q1-q3',
           patient_id,
           coalesce(sex, 'NULL') || '|' || coalesce(cast(age_at_collection as varchar), 'NULL')
             || '|' || coalesce(cast(prior_lines_of_therapy as varchar), 'NULL')
    from patients
),

findings as (

    -- ===================== breaks q1-q3 =====================

    select 'noncanonical_model_id' as check_name, 'breaks' as severity,
           'yes: folded by upper(trim())' as handled_in_queries,
           'variants' as table_name, model_id as record,
           cast(count(*) as varchar) || ' rows; upper() matches a registered model' as detail
    from variants where model_id <> upper(trim(model_id)) group by model_id

    union all
    select 'noncanonical_model_id', 'breaks', 'yes: folded by upper(trim())',
           'drug_response', model_id,
           cast(count(*) as varchar) || ' rows, including every record of its latest release'
    from drug_response where model_id <> upper(trim(model_id)) group by model_id

    union all
    select 'orphan_model_id', 'breaks', 'yes: excluded from q1-q3',
           'drug_response', model_id,
           cast(count(*) as varchar) || ' rows; no row in models even after upper(trim())'
    from drug_response
    where upper(trim(model_id)) not in (select model_id from models)
    group by model_id

    union all
    -- One rule for every table. check_name separates rows that are byte-identical
    -- (safe to collapse) from rows that disagree (someone must decide which is right).
    select case when count(distinct value_fingerprint) = 1
                then 'duplicate_exact' else 'duplicate_conflicting' end,
           severity, handled_in_queries, table_name, record,
           case when count(distinct value_fingerprint) = 1
                then 'byte-identical row x' || cast(count(*) as varchar)
                else 'rows at the same grain disagree: '
                     || string_agg(distinct value_fingerprint, ' vs '
                                   order by value_fingerprint) end
    from grain_rows
    group by table_name, severity, handled_in_queries, record
    having count(*) > 1

    union all
    select 'impossible_value_current', 'breaks', 'yes: that field set to null, row kept',
           'drug_response', model_id || ' / ' || compound,
           'current record has ic50_um = ' || cast(ic50_um as varchar)
             || ' (a concentration cannot be <= 0); its AUC '
             || cast(auc as varchar) || ' is valid and retained'
    from ranked where recency_rank = 1 and ic50_um <= 0

    union all
    select 'impossible_value_current', 'breaks', 'yes: that field set to null, row kept',
           'drug_response', model_id || ' / ' || compound,
           'current record has auc = ' || cast(auc as varchar) || ' (outside 0-1)'
    from ranked where recency_rank = 1 and (auc < 0 or auc > 1)

    union all
    select 'same_mutation_two_notations', 'breaks', 'yes: notation normalised in q2',
           'variants', model_id || ' / ' || gene || ' ' || mutation_key,
           'one mutation stored as two rows: '
             || string_agg(distinct protein_change, ' | ' order by protein_change)
    from variant_norm group by model_id, gene, mutation_key
    having count(distinct protein_change) > 1

    union all
    -- One mutation whose calls disagree. Distinct from duplicate_conflicting:
    -- these rows differ in SPELLING too, so they do not share a grain key and
    -- the check above cannot see them.
    select 'same_mutation_conflicting_call', 'breaks',
           'yes: q2 takes the highest call per model',
           'variants', model_id || ' / ' || gene || ' ' || mutation_key,
           'one mutation with disagreeing calls: vaf '
             || string_agg(distinct cast(vaf as varchar), ' vs ' order by cast(vaf as varchar))
             || ', class '
             || string_agg(distinct variant_class, ' vs ' order by variant_class)
             || ', spelled ' || string_agg(distinct protein_change, ' | ' order by protein_change)
    from variant_norm
    group by model_id, gene, mutation_key
    having count(distinct vaf) > 1 or count(distinct variant_class) > 1

    union all
    select 'nonstandard_hgvs', 'breaks', 'yes: notation normalised in q2',
           'variants', model_id || ' / ' || gene || ' ' || protein_change,
           case when protein_change not like 'p.%'
                then 'missing the p. prefix'
                else 'three-letter amino-acid code' end
    from variant_rows
    where protein_change not like 'p.%'
       -- after removing the p. prefix and the legitimate lower-case suffixes
       -- (fs, del), any remaining lower case means three-letter codes
       or replace(replace(replace(protein_change, 'p.', ''), 'fs', ''), 'del', '')
          <> upper(replace(replace(replace(protein_change, 'p.', ''), 'fs', ''), 'del', ''))

    -- ===================== objective errors q1-q3 do not read =====================

    union all
    select 'impossible_value_other', 'error', 'no: vaf not used by q1-q3',
           'variants', model_id || ' / ' || gene || ' ' || protein_change,
           'vaf = ' || cast(vaf as varchar) || ' (a fraction must be within 0-1)'
    from variant_rows where vaf <= 0 or vaf > 1

    union all
    select 'impossible_value_other', 'error', 'no: expression not used by q1-q3',
           'expression', model_id || ' / ' || gene,
           'tpm = ' || cast(tpm as varchar) || ' (expression cannot be negative)'
    from expression where tpm < 0

    union all
    select 'impossible_value_other', 'error', 'no: superseded by a later release',
           'drug_response', model_id || ' / ' || compound || ' / ' || release_id,
           'auc = ' || cast(auc as varchar) || ' (outside 0-1); its IC50 '
             || cast(ic50_um as varchar) || ' implies a much lower AUC'
    from ranked where recency_rank > 1 and (auc < 0 or auc > 1)

    union all
    select 'label_contradicts_notation', 'error', 'no: variant_class not used by q1-q3',
           'variants', model_id || ' / ' || gene || ' ' || protein_change,
           'labelled ' || variant_class || ' but the notation says '
             || case when protein_change like '%*' then 'nonsense (stop codon)'
                     when protein_change like '%fs' then 'frameshift'
                     else 'missense' end
    from variant_rows
    where (protein_change like '%*'  and variant_class <> 'nonsense')
       or (protein_change like '%fs' and variant_class <> 'frameshift')
       or (protein_change not like '%*' and protein_change not like '%fs'
           and protein_change not like '%del%' and protein_change not like '%ins%'
           and variant_class <> 'missense')

    union all
    select 'label_contradicts_notation', 'error', 'no: copy_number not used by q1-q3',
           'copy_number', model_id || ' / ' || gene,
           'copy_number ' || cast(copy_number as varchar) || ' but call ' || cn_call
    from copy_number_rows
    where cn_call <> case when copy_number = 0 then 'DEL'
                          when copy_number = 1 then 'LOSS'
                          when copy_number = 2 then 'NEUTRAL'
                          when copy_number <= 4 then 'GAIN'
                          else 'AMP' end

    union all
    select 'result_before_model_established', 'error', 'no: reported only',
           'drug_response', d.model_id || ' / ' || d.release_id,
           cast(count(*) as varchar) || ' rows released '
             || cast(min(d.released_at) as varchar)
             || ' but the model was established ' || cast(m.established_date as varchar)
    from normalised d
    join models m on d.model_id = m.model_id
    where d.released_at < m.established_date
    group by d.model_id, d.release_id, m.established_date

    union all
    select 'missing_panel_data', 'error', 'no: expression not used by q1-q3',
           'expression', model_id,
           'registered model has no expression rows (the other 59 have all 20 genes)'
    from models
    where model_id not in (select upper(trim(model_id)) from expression)

    -- ===================== needs human review =====================

    union all
    select 'same_patient_discordant_genotype', 'review', 'no: needs lab review',
           'models', a.patient_id || ': ' || a.model_id || ' vs ' || b.model_id,
           'two models from one patient share no mutation ('
             || coalesce((select string_agg(gene || ' ' || mutation_key, ', ' order by gene, mutation_key)
                          from variant_norm where model_id = a.model_id), 'none')
             || ' | '
             || coalesce((select string_agg(gene || ' ' || mutation_key, ', ' order by gene, mutation_key)
                          from variant_norm where model_id = b.model_id), 'none')
             || '); '
             || case when a.diagnosis = b.diagnosis
                     then 'same diagnosis (' || a.diagnosis
                          || '), so a shared clone would be expected'
                     else 'different diagnoses (' || a.diagnosis || ' vs '
                          || b.diagnosis
                          || '), which independent primaries could explain'
                end
    from models a
    join models b
      on a.patient_id = b.patient_id and a.model_id < b.model_id
    where (select count(*) from variant_norm v1 join variant_norm v2
             on v1.gene = v2.gene and v1.mutation_key = v2.mutation_key
           where v1.model_id = a.model_id and v2.model_id = b.model_id) = 0
      and (select count(*) from variant_norm where model_id = a.model_id) > 0
      and (select count(*) from variant_norm where model_id = b.model_id) > 0

    -- Sharing no mutation at all is not the only, or the strongest, signal of
    -- a swapped sample: two models can share a passenger and still disagree on
    -- a truncal driver. Carrying the SAME gene with a DIFFERENT allele is the
    -- harder contradiction, and the check above misses it by construction.
    union all
    select 'same_patient_conflicting_allele', 'review', 'no: needs lab review',
           'models', a.patient_id || ': ' || a.model_id || ' vs ' || b.model_id,
           'both models carry '
             || string_agg(a.gene || ' (' || a.alleles || ' vs ' || b.alleles || ')',
                           ', ' order by a.gene)
             || ' but not the same allele; a truncal driver cannot differ '
             || 'between two tumours of one patient'
    from patient_gene_alleles a
    join patient_gene_alleles b
      on a.patient_id = b.patient_id
     and a.gene = b.gene
     and a.model_id < b.model_id
    where a.alleles <> b.alleles
    group by a.patient_id, a.model_id, b.model_id

    union all
    select 'multiple_kras_hotspots', 'review', 'no: needs lab review',
           'variants', model_id,
           'KRAS ' || string_agg(protein_change, ', ' order by protein_change)
             || ' in one model: subclones, or contamination / sample mix-up'
    from variant_norm where gene = 'KRAS'
    group by model_id having count(distinct mutation_key) > 1

    union all
    select 'no_variant_data', 'review', 'no: needs lab review',
           'variants', model_id,
           'registered model has no variant rows: not sequenced and genuinely '
             || 'wild-type are indistinguishable here'
    from models
    where model_id not in (select upper(trim(model_id)) from variants)

    -- ===================== context, not a defect =====================

    union all
    -- Releases are partial, overlapping refreshes rather than cumulative
    -- snapshots, so "current" means latest AVAILABLE per pair, not latest
    -- release. Most current results predate R2026.3; q3's per-compound summary
    -- therefore mixes vintages. Recorded here so the caveat travels with the data.
    select 'current_result_vintage', 'info', 'no: context, not a defect',
           'drug_response', release_id,
           cast(count(*) as varchar) || ' of the '
             || cast(sum(count(*)) over () as varchar)
             || ' current model x compound results still come from this release'
    from ranked
    where recency_rank = 1
    group by release_id
)

select check_name, severity, handled_in_queries, table_name, record, detail
from findings
order by severity, check_name, record
