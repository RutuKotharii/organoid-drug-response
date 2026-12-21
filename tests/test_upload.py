"""Uploading a reader export in the app, and withdrawing it again.

Three layers, tested separately so a failure says which one broke:

  VALIDATION  validate_upload / validate_withdrawal refuse what would later do
              damage, while the person holding the file is still at the screen.
  LEDGER      upload_export / withdraw_export replay with latest-wins, append
              only, exactly like excluding and restoring a well.
  PIPELINE    an upload in force is read alongside the packet's exports; a
              withdrawn, missing or edited one is not, and the build never
              crashes over it.

The synthetic exports are cut from a real packet export, so they exercise the
real parser rather than a format invented for the test.
"""

from __future__ import annotations

import hashlib
import json

import duckdb
import pytest

from pipeline import database, ledger, paths, run, validation

SOURCE = paths.READER_EXPORTS / "LS9_20261106_1402.txt"
NEW_PLATE = "MC384-10240"        # registered in the test, never in the packet
REREAD_PLATE = "MC384-10233"     # in the packet, passes QC, LAYOUT-A
MAX = 5 * 1024 * 1024


def _export(plate_id: str, read_time: str = "11/10/2026 09:30:00") -> bytes:
    """One-plate export: the packet's MC384-10233 block, relabelled."""
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    header = lines[:6]
    start = lines.index("[Plate 1 of 3]")
    end = lines.index("[End Plate 1]")
    block = lines[start:end + 1]
    block[0] = "[Plate 1 of 1]"
    block = [f"Plate ID: {plate_id}" if l.startswith("Plate ID:") else
             f"Read Time: {read_time}" if l.startswith("Read Time:") else l
             for l in block]
    return ("\n".join(header + [""] + block) + "\n").encode("utf-8")


def _validate(content: bytes, name: str = "LS9_20261110_0930.txt", **over):
    kwargs = dict(
        filename=name, content=content, initials="QA",
        registered_barcodes=[REREAD_PLATE, NEW_PLATE],
        plates_with_data=[REREAD_PLATE],
        loaded_reads=[(REREAD_PLATE, "2026-11-06 14:05:47")],
        packet_filenames=["LS9_20261106_1402.txt"],
        active_uploads={}, max_bytes=MAX)
    kwargs.update(over)
    return validation.validate_upload(**kwargs)


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def test_a_valid_export_for_a_registered_plate_passes():
    result = _validate(_export(NEW_PLATE))
    assert result.ok, result.messages()
    event = result.value["event"]
    assert event["event"] == "upload_export"
    assert event["plates"] == [NEW_PLATE]
    assert event["sha256"] == hashlib.sha256(_export(NEW_PLATE)).hexdigest()
    assert event["stored_as"] == f"{event['sha256'][:12]}/LS9_20261110_0930.txt"
    assert event["operator"] == "QA" and event["reason"]
    assert result.value["rereads"] == []


def test_a_plate_with_no_registered_run_is_refused_and_told_to_register():
    """Loading it would stop every later rebuild: run.build refuses to guess
    which model an unregistered plate belongs to."""
    result = _validate(_export("MC384-10299"))
    assert not result.ok
    assert any("Register" in m for m in result.messages())


def test_a_reread_is_allowed_but_reported():
    result = _validate(_export(REREAD_PLATE))
    assert result.ok, result.messages()
    assert result.value["rereads"] == [REREAD_PLATE]


def test_repeating_a_read_already_loaded_is_refused():
    """Same plate, same read time: a copy, not a re-read."""
    result = _validate(_export(REREAD_PLATE, "11/06/2026 14:05:47"))
    assert not result.ok
    assert any("already loaded" in m for m in result.messages())


def test_a_file_that_is_not_a_reader_export_is_refused():
    result = _validate(b"Plate,Well,RLU\nMC384-10240,A1,1000\n")
    assert not result.ok
    assert any("does not read as a reader export" in m
               for m in result.messages())


def test_a_truncated_export_is_refused():
    """A file cut off mid-plate must not load a partial grid."""
    content = _export(NEW_PLATE).decode().split("[End Plate 1]")[0]
    result = _validate(content.encode())
    assert not result.ok


def test_an_empty_file_is_refused():
    assert not _validate(b"").ok


def test_a_file_over_the_size_limit_is_refused_before_parsing():
    result = _validate(_export(NEW_PLATE), max_bytes=100)
    assert not result.ok
    assert any("MB" in m for m in result.messages())


