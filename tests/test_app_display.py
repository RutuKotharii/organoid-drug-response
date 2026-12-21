"""What the app shows must never crash, and never mislead.

Two classes of failure, both found by checking the code against real data
rather than by reasoning about it:

  CRASH   ORG-BR-045's eight rows carry plateau_observed = false AND a NULL
          fitted plateau, because the plate failed QC. Formatting that NULL
          into a warning string raised TypeError and took the whole page
          down -- 8 of 48 possible selections.

  HIDING  24 wells in this batch read above 125% viability (the highest is
          200%), and the dose-response axis was fixed at 0-125. Those wells
          were drawn off the top of the figure. A measurement nobody can see
          has been deleted as far as the reader is concerned, and hiding
          wells above 100% is the exact bias that makes an inert compound
          look as though it killed something.

Neither was caught by the pipeline's own tests, because neither is a
pipeline fault: the database was right both times and the display was wrong.
"""

from __future__ import annotations

import pytest

from app import charts, db, present

pytestmark = pytest.mark.usefixtures()


def _results():
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")
    return db.results(0)


# --------------------------------------------------------------------------
# nothing crashes
# --------------------------------------------------------------------------

def test_every_curve_renders_without_raising():
    """The regression guard for the ORG-BR-045 crash."""
    results = _results()
    assert not results.empty
    for row in results.to_dict("records"):
        where = f"{row['model_id']}/{row['compound']}"
        try:
            present.ic50(row)
            present.emax(row)
            present.auc(row)
            present.plateau_note(row)
            present.caveats(row)
        except Exception as exc:                       # noqa: BLE001
            pytest.fail(f"rendering {where} raised {exc!r}")


def test_a_failed_plate_renders_every_metric_as_not_tested():
    """Blank would read as 'no effect'. It means 'we could not measure'."""
    results = _results()
    failed = results[results["fit_status"] == "excluded_plate_failed"]
    assert not failed.empty, "expected ORG-BR-045 rows; test would be vacuous"
    for row in failed.to_dict("records"):
        for rendered in (present.ic50(row), present.emax(row),
                         present.auc(row)):
            assert rendered == present.NOT_TESTED
            assert rendered.strip() not in ("", "0", "0.0", "nan")


def test_every_plate_renders_a_heatmap_and_every_curve_a_figure():
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")
    for plate in db.plates_with_data(0):
        wells = db.wells(0, plate)
        for column in ("viability_pct", "raw_rlu"):
            charts.plate_heatmap(wells, value_col=column, title=plate)

    for row in _results().to_dict("records"):
        points = db.curve_wells(0, row["model_id"], row["compound"])
        if not points.empty:
            charts.dose_response(points, row, title="t")


# --------------------------------------------------------------------------
# nothing is hidden
# --------------------------------------------------------------------------

def test_the_y_axis_always_contains_every_well():
    """The regression guard for wells drawn off the top of the figure."""
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")
    for row in _results().to_dict("records"):
        points = db.curve_wells(0, row["model_id"], row["compound"])
        if points.empty:
            continue
        low, high = charts.y_range(points["viability_pct"])
        assert low <= float(points["viability_pct"].min()), (
            f"{row['model_id']}/{row['compound']}: a well falls below the axis")
        assert high >= float(points["viability_pct"].max()), (
            f"{row['model_id']}/{row['compound']}: a well sits above the axis "
            f"and would be invisible")


def test_the_axis_stretches_rather_than_cropping_a_200_percent_well():
    low, high = charts.y_range([5.0, 98.0, 200.0])
    assert high >= 200.0
    assert low <= 5.0


def test_an_excluded_well_is_still_present_in_what_the_app_reads():
    """Excluded wells must reach the figure so they can be drawn."""
    if not db.exists():
        pytest.skip("pipeline has not been run in this container")
    wells = db.wells(0, "MC384-10234")
    assert bool(wells["is_excluded"].any()), (
        "MC384-10234 has an excluded row; the app must still receive it")


# --------------------------------------------------------------------------
# nothing is misread
# --------------------------------------------------------------------------

def test_a_censored_ic50_can_never_be_read_as_a_measurement():
    results = _results()
    censored = results[results["ic50_qualifier"].isin([">", "<"])]
    assert not censored.empty, "expected censored curves; test would be vacuous"
    for row in censored.to_dict("records"):
        rendered = present.ic50(row)
        assert rendered[0] in "><", (
            f"{rendered!r} loses the qualifier and reads as a measurement")
        # and the caveat says so in words, not in a code
        assert "not reached" in present.caveats(row)


def test_flag_codes_are_translated_and_unknown_codes_still_appear():
    assert present.flag_language("contamination_unresolved") != \
        "contamination_unresolved"
    assert "contamination" in present.flag_language("contamination_unresolved")
    # An untranslated code must show as itself, never vanish.
    assert present.flag_language("a_code_nobody_translated") == \
        "a_code_nobody_translated"


def test_caveats_contain_no_raw_flag_codes():
    """A scientist should not need a glossary to read the results table."""
    for row in _results().to_dict("records"):
        text = present.caveats(row)
        assert "contamination_unresolved" not in text
        assert "uneven_reagent_dispense" not in text


def test_the_export_carries_both_the_readable_and_the_raw_values():
    results = _results()
    export = present.export_frame(results)
    assert "IC50 (µM)" in export.columns, "the readable value must be exported"
    assert "raw_ic50_um" in export.columns, "the numeric value must be exported"
    assert "raw_ic50_qualifier" in export.columns, (
        "a raw IC50 without its qualifier is the error D15 describes")
    assert "Manually edited" in export.columns, (
        "provenance that does not survive export is not provenance")


def test_an_edited_curve_is_labelled_in_the_table_and_the_export():
    row = {"model_id": "ORG-LU-014", "compound": "Trametinib"}
    edits = {("ORG-LU-014", "Trametinib"):
             {"n_wells": 1, "actors": "RK", "includes_control": True}}
    note = present.edited_note(row, edits)
    assert note.startswith(present.EDITED)
    assert "control" in note, (
        "a control-well exclusion moves the whole plate's anchor and the "
        "note should say so")
    assert present.edited_note(row, {}) == ""
