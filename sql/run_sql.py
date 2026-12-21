"""Challenge 2 runner: `docker compose run --rm sql`

Executes every sql/q*.sql against data/genomics.duckdb in filename order and
writes each result to outputs/sql/q<N>.csv. See sql/README.md for what each
query answers and how its judgment calls were made.

Two properties this runner depends on, both deliberate on the query side:

* One statement per file. DuckDB returns only the last result set from a
  multi-statement execute, so q4 unions its sixteen checks into one statement
  rather than running them separately.
* A deterministic ORDER BY in every file, and an ORDER BY inside every
  STRING_AGG. Without them the CSVs differ between runs on identical data,
  which would make diffing output across releases useless.

The database is opened read-only: the packet must stay byte-identical, so
`shasum -a 256 -c data/MANIFEST.sha256` still passes after a run.
"""

import sys

import duckdb

from pipeline import paths


def main() -> int:
    paths.ensure_output_dirs()

    if not paths.GENOMICS_DB.exists():
        print(f"missing database: {paths.GENOMICS_DB}", file=sys.stderr)
        return 1

    query_files = sorted((paths.ROOT / "sql").glob("q*.sql"))
    if not query_files:
        # Not a valid state: the queries are deliverables and are baked into the
        # image. Finding none means sql/ did not make it in, so fail loudly
        # rather than exiting 0 and leaving outputs/sql/ silently empty.
        print(f"no sql/q*.sql files found under {paths.ROOT / 'sql'}", file=sys.stderr)
        return 1

    # read_only=True: the packet database must stay byte-identical.
    con = duckdb.connect(str(paths.GENOMICS_DB), read_only=True)
    try:
        for path in query_files:
            destination = paths.SQL_OUTPUTS / f"{path.stem}.csv"
            frame = con.execute(path.read_text()).df()
            frame.to_csv(destination, index=False)
            print(f"{path.name}: {len(frame)} rows -> {destination}")
    finally:
        con.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
