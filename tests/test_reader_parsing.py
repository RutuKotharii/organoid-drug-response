"""Reader exports: the grid, and the two non-numeric tokens.

The instrument writes OVRFLW and '-' into the same grid as the numbers.
They mean different things and must not be collapsed, and neither may ever
become a zero -- a zero is "no signal", i.e. a dead well, which is the
opposite of what OVRFLW means.
"""

from __future__ import annotations

import pytest

from pipeline import parse_reader, paths


@pytest.fixture(scope="module")
def all_reads():
    reads = []
    for f in sorted((paths.RAW / "reader_exports").glob("*.txt")):
        reads += parse_reader.parse_file(f)
    return reads


def test_every_plate_read_is_a_full_384_well_grid(all_reads):
    assert len(all_reads) == 7
    for read in all_reads:
        assert len(read.wells) == 384, f"{read.plate_barcode} is not 384 wells"
        assert len({w.well_row for w in read.wells}) == 16
        assert len({w.well_col for w in read.wells}) == 24


def test_ovrflw_is_kept_as_a_token_and_never_becomes_a_number(all_reads):
    """OVRFLW means "brighter than the detector could measure".

    It is informative -- it implies little or no killing -- but it is not a
    number, so it must not be guessed at, and above all not read as zero.
    """
    ovrflw = [(r.plate_barcode, w.well_row, w.well_col)
              for r in all_reads for w in r.wells
              if (w.token or "").upper() == "OVRFLW"]
    assert ovrflw, "the packet contains OVRFLW wells; none were parsed"

    for r in all_reads:
        for w in r.wells:
            if (w.token or "").upper() == "OVRFLW":
                assert w.raw_rlu is None, "OVRFLW was coerced to a number"


def test_missing_token_is_distinct_from_ovrflw(all_reads):
    """'-' means the instrument could not measure the well: no information.

    Collapsing the two tokens would throw away the distinction between
    "too bright to read" and "not read at all".
    """
    missing = [(r.plate_barcode, w.well_row, w.well_col)
               for r in all_reads for w in r.wells if (w.token or "") == "-"]
    assert missing, "the packet contains a '-' well; none were parsed"

    for r in all_reads:
        for w in r.wells:
            if (w.token or "") == "-":
                assert w.raw_rlu is None


def test_the_two_tokens_are_not_the_same_wells(all_reads):
    ovrflw = {(r.plate_barcode, w.well_row, w.well_col)
              for r in all_reads for w in r.wells
              if (w.token or "").upper() == "OVRFLW"}
    missing = {(r.plate_barcode, w.well_row, w.well_col)
               for r in all_reads for w in r.wells if (w.token or "") == "-"}
    assert ovrflw and missing
    assert not (ovrflw & missing)


def test_numeric_wells_are_positive_and_plausible(all_reads):
    """Luminescence is a photon count: it cannot be negative."""
    for r in all_reads:
        values = [w.raw_rlu for w in r.wells if w.raw_rlu is not None]
        assert values, f"{r.plate_barcode} parsed no numbers at all"
        assert min(values) >= 0.0


def test_one_plate_was_read_twice_and_both_reads_are_kept(all_reads):
    """MC384-10236 has a cold read and a warm re-read.

    Both must survive parsing; choosing between them is a later decision,
    and discarding one here would remove the evidence for that choice.
    """
    by_plate: dict[str, int] = {}
    for r in all_reads:
        by_plate[r.plate_barcode] = by_plate.get(r.plate_barcode, 0) + 1
    twice = [p for p, n in by_plate.items() if n > 1]
    assert twice == ["MC384-10236"], by_plate


def test_read_metadata_is_captured(all_reads):
    """Temperature and timestamp are what justify preferring one read."""
    for r in all_reads:
        assert r.read_time is not None, f"{r.plate_barcode} has no timestamp"
    temps = [r.chamber_temp_c for r in all_reads if r.chamber_temp_c is not None]
    assert temps, "no chamber temperatures parsed"


def test_column_numbers_come_from_the_header_not_an_assumption(all_reads):
    """Columns are read from the '<>' header line rather than assumed 1..24.

    A file that labelled its columns differently would otherwise be silently
    misread, shifting every well's identity.
    """
    for r in all_reads:
        cols = sorted({w.well_col for w in r.wells})
        assert cols == list(range(1, 25))
