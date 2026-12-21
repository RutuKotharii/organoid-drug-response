"""Systematic walk through the Challenge 2 database, printing evidence.

This is exploration, not a deliverable: it reports what is in
data/genomics.duckdb and flags anything that would break or distort the
Challenge 2 queries. The database is opened read-only so the packet stays
byte-identical.

Like explore_data.py, the checks INFER problems from the data (key
uniqueness, orphans, ranges, internal consistency) rather than hardcoding the
records already known to be bad, so they would still work on a new release.

Run:  docker compose run --rm sql python exploration/explore_genomics.py
      (rebuild the image first if this file changed: docker compose build)
"""

import duckdb

from pipeline import paths

TABLES = ["patients", "models", "variants", "copy_number", "expression", "drug_response"]

# Stated grain of each table (docs/challenge_2_sql.md), i.e. its intended key.
GRAIN = {
    "patients": ["patient_id"],
    "models": ["model_id"],
    "variants": ["model_id", "gene", "protein_change"],
    "copy_number": ["model_id", "gene"],
    "expression": ["model_id", "gene"],
    "drug_response": ["model_id", "compound", "release_id"],
}

MODEL_ID_PATTERN = r"^ORG-(LU|CR|PA|BR|OV)-[0-9]{3}$"
PATIENT_ID_PATTERN = r"^PT-[0-9]{5}$"

FINDINGS: list[tuple[str, str]] = []

con = duckdb.connect(str(paths.GENOMICS_DB), read_only=True)


def flag(severity: str, message: str) -> None:
    """Record a finding and echo it inline so it appears in context."""
    FINDINGS.append((severity, message))
    print(f"      [{severity}] {message}")


