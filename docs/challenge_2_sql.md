# Challenge 2: Genomics + Drug Response SQL (required)

`data/genomics.duckdb` holds genomic and drug-response data for a cohort of
organoid models. In production this data lives in **Google BigQuery**. For
this exercise you'll use DuckDB locally, but write your SQL so it would run in
BigQuery with minimal changes. The database file was created with DuckDB 1.1,
so use DuckDB 1.1 or newer.

## Schema

| Table | Columns | Grain |
|---|---|---|
| `models` | `model_id`, `patient_id`, `tissue`, `diagnosis`, `established_date` | one row per model |
| `patients` | `patient_id`, `sex`, `age_at_collection`, `prior_lines_of_therapy` | one row per patient |
| `variants` | `model_id`, `gene`, `protein_change`, `variant_class`, `vaf` | one row per variant per model |
| `copy_number` | `model_id`, `gene`, `copy_number`, `cn_call` | one row per gene per model |
| `expression` | `model_id`, `gene`, `tpm` | one row per gene per model |
| `drug_response` | `model_id`, `compound`, `auc`, `ic50_um`, `ic50_censored`, `release_id`, `released_at` | one row per model × compound **per data release** |

Explore the data before you write queries. Don't assume every table matches
the grain described above. If you find problems, document them.

## Questions

Write one `.sql` file per question in a `sql/` folder (e.g. `sql/q1.sql`).

1. **Current results.** For each model × compound, return only the most
   recent drug-response record.
2. **Targeted therapy response.** Which models carry **KRAS G12C** at a VAF of
   at least 0.10, and which of them have a sotorasib AUC below the median
   sotorasib AUC **for their tissue**? Use current results only.
3. **Compound summary.** For each compound: number of models tested, number
   with a censored IC50, and median AUC. Make sure every model counts once.
4. **Data quality.** Write a query that finds records that would break or
   distort the queries above (for example, orphaned or malformed
   identifiers, duplicates, impossible values). Report what you find.

## Deliverables

- `sql/q1.sql` … `sql/q4.sql`
- A script that runs every query against `data/genomics.duckdb` and writes
  each result to `outputs/sql/q<N>.csv`. It must run inside the container
  (see `docs/submission_checklist.md`).
- `sql/README.md` with, for each question:
  - a one- or two-sentence interpretation of the result
  - any DuckDB-vs-BigQuery dialect differences you had to work around
  - how you would **partition and/or cluster** the underlying table(s) in
    BigQuery to keep this query cheap, and why