def test_a_binary_file_is_refused():
    result = _validate(b"\xff\xfe\x00\x01PK\x03\x04")
    assert not result.ok
    assert any("not plain text" in m for m in result.messages())


def test_only_txt_files_are_accepted():
    assert not _validate(_export(NEW_PLATE), name="export.xlsx").ok


def test_a_path_in_the_file_name_is_reduced_to_the_name():
    """A crafted name must not place the file outside the uploads folder."""
    result = _validate(_export(NEW_PLATE), name="../../etc/LS9_evil.txt")
    assert result.ok, result.messages()
    stored = result.value["event"]["stored_as"]
    assert ".." not in stored and stored.endswith("/LS9_evil.txt")


def test_reusing_a_packet_export_name_is_refused():
    result = _validate(_export(NEW_PLATE), name="LS9_20261106_1402.txt")
    assert not result.ok


def test_uploading_the_same_file_twice_is_refused():
    first = _validate(_export(NEW_PLATE)).value["event"]
    again = _validate(_export(NEW_PLATE),
                      active_uploads={first["stored_as"]: first})
    assert not again.ok
    assert any("already uploaded" in m for m in again.messages())


def test_an_upload_needs_initials():
    assert not _validate(_export(NEW_PLATE), initials="").ok


def test_withdrawing_needs_a_reason_and_an_upload_in_force():
    event = _validate(_export(NEW_PLATE)).value["event"]
    active = {event["stored_as"]: event}
    assert not validation.validate_withdrawal(
        stored_as=event["stored_as"], reason="", initials="QA",
        active_uploads=active).ok
    assert not validation.validate_withdrawal(
        stored_as="nope/x.txt", reason="wrong plate exported",
        initials="QA", active_uploads=active).ok
    ok = validation.validate_withdrawal(
        stored_as=event["stored_as"], reason="wrong plate exported",
        initials="QA", active_uploads=active)
    assert ok.ok and ok.value["event"] == "withdraw_export"


# --------------------------------------------------------------------------
# ledger
# --------------------------------------------------------------------------

@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """A private ledger, uploads folder and database for each test."""
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    return tmp_path