def header(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def show(sql: str, max_rows: int = 60):
    """Run a query, print it, and return the rows so the caller can flag."""
    frame = con.execute(sql).df()
    if frame.empty:
        print("      (none)")
    else:
        print(frame.to_string(max_rows=max_rows, max_colwidth=60, index=False))
    return frame


# Normalised view of drug_response used by several checks: upper-cased IDs,
# so case-split models are compared as one model.
DR = "(select upper(trim(model_id)) as model_id, * exclude (model_id) from drug_response)"


# --------------------------------------------------------------------------
# 1. Structure: tables, declared keys, row counts
# --------------------------------------------------------------------------
header("1. STRUCTURE")
print("  Declared constraints (primary/foreign keys) and indexes:")
n_constraints = con.execute("select count(*) from duckdb_constraints()").fetchone()[0]
n_indexes = con.execute("select count(*) from duckdb_indexes()").fetchone()[0]
print(f"      constraints={n_constraints} indexes={n_indexes}")
if n_constraints == 0:
    flag("INFO", "no keys are declared: relationships are implied by column names only")
for table in TABLES:
    n = con.execute(f"select count(*) from {table}").fetchone()[0]
    print(f"  {table:<14} {n:>5} rows")


# --------------------------------------------------------------------------
# 2. Column hygiene: NULLs, empties, whitespace, hidden characters, case
# --------------------------------------------------------------------------
header("2. COLUMN HYGIENE (every column)")
columns = con.execute(
    "select table_name, column_name, data_type from information_schema.columns "
    "order by table_name, ordinal_position"
).fetchall()
for table, column, dtype in columns:
    n_null = con.execute(f"select count(*) from {table} where {column} is null").fetchone()[0]
    if n_null:
        flag("WARN", f"{table}.{column}: {n_null} NULLs")
    if dtype != "VARCHAR":
        continue
    ws, odd, empty, distinct, distinct_norm = con.execute(
        f"""select count(*) filter (where {column} <> trim({column})),
                   count(*) filter (where regexp_matches({column}, '[^\\x20-\\x7E]')),
                   count(*) filter (where {column} = ''),
                   count(distinct {column}),
                   count(distinct upper(trim({column})))
            from {table}"""
    ).fetchone()
    print(f"  {table}.{column}: whitespace={ws} non-ascii={odd} empty={empty} "
          f"distinct={distinct} distinct_after_normalising={distinct_norm}")
    if ws or odd or empty:
        flag("WARN", f"{table}.{column}: whitespace/non-ASCII/empty values present")
    if distinct != distinct_norm:
        flag("ERROR", f"{table}.{column}: {distinct - distinct_norm} value(s) differ only by case/whitespace")


# --------------------------------------------------------------------------
# 3. Identifier format
# --------------------------------------------------------------------------
header("3. IDENTIFIER FORMAT")
for table in ["models", "variants", "copy_number", "expression", "drug_response"]:
    print(f"  {table}.model_id not matching {MODEL_ID_PATTERN}:")
    bad = show(f"""select model_id, count(*) as n_rows from {table}
                   where not regexp_matches(model_id, '{MODEL_ID_PATTERN}') group by 1""")
    for row in bad.itertuples():
        flag("ERROR", f"{table}: malformed model_id {row.model_id!r} ({row.n_rows} rows)")
print("  patient_id not matching the canonical format:")
for table in ["patients", "models"]:
    bad = show(f"select distinct patient_id from {table} "
               f"where not regexp_matches(patient_id, '{PATIENT_ID_PATTERN}')")
    for row in bad.itertuples():
        flag("ERROR", f"{table}: malformed patient_id {row.patient_id!r}")
print("  model_id tissue code vs models.tissue:")
bad = show("""select model_id, tissue from models
              where substr(model_id, 5, 2) <> case tissue when 'Lung' then 'LU'
                when 'Colorectal' then 'CR' when 'Pancreas' then 'PA'
                when 'Breast' then 'BR' when 'Ovary' then 'OV' end""")
for row in bad.itertuples():
    flag("ERROR", f"models: {row.model_id} code disagrees with tissue {row.tissue}")


# --------------------------------------------------------------------------
# 4. Grain: is each table unique at its stated key?
# --------------------------------------------------------------------------
header("4. GRAIN (key uniqueness)")
for table, key in GRAIN.items():
    key_sql = ", ".join(key)
    print(f"  {table}: duplicates on ({key_sql})")
    dupes = show(f"""select {key_sql}, count(*) as n_rows,
                            count(distinct to_json(t)) as n_distinct_rows
                     from {table} t group by all having count(*) > 1""")
    for row in dupes.to_dict("records"):
        kind = "exact duplicate" if row["n_distinct_rows"] == 1 else "CONFLICTING duplicate"
        ident = ", ".join(str(row[k]) for k in key)
        flag("ERROR", f"{table}: {kind} at ({ident}) x{row['n_rows']}")

print("  Panel completeness (copy_number / expression should be models x genes):")
for table in ["copy_number", "expression"]:
    n_genes = con.execute(f"select count(distinct gene) from {table}").fetchone()[0]
    show(f"""select m.model_id, count(t.gene) as n_genes from models m
             left join {table} t on t.model_id = m.model_id
             group by 1 having count(t.gene) <> {n_genes}""")


# --------------------------------------------------------------------------
# 5. Relationships: orphans in both directions
# --------------------------------------------------------------------------
header("5. RELATIONSHIPS (orphans)")
print("  models.patient_id not in patients:")
for row in show("select model_id, patient_id from models "
                "where patient_id not in (select patient_id from patients)").itertuples():
    flag("ERROR", f"models: {row.model_id} points to missing patient {row.patient_id}")
for table in ["variants", "copy_number", "expression", "drug_response"]:
    print(f"  {table}.model_id not in models (exact match / after upper-casing):")
    orphans = show(f"""select model_id,
                              upper(trim(model_id)) in (select model_id from models) as fixed_by_upper,
                              count(*) as n_rows
                       from {table} where model_id not in (select model_id from models)
                       group by all""")
    for row in orphans.itertuples():
        why = "case only" if row.fixed_by_upper else "NOT IN REGISTRY"
        flag("ERROR", f"{table}: orphan model_id {row.model_id!r} ({row.n_rows} rows, {why})")
print("  models with no rows in each child table (after upper-casing):")
for table in ["variants", "copy_number", "expression", "drug_response"]:
    missing = show(f"""select model_id from models
                       where model_id not in (select upper(trim(model_id)) from {table})""")
    if not missing.empty:
        flag("WARN", f"{table}: {len(missing)} registered model(s) have no rows")
print("  patients sharing models:")
show("""select m.patient_id, string_agg(m.model_id || ' (' || m.diagnosis || ')', '; ') as models
        from models m group by 1 having count(*) > 1""")


# --------------------------------------------------------------------------
# 6. Value ranges and categorical domains
# --------------------------------------------------------------------------
header("6. VALUE RANGES")
range_checks = {
    "variants vaf outside (0, 1]": "select * from variants where vaf <= 0 or vaf > 1",
    "expression tpm < 0": "select * from expression where tpm < 0",
    "copy_number < 0": "select * from copy_number where copy_number < 0",
    "drug_response auc outside [0, 1]": "select * from drug_response where auc < 0 or auc > 1",
    "drug_response ic50_um <= 0": "select * from drug_response where ic50_um <= 0",
    "patients implausible age / therapy lines":
        "select * from patients where age_at_collection not between 18 and 100 "
        "or prior_lines_of_therapy not between 0 and 15",
}
for label, sql in range_checks.items():
    print(f"  {label}:")
    hits = show(sql)
    if not hits.empty:
        flag("ERROR", f"{label}: {len(hits)} row(s)")
for table, column in [("models", "tissue"), ("models", "diagnosis"), ("patients", "sex"),
                      ("variants", "variant_class"), ("copy_number", "cn_call"),
                      ("drug_response", "compound"), ("drug_response", "release_id")]:
    values = [r[0] for r in con.execute(f"select distinct {column} from {table} order by 1").fetchall()]
    print(f"  {table}.{column}: {values}")


# --------------------------------------------------------------------------
# 7. Internal consistency within a row
# --------------------------------------------------------------------------
header("7. INTERNAL CONSISTENCY")
print("  cn_call vs copy_number (0=DEL, 1=LOSS, 2=NEUTRAL, 3-4=GAIN, >=5=AMP):")
bad = show("""select * from copy_number where cn_call <> case
                when copy_number = 0 then 'DEL' when copy_number = 1 then 'LOSS'
                when copy_number = 2 then 'NEUTRAL' when copy_number <= 4 then 'GAIN'
                else 'AMP' end""")
if not bad.empty:
    flag("WARN", f"copy_number: {len(bad)} call(s) disagree with the copy number")

print("  variant_class vs HGVS notation (* = nonsense, fs = frameshift, X123Y = missense):")
bad = show("""select model_id, gene, protein_change, variant_class from variants where
                (protein_change like '%*' and variant_class <> 'nonsense')
             or (protein_change like '%fs' and variant_class <> 'frameshift')
             or (regexp_matches(replace(protein_change, 'p.', ''), '^[A-Z][0-9]+[A-Z]$')
                 and variant_class <> 'missense')""")
if not bad.empty:
    flag("WARN", f"variants: {len(bad)} variant_class label(s) contradict the notation")

print("  protein_change notation not in 'p.X123Y' one-letter form:")
bad = show("""select model_id, gene, protein_change from variants
              where protein_change not like 'p.%'
                 or regexp_matches(protein_change, '[A-Z][a-z]{2}[0-9]')""")
if not bad.empty:
    flag("WARN", f"variants: {len(bad)} protein_change value(s) in non-standard notation")

print("  same mutation recorded more than once in different notation:")
dupes = show("""with v as (select upper(trim(model_id)) as model_id, gene, protein_change,
                    replace(replace(replace(protein_change, 'p.', ''), 'Gly', 'G'), 'Cys', 'C') as norm
                  from variants)
                select model_id, gene, norm, string_agg(protein_change, ' | ') as recorded_as
                from v group by all having count(distinct protein_change) > 1""")
for row in dupes.itertuples():
    flag("ERROR", f"variants: {row.model_id} {row.gene} {row.norm} recorded as {row.recorded_as}")

print("  ic50_censored vs IC50 at the top tested dose (cap = the censored value):")
show(f"""select compound, ic50_censored, count(*) as n, min(ic50_um) as min_ic50,
               max(ic50_um) as max_ic50 from {DR} group by all order by 1, 2""")

print("  AUC vs log(IC50): uncensored rows far from the per-compound linear fit:")
outliers = show(f"""with base as (select * from {DR} where not ic50_censored and ic50_um > 0),
       fit as (select compound, regr_slope(auc, ln(ic50_um)) as b,
                      regr_intercept(auc, ln(ic50_um)) as a from base group by 1),
       scored as (select base.*, a + b * ln(ic50_um) as predicted from base join fit using (compound)),
       spread as (select compound, median(abs(auc - predicted)) as mad from scored group by 1)
       select model_id, compound, release_id, auc, ic50_um, round(predicted, 3) as predicted_auc
       from scored join spread using (compound)
       where abs(auc - predicted) > 0.05 and abs(auc - predicted) > 10 * mad
       order by abs(auc - predicted) desc""")
for row in outliers.itertuples():
    flag("ERROR", f"drug_response: {row.model_id} {row.compound} {row.release_id} AUC {row.auc} "
                  f"but its IC50 implies ~{row.predicted_auc}")


# --------------------------------------------------------------------------
# 8. Releases and time
# --------------------------------------------------------------------------
header("8. RELEASES AND TIME")
print("  release_id -> released_at (should be one timestamp per release):")
show("select release_id, count(distinct released_at) as n_timestamps, min(released_at) as at "
     "from drug_response group by 1 order by 3")
print("  Are releases full snapshots? Pairs whose newest record is older than the model's newest release:")
n_stale = con.execute(f"""with lm as (select model_id, max(released_at) as m from {DR} group by 1),
       lp as (select model_id, compound, max(released_at) as p from {DR} group by 1, 2)
       select count(*) from lp join lm using (model_id) where lp.p < lm.m""").fetchone()[0]
print(f"      {n_stale} pairs")
if n_stale:
    flag("INFO", f"releases are incremental ({n_stale} pairs not re-run in the model's latest release): "
                 "'current' must be resolved per model x compound, not per release")
print("  Large AUC changes between consecutive releases (|delta| > 0.15):")
show(f"""select model_id, compound, release_id, auc, prev_auc, round(auc - prev_auc, 3) as delta
         from (select *, lag(auc) over (partition by model_id, compound order by released_at) as prev_auc
               from {DR})
         where abs(auc - prev_auc) > 0.15 order by abs(auc - prev_auc) desc""")
print("  Drug results released before the model was established:")
early = show(f"""select d.model_id, m.established_date, d.release_id, count(*) as n_rows
                 from {DR} d join models m using (model_id)
                 where d.released_at < m.established_date group by all order by 1, 3""")
if not early.empty:
    flag("ERROR", f"drug_response: {early['model_id'].nunique()} model(s) have results "
                  "released before their established_date")


# --------------------------------------------------------------------------
# 9. Biology cross-checks
# --------------------------------------------------------------------------
header("9. BIOLOGY CROSS-CHECKS")
print("  Sex-specific tissue in a patient of the other sex:")
show("""select m.model_id, m.tissue, p.sex from models m join patients p using (patient_id)
        where (m.tissue = 'Ovary' and p.sex = 'M')""")
print("  Models from the same patient: shared mutations (truncal drivers should match):")
show("""with v as (select upper(trim(model_id)) as model_id, gene,
                   replace(replace(replace(protein_change, 'p.', ''), 'Gly', 'G'), 'Cys', 'C') as pc
                 from variants),
        pairs as (select a.patient_id, a.model_id as m1, b.model_id as m2 from models a
                  join models b on a.patient_id = b.patient_id and a.model_id < b.model_id)
        select p.*,
          (select string_agg(gene || ' ' || pc, ', ') from v where model_id = p.m1) as m1_mutations,
          (select string_agg(gene || ' ' || pc, ', ') from v where model_id = p.m2) as m2_mutations,
          (select count(*) from v v1 join v v2 using (gene, pc)
            where v1.model_id = p.m1 and v2.model_id = p.m2) as n_shared
        from pairs p""")
print("  Models with more than one KRAS hotspot mutation:")
show("""select upper(trim(model_id)) as model_id, string_agg(protein_change, ', ') as kras
        from variants where gene = 'KRAS' group by 1 having count(distinct
          replace(replace(replace(protein_change, 'p.', ''), 'Gly', 'G'), 'Cys', 'C')) > 1""")
print("  Current sotorasib/adagrasib response by KRAS G12C status (expect carriers low AUC):")
show(f"""with cur as (select * from {DR}
                      qualify rank() over (partition by model_id, compound order by released_at desc) = 1),
              g12c as (select distinct upper(trim(model_id)) as model_id from variants
                       where gene = 'KRAS' and upper(replace(protein_change, 'p.', '')) in ('G12C', 'GLY12CYS'))
         select compound, model_id in (select model_id from g12c) as g12c_carrier,
                count(distinct model_id) as n_models, round(median(auc), 3) as median_auc,
                count(*) filter (where ic50_censored) as n_censored
         from cur where compound in ('sotorasib', 'adagrasib') group by all order by 1, 2""")


# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------
header(f"SUMMARY: {len(FINDINGS)} findings")
for severity in ("ERROR", "WARN", "INFO"):
    for sev, message in FINDINGS:
        if sev == severity:
            print(f"  [{sev}] {message}")

con.close()
