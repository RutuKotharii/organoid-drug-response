"""The app's edit flows, driven click by click through Streamlit's AppTest.

Validation tests call the rules directly; these drive the real screens. They
exist because two bugs lived in the wiring between widgets, where no
validation test could see them:

  * Confirming a canonicalized barcode ("mc384-10241" -> "MC384-10241")
    recorded nothing. The confirm click reruns the script, the form reports
    itself not submitted on that run, and the handler returned early.
  * After the first manual exclusion, every later preview crashed: the
    Exclude and Restore tabs both drew the pending preview, so its buttons
    appeared twice and Streamlit refused the duplicate key. Restoring a well
    could never work at all.

Every test runs against a scratch ledger and database, never the real ones.
"""

from __future__ import annotations

import json
import logging

import pytest

pytest.importorskip("streamlit")
import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from app import engine  # noqa: E402
from pipeline import database, paths, run  # noqa: E402

PLATE = "MC384-10233"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MANUAL_LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(paths, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(paths, "CURATED_DB", tmp_path / "organoid.duckdb")
    # The app configures logging itself, and that opens the log file in "w"
    # mode. Pointed at the real logs/pipeline.jsonl it would overwrite the
    # pipeline run's log, which test_logging_completeness then checks.
    monkeypatch.setattr(paths, "PIPELINE_LOG", tmp_path / "pipeline.jsonl")
    monkeypatch.setattr(engine, "_configured", False)
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level

    built = run.build()
    database.load(models=built.models, runs=built.runs, layouts=built.layouts,
                  plates=built.plates, qc_results=built.qc_results,
                  curves=built.curves, corrections=built.corrections,
                  flags=built.flags, replay=built.replay)
    st.cache_data.clear()       # cached frames must not leak between tests

    at = AppTest.from_file("app/main.py", default_timeout=180)
    at.run()
    at.sidebar.text_input(key="initials").set_value("QA").run()
    at.sidebar.radio(key="screen").set_value("Data entry").run()
    assert not at.exception, [e.value for e in at.exception]
    yield at

    for handler in list(root.handlers):
        if handler not in saved_handlers:
            root.removeHandler(handler)
            handler.close()
    for handler in saved_handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(saved_level)


def _ledger() -> list[dict]:
    if not paths.MANUAL_LEDGER.exists():
        return []
    return [json.loads(l) for l in
            paths.MANUAL_LEDGER.read_text().splitlines() if l.strip()]


def _no_crash(at):
    assert not at.exception, [str(e.value)[:300] for e in at.exception]


def _exclude(at, wells: list[str]) -> None:
    at.selectbox(key="ex_plate").set_value(PLATE).run()
    options = at.multiselect(key="ex_wells").options
    picks = [o for o in options if o.split()[0] in wells]
    at.multiselect(key="ex_wells").set_value(picks).run()
    at.button(key="ex_preview").click().run()
    _no_crash(at)
    at.button(key="apply_ex").click().run()
    _no_crash(at)


# --------------------------------------------------------------------------
# registration
# --------------------------------------------------------------------------

def _fill_registration(at, barcode: str) -> None:
    import datetime as dt
    next(t for t in at.text_input if t.label == "Plate barcode").set_value(barcode)
    at.date_input[0].set_value(dt.date(2026, 11, 1))
    at.date_input[1].set_value(dt.date(2026, 11, 2))
    at.date_input[2].set_value(dt.date(2026, 11, 5))
    next(b for b in at.button if b.label == "Register run").click().run()
    _no_crash(at)


def test_confirming_a_canonicalized_barcode_registers_it(app):
    _fill_registration(app, " mc384-10241 ")
    assert _ledger() == [], "nothing may be written before confirmation"
    assert any("MC384-10241" in i.value for i in app.info)

    app.button(key="confirm_registration").click().run()
    _no_crash(app)
    registrations = [e for e in _ledger() if e["event"] == "register_run"]
    assert [e["plate_barcode"] for e in registrations] == ["MC384-10241"]
    assert any("Registered" in s.value for s in app.success)


def test_cancelling_a_canonicalized_registration_records_nothing(app):
    _fill_registration(app, " mc384-10241 ")
    app.button(key="cancel_registration").click().run()
    _no_crash(app)
    assert _ledger() == []


def test_a_clean_barcode_registers_without_a_confirm_step(app):
    _fill_registration(app, "MC384-10240")
    assert [e["plate_barcode"] for e in _ledger()] == ["MC384-10240"]


# --------------------------------------------------------------------------
# excluding and restoring
# --------------------------------------------------------------------------

def test_a_second_exclusion_after_the_first_does_not_crash(app):
    _exclude(app, ["G5"])
    _exclude(app, ["G6"])
    assert [e["well"] for e in _ledger()] == ["G5", "G6"]


def test_a_hand_excluded_well_can_be_restored_through_the_screen(app):
    _exclude(app, ["G5"])
    options = app.multiselect(key="un_wells").options
    app.multiselect(key="un_wells").set_value(options).run()
    app.text_input(key="un_reason").set_value("re-checked, the well is clean").run()
    app.button(key="un_preview").click().run()
    _no_crash(app)
    app.button(key="apply_un").click().run()
    _no_crash(app)
    assert [e["event"] for e in _ledger()] == ["exclude_well", "unexclude_well"]


def test_the_row_shortcut_excludes_the_whole_row_as_one_batch(app):
    app.selectbox(key="ex_plate").set_value(PLATE).run()
    app.selectbox(key="ex_row").set_value("G").run()
    app.button(key="ex_add_row").click().run()
    _no_crash(app)
    selected = app.multiselect(key="ex_wells").value
    assert len(selected) == 24 and all(s.startswith("G") for s in selected)

    app.button(key="ex_preview").click().run()
    app.button(key="apply_ex").click().run()
    _no_crash(app)
    events = _ledger()
    assert len(events) == 24
    assert len({e["batch_id"] for e in events}) == 1


def test_select_batch_restores_every_well_excluded_together(app):
    _exclude(app, ["G5", "G6", "G7"])
    app.button(key="un_add_batch").click().run()
    _no_crash(app)
    assert len(app.multiselect(key="un_wells").value) == 3


def test_changing_the_selection_after_preview_voids_the_preview(app):
    """Apply must never record wells other than the ones previewed."""
    app.selectbox(key="ex_plate").set_value(PLATE).run()
    options = app.multiselect(key="ex_wells").options
    app.multiselect(key="ex_wells").set_value(options[:1]).run()
    app.button(key="ex_preview").click().run()
    assert any(b.key == "apply_ex" for b in app.button)

    app.multiselect(key="ex_wells").set_value(options[:2]).run()
    assert not any(b.key == "apply_ex" for b in app.button)
    assert _ledger() == []


def test_a_plate_read_twice_lists_each_well_once(app):
    """MC384-10236 was read twice; only the read that counts is offered."""
    app.selectbox(key="ex_plate").set_value("MC384-10236").run()
    wells = [o.split()[0] for o in app.multiselect(key="ex_wells").options]
    assert len(wells) == len(set(wells))


def test_every_screen_still_renders(app):
    for screen in ("Overview", "Plate view", "Results", "Compare models",
                   "Data entry", "Audit trail"):
        app.sidebar.radio(key="screen").set_value(screen).run()
        _no_crash(app)


# --------------------------------------------------------------------------
# withdrawing an upload (the upload widget itself cannot be driven by
# AppTest; tests/test_upload.py covers what happens behind it)
# --------------------------------------------------------------------------

def test_an_uploaded_reread_can_be_withdrawn_through_the_screen(app):
    from pipeline import ledger, validation
    from tests.test_upload import MAX, _export

    content = _export(PLATE)
    event = validation.validate_upload(
        filename="LS9_20261110_0930.txt", content=content, initials="QA",
        registered_barcodes=[PLATE], plates_with_data=[PLATE],
        loaded_reads=[], packet_filenames=[], active_uploads={},
        max_bytes=MAX).value["event"]
    stored = paths.UPLOADS / event["stored_as"]
    stored.parent.mkdir(parents=True)
    stored.write_bytes(content)
    ledger.append(event)
    engine.rebuild()
    st.cache_data.clear()
    app.run()

    app.text_input(key="wd_reason").set_value("wrong plate exported").run()
    app.button(key="wd_preview").click().run()
    _no_crash(app)
    assert any("becomes the one that counts again" in w.value
               for w in app.warning)
    app.button(key="apply_wd").click().run()
    _no_crash(app)

    assert [e["event"] for e in _ledger()] == ["upload_export",
                                                "withdraw_export"]
    assert stored.exists(), "withdrawing must not delete the uploaded file"


# --------------------------------------------------------------------------
# flagging
# --------------------------------------------------------------------------

def test_a_well_can_be_flagged_and_unflagged_through_the_screen(app):
    app.radio(key="ex_action").set_value(app.radio(key="ex_action").options[1]).run()
    app.selectbox(key="ex_plate").set_value(PLATE).run()
    options = app.multiselect(key="ex_wells").options
    app.multiselect(key="ex_wells").set_value(
        [o for o in options if o.split()[0] in ("G5", "G6")]).run()
    app.button(key="ex_preview").click().run()
    _no_crash(app)
    assert any("stay in every calculation" in w.value for w in app.warning)
    app.button(key="apply_ex").click().run()
    _no_crash(app)
    assert [e["event"] for e in _ledger()] == ["flag_well", "flag_well"]

    app.radio(key="un_action").set_value("A flag").run()
    app.multiselect(key="uf_wells").set_value(
        app.multiselect(key="uf_wells").options[:1]).run()
    app.text_input(key="uf_reason").set_value("looks fine on re-read").run()
    app.button(key="uf_preview").click().run()
    app.button(key="apply_un").click().run()
    _no_crash(app)
    assert [e["event"] for e in _ledger()][-1] == "unflag_well"


def test_flagged_wells_render_on_every_screen(app):
    from pipeline import ledger
    ledger.append({"event": "flag_well", "plate_barcode": PLATE, "well": "G5",
                   "reason": "meniscus looked odd", "operator": "QA"})
    engine.rebuild()
    st.cache_data.clear()
    for screen in ("Plate view", "Results", "Audit trail"):
        app.sidebar.radio(key="screen").set_value(screen).run()
        _no_crash(app)
    assert any(len(d.value) for d in app.dataframe)


def test_a_failed_rebuild_cannot_be_applied_twice(app, monkeypatch):
    """The preview used to stay on screen when the rebuild after Apply
    failed, and a second click recorded the same edit again. Now the failure
    is a message, not a crash, and the preview is gone."""
    def failing_rebuild():
        raise RuntimeError("rebuild failed")
    monkeypatch.setattr(engine, "rebuild", failing_rebuild)
    app.selectbox(key="ex_plate").set_value(PLATE).run()
    options = app.multiselect(key="ex_wells").options
    app.multiselect(key="ex_wells").set_value(
        [o for o in options if o.split()[0] == "G5"]).run()
    app.button(key="ex_preview").click().run()
    app.button(key="apply_ex").click().run()
    _no_crash(app)
    assert any("could not be rebuilt" in e.value for e in app.error)
    assert not any(b.key == "apply_ex" for b in app.button)
    assert len(_ledger()) == 1


def test_an_edit_that_would_break_the_rebuild_is_refused_on_screen(app, monkeypatch):
    def broken_load(**kwargs):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(database, "load", broken_load)
    app.selectbox(key="ex_plate").set_value(PLATE).run()
    options = app.multiselect(key="ex_wells").options
    app.multiselect(key="ex_wells").set_value(
        [o for o in options if o.split()[0] == "G5"]).run()
    app.button(key="ex_preview").click().run()
    app.button(key="apply_ex").click().run()
    _no_crash(app)
    assert any("nothing was recorded" in e.value for e in app.error)
    assert _ledger() == []


def test_a_failed_rebuild_button_says_so_and_keeps_the_app(app, monkeypatch):
    def failing_rebuild():
        raise RuntimeError("rebuild failed")
    monkeypatch.setattr(engine, "rebuild", failing_rebuild)
    next(b for b in app.sidebar.button
         if b.label == "Rebuild from raw files").click().run()
    _no_crash(app)
    assert any("Rebuild failed" in e.value for e in app.sidebar.error)


def test_a_screen_that_fails_shows_an_error_not_a_crash(app, monkeypatch):
    from app import db

    def broken(*args, **kwargs):
        raise RuntimeError("query failed")
    monkeypatch.setattr(db, "wells", broken)
    app.sidebar.radio(key="screen").set_value("Plate view").run()
    _no_crash(app)
    assert any("Something went wrong on this screen" in e.value
               for e in app.error)
    app.sidebar.radio(key="screen").set_value("Overview").run()
    _no_crash(app)
