"""What happens when an edit cannot be built.

Found by hand, not by a test: an uploaded export with its 'Read Time:' line
missing was accepted, recorded with a read time of None, and then failed the
NOT NULL on plate_reads.read_time half-way through writing the database. At
the time load() deleted the old database first, so the failure left a file
with three tables and no plates, the app showed nothing at all, and every
later rebuild failed the same way because the upload was replayed each time.

Each layer now holds on its own:
  * the parser refuses a plate without a readable read time, so the upload is
    refused at the screen;
  * an upload recorded before that rule existed is skipped with a flag, and
    the rest of the build goes on;
  * a load that fails for any reason leaves the previous database whole.
"""

from __future__ import annotations

import logging

import duckdb
import pytest

from pipeline import database, ledger, paths, parse_reader, run
from tests.test_upload import NEW_PLATE, _export, _register, _validate


def _without_read_time(content: bytes) -> bytes:
    return b"\n".join(l for l in content.split(b"\n")
                      if not l.startswith(b"Read Time:"))


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    # engine.practice switches on the app's logging; it must write to a
    # scratch log, or it appends to the real one test_logging_completeness
    # checks, and stays installed for every test after this one.
    monkeypatch.setattr(paths, "PIPELINE_LOG", tmp_path / "pipeline.jsonl")
    from app import engine
    monkeypatch.setattr(engine, "_configured", False)
    root = logging.getLogger()
    saved, level = list(root.handlers), root.level
    yield tmp_path
    for handler in list(root.handlers):
        if handler not in saved:
            root.removeHandler(handler)
            handler.close()
    for handler in saved:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(level)


def _load(built):
    return database.load(
        models=built.models, runs=built.runs, layouts=built.layouts,
        plates=built.plates, qc_results=built.qc_results, curves=built.curves,
        corrections=built.corrections, flags=built.flags, replay=built.replay)


def test_the_parser_refuses_a_plate_with_no_read_time():
    with pytest.raises(parse_reader.ReaderParseError, match="Read Time"):
        parse_reader.parse_text(
            _without_read_time(_export(NEW_PLATE)).decode(), name="x.txt")


def test_an_upload_with_no_read_time_is_refused_at_the_screen():
    result = _validate(_without_read_time(_export(NEW_PLATE)),
                       registered_barcodes=[NEW_PLATE])
    assert not result.ok
    assert any("Read Time" in m for m in result.messages())


def test_an_upload_recorded_without_a_read_time_is_skipped_not_fatal(scratch):
    """Exactly the state the bug left behind: the event is in the ledger
    (twice, as it was) and the file is on disk. The build must go on."""
    _register()
    content = _without_read_time(_export(NEW_PLATE))
    stored_as = "deadbeef0000/LS9_20261110_0930.txt"
    (paths.UPLOADS / "deadbeef0000").mkdir(parents=True)
    (paths.UPLOADS / stored_as).write_bytes(content)
    import hashlib
    event = {"event": "upload_export", "file": "LS9_20261110_0930.txt",
             "stored_as": stored_as,
             "sha256": hashlib.sha256(content).hexdigest(),
             "plates": [NEW_PLATE], "read_times": ["None"],
             "reason": "reader export uploaded by QA", "operator": "QA"}
    ledger.append(event)
    ledger.append(event)

    built = run.build()
    assert "upload_unreadable" in {f.code for f in built.flags}
    assert NEW_PLATE not in {p.plate_barcode for p in built.plates}
    counts = _load(built)
    assert counts["plate_reads"] == 7


def test_a_failed_load_leaves_the_previous_database_whole(scratch):
    built = run.build()
    _load(built)
    with pytest.raises(Exception):
        database.load(
            models=built.models, runs=built.runs, layouts=built.layouts,
            plates=built.plates, qc_results=built.qc_results,
            curves=[object()],                  # fails part-way through
            corrections=built.corrections, flags=built.flags,
            replay=built.replay)
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM plate_reads").fetchone() == (7,)
        assert con.execute("SELECT count(*) FROM dose_response").fetchone() == (48,)
    finally:
        con.close()
    assert [p.name for p in scratch.iterdir() if "building" in p.name] == []


# --------------------------------------------------------------------------
# malformed exports: refused with a message, or loaded cleanly -- never a crash
# --------------------------------------------------------------------------

