"""Identifiers and units: every spelling in the packet must resolve.

The run sheet, the layout workbook and the reader exports each spell the
same things differently. The rule is that a known variant resolves and an
unknown value RAISES -- the pipeline never guesses an identifier, because a
silently wrong model ID attaches real results to the wrong organoid line.
"""

from __future__ import annotations

import pytest

from pipeline import config
from pipeline.config import UnmappedValueError


# --- layouts: all six spellings that appear in run_sheet.csv -----------------

@pytest.mark.parametrize("raw,expected", [
    ("LAYOUT-A", "LAYOUT-A"), ("A", "LAYOUT-A"), ("Layout A", "LAYOUT-A"),
    ("B", "LAYOUT-B"), ("LAYOUT-B", "LAYOUT-B"), ("layout b", "LAYOUT-B"),
    ("  layout-a  ", "LAYOUT-A"), ("LaYoUt_B", "LAYOUT-B"),
])
def test_layout_spellings_resolve(raw, expected):
    assert config.canonical_layout(raw) == expected


def test_ambiguous_layout_is_refused_not_guessed():
    with pytest.raises(UnmappedValueError):
        config.canonical_layout("AB")


# --- units: both Unicode "micro" characters ---------------------------------

def test_both_micro_characters_are_the_same_unit():
    """The packet uses U+00B5 MICRO SIGN and U+03BC GREEK SMALL LETTER MU.

    They are different codepoints that look identical. Treating them as
    different units would silently split one dilution series into two.
    """
    micro_sign, greek_mu = "µM", "μM"
    assert micro_sign != greek_mu                      # genuinely different
    assert config.to_micromolar(5.0, micro_sign) == 5.0
    assert config.to_micromolar(5.0, greek_mu) == 5.0


@pytest.mark.parametrize("value,unit,expected", [
    (1.0, "uM", 1.0),
    (1000.0, "nM", 1.0),
    (1.0, "mM", 1000.0),
    (0.5, "M", 500000.0),
    (250.0, "nM", 0.25),
])
def test_unit_conversions(value, unit, expected):
    assert config.to_micromolar(value, unit) == pytest.approx(expected)


def test_unknown_unit_raises_rather_than_assuming_micromolar():
    """Assuming uM for an unrecognised unit could be wrong by 1000x."""
    with pytest.raises(UnmappedValueError):
        config.to_micromolar(1.0, "picomolar-ish")


# --- compounds: abbreviations are not prefixes ------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("PTX", "Paclitaxel"), ("Paclitaxel", "Paclitaxel"),
    ("5-FU", "5-Fluorouracil"), ("5FU", "5-Fluorouracil"),
    ("5 fu", "5-Fluorouracil"),
])
def test_compound_aliases_resolve(raw, expected):
    """'PTX' shares no prefix with 'Paclitaxel', so matching on the first
    letters would fail. An explicit alias table is the only correct way."""
    assert config.canonical_compound(raw) == expected


def test_unknown_compound_is_refused():
    with pytest.raises(UnmappedValueError):
        config.canonical_compound("Definitely-Not-A-Drug")


# --- well types -------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("DMSO", "vehicle"),
    ("STS", "positive_control"),
    ("staurosporine", "positive_control"),
    ("media only, no cells", "media_only"),
])
def test_well_types_resolve(raw, expected):
    assert config.well_type(raw) == expected


# --- models and plates ------------------------------------------------------

def test_model_and_plate_ids_are_normalised_for_case_and_whitespace():
    assert config.canonical_model("  org-lu-022 ") == "ORG-LU-022"
    assert config.canonical_plate(" mc384-10234 ") == "MC384-10234"


def test_unknown_model_shape_is_refused():
    with pytest.raises(UnmappedValueError):
        config.canonical_model("NOT-AN-ID")
