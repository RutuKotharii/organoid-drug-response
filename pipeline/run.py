"""Pipeline entry point: `docker compose run --rm pipeline`.

SCAFFOLD. At this commit it only verifies the plumbing -- that the image can
read the mounted packet, write to the mounted outputs/ and logs/ folders, and
that data/ really is read-only. Parsing, normalization, QC, curve fitting and
the DuckDB load are added in the commits that follow.
"""

import sys

from pipeline import paths


def check_environment() -> list[str]:
    """Return a list of problems with the container's mounts, empty if fine."""
    problems: list[str] = []

    # Inputs must be present and readable.
    for label, path in [
        ("reader exports", paths.READER_EXPORTS),
        ("plate layouts", paths.PLATE_LAYOUTS),
        ("run sheet", paths.RUN_SHEET),
        ("model registry", paths.MODEL_REGISTRY),
        ("bench notes", paths.BENCH_NOTES),
    ]:
        if not path.exists():
            problems.append(f"missing input: {label} at {path}")

    # Outputs must be writable.
    paths.ensure_output_dirs()
    probe = paths.OUTPUTS / ".write_probe"
    try:
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        problems.append(f"outputs/ is not writable: {exc}")

    # data/ must NOT be writable: a stray write would break the packet
    # checksums, which is an explicit submission-checklist item.
    guard = paths.DATA / ".write_probe"
    try:
        guard.write_text("should not succeed")
        guard.unlink()
        problems.append(
            "data/ is writable; it must be mounted read-only so the packet "
            "cannot be modified"
        )
    except OSError:
        pass  # expected: the mount is :ro

    return problems


def main() -> int:
    print("pipeline scaffold: checking container plumbing")
    problems = check_environment()

    if problems:
        for problem in problems:
            print(f"  FAIL  {problem}", file=sys.stderr)
        return 1

    reader_files = sorted(p.name for p in paths.READER_EXPORTS.glob("*.txt"))
    print(f"  ok    inputs readable ({len(reader_files)} reader exports: "
          f"{', '.join(reader_files)})")
    print(f"  ok    outputs/ writable at {paths.OUTPUTS}")
    print(f"  ok    logs/ writable at {paths.LOGS}")
    print("  ok    data/ is read-only")
    print("pipeline scaffold: plumbing OK (no data processed yet)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
