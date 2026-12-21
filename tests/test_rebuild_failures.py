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
    return tmp_path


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
