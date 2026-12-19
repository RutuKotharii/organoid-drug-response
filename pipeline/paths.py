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