def _upload(content: bytes, name: str = "LS9_20261110_0930.txt") -> dict:
    """Do what the app's Apply button does: save the file, then record it."""
    event = _validate(content, name=name).value["event"]
    destination = paths.UPLOADS / event["stored_as"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return ledger.append(event)


def _withdraw(event: dict) -> dict:
    return ledger.append({"event": "withdraw_export",
                          "stored_as": event["stored_as"],
                          "file": event["file"], "plates": event["plates"],
                          "reason": "wrong plate exported", "operator": "QA"})


def _register(barcode: str = NEW_PLATE) -> None:
    ledger.append({"event": "register_run", "plate_barcode": barcode,
                   "model_id": "ORG-LU-014", "layout_id": "LAYOUT-A",
                   "seeded_on": "2026-11-07", "treated_on": "2026-11-08",
                   "read_on": "2026-11-10", "notes": "", "operator": "QA",
                   "reason": "run registered at the bench by QA"})


def test_withdrawing_appends_and_the_upload_stops_being_in_force(scratch):
    event = _upload(_export(NEW_PLATE))
    assert event["stored_as"] in ledger.replay().uploads
    _withdraw(event)
    state = ledger.replay()
    assert state.uploads == {}
    assert [e["event"] for e in state.events] == ["upload_export",
                                                  "withdraw_export"]


def test_withdrawing_something_not_uploaded_is_refused(scratch):
    ledger.append({"event": "withdraw_export", "stored_as": "abc/x.txt",
                   "reason": "never uploaded", "operator": "QA"})
    assert len(ledger.replay().refused) == 1


def test_a_ledger_line_pointing_outside_the_uploads_folder_is_refused(scratch):
    ledger.append({"event": "upload_export", "stored_as": "../../x.txt",
                   "sha256": "0" * 64, "reason": "hand-edited", "operator": "QA"})
    assert len(ledger.replay().refused) == 1


# --------------------------------------------------------------------------
# pipeline
# --------------------------------------------------------------------------

def _reads(built, barcode):
    return sorted(((p.read.read_time, p.is_superseded) for p in built.plates
                   if p.plate_barcode == barcode), key=lambda r: r[0])


def test_a_new_plate_upload_is_processed_and_withdrawal_removes_it(scratch):
    _register()
    event = _upload(_export(NEW_PLATE))

    built = run.build()
    assert [s for _, s in _reads(built, NEW_PLATE)] == [False]
    assert any(NEW_PLATE in c.plate_barcodes for c in built.curves)

    _withdraw(event)
    built = run.build()
    assert _reads(built, NEW_PLATE) == []
    assert not any(NEW_PLATE in c.plate_barcodes for c in built.curves)


def test_a_reread_takes_over_and_withdrawing_it_restores_the_original(scratch):
    """The user's requirement: a re-read must be revertible."""
    before = _reads(run.build(), REREAD_PLATE)
    assert [s for _, s in before] == [False]

    event = _upload(_export(REREAD_PLATE))
    reads = _reads(run.build(), REREAD_PLATE)
    assert len(reads) == 2
    assert reads[0][1] is True, "the original read should now be superseded"
    assert reads[1][1] is False, "the newer, uploaded read should count"

    _withdraw(event)
    assert _reads(run.build(), REREAD_PLATE) == before


def test_an_upload_edited_on_disk_is_not_loaded_and_is_flagged(scratch):
    _register()
    event = _upload(_export(NEW_PLATE))
    stored = paths.UPLOADS / event["stored_as"]
    stored.write_bytes(stored.read_bytes().replace(b"\t2", b"\t9", 5))

    built = run.build()
    assert _reads(built, NEW_PLATE) == []
    codes = [f.code for f in built.flags]
    assert "upload_checksum_mismatch" in codes


def test_an_upload_whose_file_is_gone_is_flagged_not_fatal(scratch):
    _register()
    event = _upload(_export(NEW_PLATE))
    (paths.UPLOADS / event["stored_as"]).unlink()

    built = run.build()
    assert _reads(built, NEW_PLATE) == []
    assert "upload_missing" in [f.code for f in built.flags]


def test_a_stray_file_in_the_uploads_folder_is_ignored(scratch):
    """Only files the ledger names are read."""
    stray = paths.UPLOADS / "deadbeef0000" / "LS9_stray.txt"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(_export(REREAD_PLATE))
    assert len(_reads(run.build(), REREAD_PLATE)) == 1


def test_withdrawing_strands_hand_exclusions_with_a_flag(scratch):
    """Agreed behaviour: an exclusion on a plate whose only export was
    withdrawn stops applying and raises a flag, rather than vanishing."""
    _register()
    event = _upload(_export(NEW_PLATE))
    ledger.append({"event": "exclude_well", "plate_barcode": NEW_PLATE,
                   "well": "G5", "reason": "bubble in well", "operator": "QA"})
    _withdraw(event)

    built = run.build()
    refused = [f for f in built.flags if f.code == "ledger_record_refused"]
    assert len(refused) == 1 and refused[0].requires_confirmation


def test_the_audit_log_and_uploads_view_mirror_the_upload_history(scratch):
    _register()
    event = _upload(_export(NEW_PLATE))
    built = run.build()
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay)
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        rows = con.execute("SELECT action, target, new_value FROM audit_log "
                           "WHERE action = 'upload_export'").fetchall()
        assert rows == [("upload_export", event["stored_as"], NEW_PLATE)]
        assert con.execute("SELECT count(*) FROM uploads_current"
                           ).fetchone()[0] == 1
    finally:
        con.close()

    _withdraw(event)
    built = run.build()
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay)
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        assert con.execute("SELECT count(*) FROM uploads_current"
                           ).fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM audit_log WHERE action IN "
                           "('upload_export', 'withdraw_export')"
                           ).fetchone()[0] == 2
    finally:
        con.close()


def test_the_packet_build_is_unchanged_when_nothing_is_uploaded(scratch):
    """The feature must cost the existing results nothing."""
    built = run.build()
    assert len(built.plates) == 7
    assert len(built.curves) == 48
    assert not [f for f in built.flags if f.code.startswith("upload_")]


def test_the_ledger_stores_the_upload_as_one_json_line(scratch):
    event = _upload(_export(NEW_PLATE))
    lines = paths.MANUAL_LEDGER.read_text().strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    for key in ("event", "ts", "operator", "reason", "stored_as", "sha256",
                "plates"):
        assert record[key], key
    assert record["stored_as"] == event["stored_as"]
