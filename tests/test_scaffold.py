"""Smoke tests for the container itself.

These prove the test runner works and that the image sees the packet it is
supposed to process. Real parsing, QC, curve-fitting and validation tests
replace and extend these in later commits.
"""

from pipeline import paths


def test_packet_inputs_are_visible():
    """The raw inputs Challenge 1 needs are mounted and readable."""
    assert paths.READER_EXPORTS.is_dir()
    assert paths.PLATE_LAYOUTS.exists()
    assert paths.RUN_SHEET.exists()
    assert paths.MODEL_REGISTRY.exists()
    assert paths.BENCH_NOTES.exists()


def test_three_reader_exports_present():
    """The packet ships exactly three reader sessions."""
    exports = sorted(paths.READER_EXPORTS.glob("*.txt"))
    assert len(exports) == 3, [p.name for p in exports]


def test_genomics_database_present():
    """Challenge 2's database is mounted too."""
    assert paths.GENOMICS_DB.exists()


def test_data_mount_is_read_only():
    """data/ must be read-only so the packet checksums keep passing."""
    probe = paths.DATA / ".pytest_write_probe"
    try:
        probe.write_text("should not succeed")
    except OSError:
        return  # expected inside the container
    probe.unlink()
    raise AssertionError("data/ is writable; it should be mounted read-only")
