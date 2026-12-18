"""Loads config/mappings.yaml and turns it into canonicalizing helpers.

All lab-specific knowledge lives in the YAML. This module only knows HOW to
apply a mapping, never WHAT the mappings are, so a new typo is a one-line
edit to the YAML and no change here.
"""

from __future__ import annotations

import functools
import re

import yaml

from pipeline.paths import ROOT

CONFIG_FILE = ROOT / "config" / "mappings.yaml"


class UnmappedValueError(ValueError):
    """A value the configuration cannot interpret.

    Raised rather than guessed at, so a new typo surfaces immediately instead
    of quietly becoming a phantom compound or an orphaned plate.
    """


@functools.lru_cache(maxsize=1)
def load() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _key(value: object) -> str:
    """Lookup key: lower-cased, non-alphanumerics stripped.

    Collapses '5-FU', '5 FU', '5fu' and 'Gemcitabine ' (trailing space) onto
    one key, which is why the alias lists in the YAML need no punctuation
    variants.
    """
    return re.sub(r"[^a-z0-9]", "", str(value).strip().lower())


@functools.lru_cache(maxsize=1)
def _compound_lookup() -> dict[str, str]:
    """alias key -> canonical compound name, built once from the YAML."""
    table: dict[str, str] = {}
    for canonical, aliases in load()["compounds"].items():
        table[_key(canonical)] = canonical
        for alias in aliases:
            key = _key(alias)
            if key in table and table[key] != canonical:
                raise ValueError(
                    f"config/mappings.yaml: alias {alias!r} maps to both "
                    f"{table[key]!r} and {canonical!r}"
                )
            table[key] = canonical
    return table


@functools.lru_cache(maxsize=1)
def _well_type_lookup() -> dict[str, str]:
    table: dict[str, str] = {}
    for well_type, aliases in load()["well_types"].items():
        for alias in aliases:
            table[_key(alias)] = well_type
    return table


# --------------------------------------------------------------------------
# Compounds and well types
# --------------------------------------------------------------------------

def canonical_compound(raw: object) -> str:
    """'Trametinb', 'TRA', 'tra ' -> 'Trametinib'. Raises if unmapped."""
    try:
        return _compound_lookup()[_key(raw)]
    except KeyError:
        raise UnmappedValueError(
            f"unknown compound {raw!r}; add it to config/mappings.yaml "
            f"under 'compounds'"
        ) from None


def well_type(raw: object) -> str:
    """'DMSO' -> 'vehicle', 'STS' -> 'positive_control', 'media' -> 'media_only'.

    Returns 'treatment' for anything that is a known compound.
    """
    key = _key(raw)
    if key in _well_type_lookup():
        return _well_type_lookup()[key]
    if key in _compound_lookup():
        return "treatment"
    raise UnmappedValueError(
        f"unknown well content {raw!r}; add it to config/mappings.yaml under "
        f"'compounds' or 'well_types'"
    )


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------

def to_micromolar(value: float, unit: object) -> float:
    """Convert a concentration to micromolar.

    Collapses both Unicode 'micro' code points to ascii 'u' first, so 'µM'
    (U+00B5) and 'μM' (U+03BC) are treated identically. Without this the
    olaparib row of LAYOUT-A, which uses the Greek mu, would not match.
    """
    units = load()["units"]
    text = str(unit).strip().lower()
    for variant in units["micro_variants"]:
        text = text.replace(variant.lower(), "u")
    text = re.sub(r"[^a-z]", "", text)
    try:
        return float(value) * units["to_micromolar"][text]
    except KeyError:
        raise UnmappedValueError(
            f"unknown concentration unit {unit!r} (normalised to {text!r}); "
            f"add it to config/mappings.yaml under 'units.to_micromolar'"
        ) from None


# --------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------

def canonical_model(raw: object) -> str:
    """'org_lu_22', 'ORG-CR-31', 'ORGPA007' -> 'ORG-LU-022' etc."""
    spec = load()["identifiers"]["model"]
    squashed = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    match = re.fullmatch(r"ORG([A-Z]{2})(\d+)", squashed)
    if not match:
        raise UnmappedValueError(
            f"model id {raw!r} does not look like ORG-<tissue>-<digits>"
        )
    tissue, number = match.group(1), int(match.group(2))
    if tissue not in spec["tissue_codes"]:
        raise UnmappedValueError(
            f"model id {raw!r} has unknown tissue code {tissue!r}; known codes "
            f"are {sorted(spec['tissue_codes'])}"
        )
    canonical = f"ORG-{tissue}-{number:0{spec['digits']}d}"
    if not re.fullmatch(spec["canonical_pattern"], canonical):
        raise UnmappedValueError(f"model id {raw!r} -> {canonical!r} is not canonical")
    return canonical


def canonical_plate(raw: object) -> str:
    """'mc384-10234', 'MC384 10235', 'MC38410236', 'MC384-10237 ' -> 'MC384-10237'."""
    spec = load()["identifiers"]["plate"]
    squashed = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    match = re.fullmatch(rf"{spec['prefix']}(\d+)", squashed)
    if not match:
        raise UnmappedValueError(
            f"plate barcode {raw!r} does not look like {spec['prefix']}-<digits>"
        )
    canonical = f"{spec['prefix']}-{int(match.group(1)):0{spec['digits']}d}"
    if not re.fullmatch(spec["canonical_pattern"], canonical):
        raise UnmappedValueError(f"plate barcode {raw!r} -> {canonical!r} is not canonical")
    return canonical


def canonical_layout(raw: object) -> str:
    """'A', 'Layout A', 'layout b', 'LAYOUT-B' -> 'LAYOUT-A' / 'LAYOUT-B'."""
    spec = load()["identifiers"]["layout"]
    letters = re.sub(r"[^A-Za-z]", "", str(raw)).upper()
    letters = letters.replace(spec["prefix"], "")
    if len(letters) != 1:
        raise UnmappedValueError(
            f"layout id {raw!r} does not resolve to a single letter (got {letters!r})"
        )
    canonical = f"{spec['prefix']}-{letters}"
    if not re.fullmatch(spec["canonical_pattern"], canonical):
        raise UnmappedValueError(f"layout id {raw!r} -> {canonical!r} is not canonical")
    return canonical
