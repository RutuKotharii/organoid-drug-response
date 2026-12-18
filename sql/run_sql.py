"""Challenge 2 runner: `docker compose run --rm sql`

Executes every sql/q*.sql against data/genomics.duckdb and writes each result
to outputs/sql/q<N>.csv.

SCAFFOLD. The runner itself is real; there are no q*.sql files to run yet, so
at this commit it reports that and exits cleanly.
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
        print("no sql/q*.sql files yet (scaffold build); nothing to run")
        return 0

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
