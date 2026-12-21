"""App input validation: the rules that stop bad data entering by hand.

Challenge 1 requires automated tests for app validation rules, and says bad
input must be "rejected or corrected with a clear message, never stored
silently". Both halves are tested here: that bad input is refused, and that
corrected input is reported as a change rather than quietly applied.

Every rule under test corresponds to a defect that actually reached the
database through the hand-filled run sheet, so these are regression tests for
real failures, not invented ones:

    D3  ORG-OV-091 does not exist          -> unknown model is refused
    D4  11/2/2026 vs 02/11/2026            -> ambiguous dates are refused
    D5  'mc384 10234', 'org_lu_22'         -> canonicalized, and SHOWN
"""

from __future__ import annotations

import datetime as dt

from pipeline import validation as v

MODELS = ["ORG-LU-014", "ORG-LU-022", "ORG-CR-013", "ORG-CR-031",
          "ORG-PA-007", "ORG-PA-028", "ORG-BR-045", "ORG-OV-019"]
LAYOUTS = ["LAYOUT-A", "LAYOUT-B"]
TODAY = dt.date(2026, 11, 20)


def _registration(**overrides):
    """A valid registration, with fields overridden per test."""
    payload = dict(
        plate_barcode="MC384-10240", model_id="ORG-CR-013",
        layout_id="LAYOUT-A", seeded_on=dt.date(2026, 11, 2),
        treated_on=dt.date(2026, 11, 3), read_on=dt.date(2026, 11, 6),
        initials="RK", full_name="", notes="",
        known_models=MODELS, known_layouts=LAYOUTS,
        existing_barcodes=["MC384-10233"], today=TODAY,
    )
    payload.update(overrides)
    return v.validate_registration(**payload)


# --------------------------------------------------------------------------
# identifiers: corrected, and never corrected silently
# --------------------------------------------------------------------------

def test_a_valid_registration_passes_with_nothing_to_confirm():
    result = _registration()
    assert result.ok, result.messages()
    assert not result.changes
    assert result.value["plate_barcode"] == "MC384-10240"


def test_messy_identifiers_are_canonicalized_the_same_way_the_pipeline_does():
    """The app and the pipeline must not disagree about what an ID means."""
    result = _registration(plate_barcode="mc384 10240", model_id="org_cr_13",
                           layout_id="layout a")
    assert result.ok, result.messages()
    assert result.value["plate_barcode"] == "MC384-10240"
    assert result.value["model_id"] == "ORG-CR-013"
    assert result.value["layout_id"] == "LAYOUT-A"


def test_a_canonicalization_is_reported_as_a_change_not_applied_silently():
    """'never stored silently' is the requirement; this is what enforces it."""
    result = _registration(plate_barcode="mc384 10240")
    assert result.ok
    assert result.needs_confirmation, (
        "the app must show the correction and have a human accept it")
    changed = {c.field: c for c in result.changes}
    assert changed["plate_barcode"].raw == "mc384 10240"
    assert changed["plate_barcode"].canonical == "MC384-10240"
    assert "MC384-10240" in changed["plate_barcode"].message


def test_an_unparseable_barcode_is_refused_with_a_readable_message():
    result = _registration(plate_barcode="plate one")
    assert not result.ok
    assert any(p.field == "plate_barcode" for p in result.problems)


# --------------------------------------------------------------------------
# D3: a model that does not exist
# --------------------------------------------------------------------------

def test_a_model_absent_from_the_registry_is_refused():
    """The exact defect from D3, caught at the keyboard this time."""
    result = _registration(model_id="ORG-OV-091")
    assert not result.ok
    problem = next(p for p in result.problems if p.field == "model_id")
    assert "registry" in problem.message.lower()


def test_the_refusal_offers_the_model_that_was_probably_meant():
    result = _registration(model_id="ORG-OV-091")
    problem = next(p for p in result.problems if p.field == "model_id")
    assert "ORG-OV-019" in problem.suggestions, (
        "ORG-OV-091 -> ORG-OV-019 is a digit transposition; the one real "
        "ovary model in the registry should be offered")


def test_an_unknown_tissue_code_is_refused_rather_than_invented():
    result = _registration(model_id="ORG-ZZ-001")
    assert not result.ok
    assert any(p.field == "model_id" for p in result.problems)


def test_suggestions_are_empty_rather_than_wrong_when_nothing_is_close():
    assert v.suggest_models("", MODELS) == []
    assert v.suggest_models("ORG-LU-014", []) == []


# --------------------------------------------------------------------------
# D4: dates that mean two different days
# --------------------------------------------------------------------------

def test_an_ambiguous_slashed_date_is_refused():
    """D4: 11/2/2026 and 02/11/2026 both appear in one run sheet file."""
    result = _registration(seeded_on="11/2/2026")
    assert not result.ok
    problem = next(p for p in result.problems if p.field == "seeded_on")
    assert "YYYY-MM-DD" in problem.message


def test_an_iso_date_typed_as_text_is_accepted():
    result = _registration(seeded_on="2026-11-02")
    assert result.ok, result.messages()
    assert result.value["seeded_on"] == "2026-11-02"


def test_a_future_date_is_refused():
    result = _registration(read_on=dt.date(2027, 1, 1))
    assert not result.ok
    assert any(p.field == "read_on" for p in result.problems)


def test_treatment_before_seeding_is_refused():
    result = _registration(seeded_on=dt.date(2026, 11, 3),
                           treated_on=dt.date(2026, 11, 2))
    assert not result.ok
    assert any(p.field == "treated_on" for p in result.problems)