import re  # noqa: E402

from app import engine  # noqa: E402


def _lines(plate=NEW_PLATE):
    return _export(plate).decode().splitlines()


def _join(lines):
    return ("\n".join(lines) + "\n").encode()


def _replace(prefix, new):
    return _join([new if l.startswith(prefix) else l for l in _lines()])


def _drop(prefix):
    return _join([l for l in _lines() if not l.startswith(prefix)])


def _cells(letter, value):
    def fix(l):
        if not re.match(rf"^{letter}\t", l):
            return l
        c = l.split("\t")
        return "\t".join([c[0]] + [value] * (len(c) - 1))
    return _join([fix(l) for l in _lines()])


MALFORMED = {
    # refused at upload, each with its own message
    "blank Plate ID": (_replace("Plate ID:", "Plate ID: "), "Plate ID"),
    "nonsense Plate ID": (_replace("Plate ID:", "Plate ID: ???"), "not a plate barcode"),
    "no Plate ID line": (_drop("Plate ID:"), "Plate ID"),
    "column header 2-25": (_replace("<>", "<>\t" + "\t".join(map(str, range(2, 26)))), "1 to 24"),
    "nan readings": (_cells("A", "nan"), "not a reading"),
    "inf readings": (_cells("A", "inf"), "not a reading"),
    "negative readings": (_cells("A", "-500"), "negative"),
    "units RFU": (_replace("Units:", "Units: RFU"), "RFU"),
    "no read time": (_drop("Read Time:"), "Read Time"),
    "garbage read time": (_replace("Read Time:", "Read Time: yesterday"), "Read Time"),
    "missing row": (_join([l for l in _lines() if not l.startswith("P\t")]), "grid rows"),
    "text readings": (_cells("A", "abc"), "neither a number"),
    "blank readings": (_cells("A", ""), "neither a number"),
    "only a header": (b"LumiScan 9000 Data Export\n", "no plates"),
    "binary junk": (b"\x00\x01\x02" * 100, None),
}

ACCEPTED = {
    "Windows line endings": _join(_lines()).replace(b"\n", b"\r\n"),
    "byte-order mark": b"\xef\xbb\xbf" + _join(_lines()),
    "no chamber temperature": _drop("Chamber Temp"),
    "no units line": _drop("Units:"),
    "all zeros": _join([re.sub(r"\t\d+", "\t0", l) if re.match(r"^[A-P]\t", l)
                        else l for l in _lines()]),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_a_malformed_export_is_refused_with_a_message(case):
    content, says = MALFORMED[case]
    result = _validate(content, registered_barcodes=[NEW_PLATE])
    assert not result.ok, case
    if says:
        assert any(says in m for m in result.messages()), result.messages()


@pytest.mark.parametrize("case", sorted(ACCEPTED))
def test_an_odd_but_valid_export_goes_all_the_way_through(case, scratch):
    """Accepted at the screen, so it must survive a full practice rebuild."""
    _register()
    result = _validate(ACCEPTED[case], registered_barcodes=[NEW_PLATE])
    assert result.ok, result.messages()
    event = result.value["event"]
    engine.practice([event], save=(event["stored_as"], ACCEPTED[case]))


# --------------------------------------------------------------------------
# the practice run: an edit that would break a rebuild is never recorded
# --------------------------------------------------------------------------

def test_an_edit_whose_practice_fails_is_not_recorded(scratch, monkeypatch):
    _load(run.build())

    def broken_load(**kwargs):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(database, "load", broken_load)
    with pytest.raises(engine.NotRecorded, match="disk on fire"):
        engine.apply([{"event": "exclude_well", "plate_barcode": "MC384-10233",
                       "well": "G5", "reason": "bubble", "operator": "QA"}])
    assert not paths.MANUAL_LEDGER.exists()
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM plate_reads").fetchone() == (7,)
    finally:
        con.close()


def test_the_practice_run_leaves_the_real_ledger_and_database_alone(scratch):
    _load(run.build())
    before = paths.CURATED_DB.stat().st_mtime_ns
    engine.practice([{"event": "exclude_well", "plate_barcode": "MC384-10233",
                      "well": "G5", "reason": "bubble", "operator": "QA"}])
    assert not paths.MANUAL_LEDGER.exists()
    assert paths.CURATED_DB.stat().st_mtime_ns == before
