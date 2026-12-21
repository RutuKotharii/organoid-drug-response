"""Single source of truth for every path the pipeline reads or writes.

Paths are resolved from the repo root so the code behaves identically inside
the container (/work) and on a host during development.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# --- inputs (read-only; mounted :ro in docker-compose.yml) ---
DATA = ROOT / "data"
RAW = DATA / "raw"
READER_EXPORTS = RAW / "reader_exports"
PLATE_LAYOUTS = RAW / "plate_layouts.xlsx"
RUN_SHEET = RAW / "run_sheet.csv"
MODEL_REGISTRY = RAW / "model_registry.csv"
BENCH_NOTES = RAW / "bench_notes.md"
GENOMICS_DB = DATA / "genomics.duckdb"

# --- outputs (writable mounts) ---
OUTPUTS = ROOT / "outputs"
CURATED_DB = OUTPUTS / "organoid.duckdb"
SQL_OUTPUTS = OUTPUTS / "sql"

# The app's append-only ledger of manual edits.
#
# It lives OUTSIDE the curated database on purpose. `database.load()` replaces
# organoid.duckdb with a new file on every run, so anything kept in that file is
# destroyed by the next rebuild -- which is exactly the "hours of curation lost
# to a routine rerun" failure the app exists to prevent. The ledger is the
# durable record; the curated database holds a replayed MIRROR of it, rebuilt
# from here each time. Nothing in the pipeline may ever write to or delete
# this file; tests/test_manual_edits.py enforces that as a contract.
MANUAL_LEDGER = OUTPUTS / "manual_entries.jsonl"

# Reader exports uploaded through the app. NOT data/raw/reader_exports/: data/
# is mounted read-only and must stay byte-identical to the packet. Each file
# is stored under the first 12 hex characters of its SHA-256
# (uploads/<sha12>/<original name>), so re-uploading a withdrawn file, or two
# different files with one name, can never overwrite anything. A file here is
# read ONLY while the ledger holds an active upload_export event for it with a
# matching checksum; a stray or edited file is ignored and flagged.
UPLOADS = OUTPUTS / "uploads"

# Report figures are deliverables, not build artifacts: they are committed so
# a reviewer sees them without running the pipeline, and so the Challenge 3
# memo can embed a path that renders on GitHub. Everything else the pipeline
# writes (the database, the logs) stays out of version control.
FIGURES = ROOT / "docs" / "figures"

LOGS = ROOT / "logs"
PIPELINE_LOG = LOGS / "pipeline.jsonl"


def ensure_output_dirs() -> None:
    """Create the writable output folders if a fresh clone has them empty."""
    for folder in (OUTPUTS, SQL_OUTPUTS, LOGS):
        folder.mkdir(parents=True, exist_ok=True)