def test_read_before_treatment_is_refused():
    result = _registration(treated_on=dt.date(2026, 11, 6),
                           read_on=dt.date(2026, 11, 3))
    assert not result.ok
    assert any(p.field == "read_on" for p in result.problems)


def test_a_run_with_no_treatment_or_read_date_yet_is_allowed():
    """A plate is registered when it is seeded, before it is ever read."""
    result = _registration(treated_on=None, read_on=None)
    assert result.ok, result.messages()
    assert result.value["treated_on"] is None


def test_seeding_date_is_required():
    result = _registration(seeded_on=None)
    assert not result.ok
    assert any(p.field == "seeded_on" for p in result.problems)


# --------------------------------------------------------------------------
# duplicates and layouts
# --------------------------------------------------------------------------

def test_a_duplicate_barcode_is_refused():
    result = _registration(plate_barcode="MC384-10233")
    assert not result.ok
    assert any(p.field == "plate_barcode" for p in result.problems)


def test_the_duplicate_check_runs_on_the_canonical_form():
    """'mc384 10233' is the same physical plate as 'MC384-10233'."""
    result = _registration(plate_barcode="mc384 10233")
    assert not result.ok, "a duplicate must not slip through by being messy"


def test_an_unknown_layout_is_refused_and_the_known_ones_offered():
    result = _registration(layout_id="LAYOUT-Z")
    assert not result.ok
    problem = next(p for p in result.problems if p.field == "layout_id")
    assert "LAYOUT-A" in problem.suggestions


# --------------------------------------------------------------------------
# attribution: no initials, no write
# --------------------------------------------------------------------------

def test_a_registration_without_initials_is_refused():
    result = _registration(initials="")
    assert not result.ok
    assert any(p.field == "initials" for p in result.problems)


def test_initials_must_look_like_initials():
    assert not v.validate_operator("Rutuj Kothari").ok
    assert not v.validate_operator("R").ok
    assert v.validate_operator("RK").ok
    assert v.validate_operator("rk").value["operator"] == "RK"


def test_a_full_name_is_optional_and_carried_through():
    result = v.validate_operator("RK", "Rutuj Kothari")
    assert result.ok
    assert result.value["operator_name"] == "Rutuj Kothari"


# --------------------------------------------------------------------------
# well exclusion
# --------------------------------------------------------------------------

def _exclusion(**overrides):
    payload = dict(
        plate_barcode="MC384-10233", well="F17",
        reason="bubble visible in the well", initials="RK", full_name="",
        known_plates=["MC384-10233", "MC384-10234"],
        wells_on_plate=["F17", "F18", "A1"], already_excluded=["F18"],
    )
    payload.update(overrides)
    return v.validate_exclusion(**payload)


def test_a_valid_exclusion_passes_and_records_who_and_why():
    result = _exclusion()
    assert result.ok, result.messages()
    assert result.value["well"] == "F17"
    assert result.value["operator"] == "RK"
    assert result.value["reason"] == "bubble visible in the well"


def test_an_exclusion_without_a_reason_is_refused():
    """The reason is the whole point of the audit trail."""
    result = _exclusion(reason="")
    assert not result.ok
    assert any(p.field == "reason" for p in result.problems)


def test_a_token_reason_is_refused_as_too_short_to_be_useful():
    result = _exclusion(reason="x")
    assert not result.ok
    assert any(p.field == "reason" for p in result.problems)


def test_excluding_an_already_excluded_well_is_refused():
    result = _exclusion(well="F18")
    assert not result.ok
    problem = next(p for p in result.problems if p.field == "well")
    assert "already excluded" in problem.message


def test_a_well_outside_the_384_grid_is_refused():
    for bad in ("Q5", "A25", "A0", "", "17F"):
        assert not _exclusion(well=bad).ok, f"{bad!r} should be refused"


def test_well_addresses_are_parsed_tolerantly_but_exactly():
    assert v.parse_well(" p13 ") == ("P", 13)
    assert v.parse_well("A1") == ("A", 1)
    assert v.parse_well("P24") == ("P", 24)
    assert v.parse_well("P25") is None
    assert v.parse_well("Q1") is None


def test_a_well_not_on_that_plate_is_refused():
    result = _exclusion(well="B2")
    assert not result.ok


def test_an_exclusion_on_a_plate_with_no_reader_data_is_refused():
    result = _exclusion(plate_barcode="MC384-10239")
    assert not result.ok
    assert any(p.field == "plate_barcode" for p in result.problems)


def test_an_exclusion_without_initials_is_refused():
    """No initials, no write: every edit is attributable."""
    result = _exclusion(initials="")
    assert not result.ok
    assert any(p.field == "initials" for p in result.problems)


# --------------------------------------------------------------------------
# reversibility
# --------------------------------------------------------------------------

def _unexclusion(**overrides):
    payload = dict(
        plate_barcode="MC384-10233", well="F18",
        reason="re-checked the plate, the well is clean",
        initials="RK", full_name="",
        known_plates=["MC384-10233"], currently_excluded=["F18"],
    )
    payload.update(overrides)
    return v.validate_unexclusion(**payload)


def test_an_excluded_well_can_be_restored():
    result = _unexclusion()
    assert result.ok, result.messages()
    assert result.value["event"] == "unexclude_well"


def test_restoring_a_well_that_is_not_excluded_is_refused():
    result = _unexclusion(well="A1", currently_excluded=["F18"])
    assert not result.ok
    problem = next(p for p in result.problems if p.field == "well")
    assert "not currently excluded" in problem.message


def test_restoring_also_requires_a_reason_and_initials():
    assert not _unexclusion(reason="").ok
    assert not _unexclusion(initials="").ok
