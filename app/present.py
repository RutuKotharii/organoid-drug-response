"""Turning stored values into text that cannot be misread.

The failure this exists to prevent: a censored IC50 displayed as `30.0`, or a
failed plate's NULL read as "no effect" rather than "not tested". Either one
sends a scientist after the wrong compound, and neither is recoverable later,
because by then the number has been copied into a slide.

So the qualifier is rendered INTO the value: `>30`, not `30.0` in one column
with `>` in another. A string carries its caveat through sorting, filtering,
copying a single cell and pasting into a spreadsheet. Two columns do not --
that separation is exactly how D15's error happened in the first place.

The CSV export carries both: these rendered strings AND the raw numeric
columns, so the file is honest when read by a person and still usable by
someone computing on it.
"""

from __future__ import annotations

import math

import pandas as pd

from pipeline import config

NOT_TESTED = "not tested — plate failed QC"
NO_FIT = "no fit"
EDITED = "EDITED"


def flag_language(code: str) -> str:
    """A flag code as a sentence.

    A code is for a machine. A scientist deciding whether to trust a number
    needs words. An unknown code falls back to itself rather than being
    dropped: a flag nobody has translated yet must still be visible.
    """
    words = config.load().get("app", {}).get("flag_language", {})
    return str(words.get(code, code)).strip()


def _missing(value) -> bool:
    if value is None:
        return True
    try:
        return bool(math.isnan(float(value)))
    except (TypeError, ValueError):
        return False


def ic50(row) -> str:
    """The reported IC50, with its qualifier inseparable from the number."""
    if row.get("fit_status") == "excluded_plate_failed":
        return NOT_TESTED
    value, qualifier = row.get("ic50_um"), row.get("ic50_qualifier")
    if _missing(value):
        return NO_FIT
    number = f"{float(value):.4g}"
    if qualifier == "=":
        return number
    if qualifier in (">", "<"):
        # Not a measurement: the curve never crossed 50% inside the tested
        # range, so this is the edge of what was tested, not an estimate.
        return f"{qualifier}{number}"
    return f"{number} (undetermined)"


def emax(row) -> str:
    """Observed viability at the top dose, flagged when the fit extrapolated."""
    if row.get("fit_status") == "excluded_plate_failed":
        return NOT_TESTED
    value = row.get("emax_viability_pct")
    if _missing(value):
        return NO_FIT
    return f"{float(value):.1f}%"


def auc(row) -> str:
    if row.get("fit_status") == "excluded_plate_failed":
        return NOT_TESTED
    value = row.get("auc")
    return NO_FIT if _missing(value) else f"{float(value):.3f}"


def plateau_note(row) -> str:
    """Whether the wells ever reached the plateau the fit reports."""
    if row.get("fit_status") == "excluded_plate_failed":
        return "—"
    observed = row.get("plateau_observed")
    if observed is None:
        return "—"
    return "observed" if bool(observed) else "EXTRAPOLATED"


def edited_note(row, edits: dict | None) -> str:
    """Whether a manual edit is behind this number.

    A curve fitted after someone hand-excluded a well is NOT the same object
    as one straight from the instrument, and a reader must be able to tell
    them apart without opening the audit trail. Carried into the CSV too: a
    provenance marker that does not survive export is not a provenance
    marker.
    """
    if not edits:
        return ""
    record = edits.get((row.get("model_id"), row.get("compound")))
    if not record:
        return ""
    n = record.get("n_wells", 0)
    who = record.get("actors", "")
    note = f"{EDITED}: {n} well(s) excluded by hand" + (f" ({who})" if who else "")
    if record.get("includes_control"):
        note += " — includes a control well, which moves this plate's anchor"
    return note


def results_for_display(results: pd.DataFrame,
                        edits: dict | None = None) -> pd.DataFrame:
    """The results table as a bench scientist should read it."""
    if results.empty:
        return results
    rows = results.to_dict("records")
    frame = pd.DataFrame({
        "Model": [r["model_id"] for r in rows],
        "Compound": [r["compound"] for r in rows],
        "IC50 (µM)": [ic50(r) for r in rows],
        "Emax (viability at top dose)": [emax(r) for r in rows],
        "AUC": [auc(r) for r in rows],
        "Lower plateau": [plateau_note(r) for r in rows],
        "Status": [r.get("fit_status", "") for r in rows],
        "Plate QC": [r.get("qc_status", "") for r in rows],
        "Manually edited": [edited_note(r, edits) or "—" for r in rows],
        "Caveats": [_caveats(r) for r in rows],
    })
    return frame


def caveats(row) -> str:
    """Every reason to doubt this number, in plain words."""
    return _caveats(row)


def _caveats(row) -> str:
    """Every reason to doubt this number, in plain words."""
    notes = []
    flags = row.get("flags")
    codes: list[str] = []
    if isinstance(flags, str) and flags.strip():
        codes = [c.strip() for c in flags.split(",") if c.strip()]
    elif flags is not None and not isinstance(flags, str):
        try:
            codes = [str(f).strip() for f in flags if str(f).strip()]
        except TypeError:
            codes = []
    notes.extend(flag_language(code) for code in codes)

    if row.get("ic50_qualifier") in (">", "<"):
        notes.append("IC50 not reached inside the tested range, so the value "
                     "shown is the edge of what was tested")
    if row.get("plateau_observed") is False and \
            row.get("fit_status") != "excluded_plate_failed":
        notes.append("the lower plateau was never reached by the wells, so "
                     "the fitted plateau is an extrapolation")

    # A parameter that rested on its bound means the curve's shape was not
    # pinned down by the data. Reported here, not only on the detail view.
    note = str(row.get("fit_note") or "")
    if "rested on the optimiser" in note or "pinned" in note.lower():
        notes.append("a fitted parameter rested on its limit, so the curve "
                     "shape is not fully determined by the data")

    outliers = row.get("outlier_wells")
    try:
        n = len(outliers) if outliers is not None else 0
    except TypeError:
        n = 0
    if n:
        notes.append(f"{n} replicate well(s) sit far from their dose group; "
                     f"flagged and kept in the fit, never removed")
    return "; ".join(notes)


def export_frame(results: pd.DataFrame, edits: dict | None = None) -> pd.DataFrame:
    """CSV export: rendered values first, raw numeric columns alongside.

    Both, deliberately. The rendered column is what stops `>30` being read as
    `30`; the raw columns are what let somebody compute. Dropping either one
    makes the file worse for one of its two readers.
    """
    if results.empty:
        return results
    display = results_for_display(results, edits)
    raw = results[[
        "ic50_um", "ic50_qualifier", "ic50_relative_um", "emax_viability_pct",
        "auc", "hill_slope", "fit_top_pct", "fit_bottom_pct",
        "plateau_observed", "n_points", "n_wells", "min_conc_um",
        "max_conc_um", "ic50_stability_ratio", "plate_barcodes",
    ]].reset_index(drop=True)
    raw.columns = [f"raw_{c}" for c in raw.columns]
    return pd.concat([display.reset_index(drop=True), raw], axis=1)


def qc_for_display(qc: pd.DataFrame) -> pd.DataFrame:
    if qc.empty:
        return qc
    rows = qc.to_dict("records")
    return pd.DataFrame({
        "Plate": [r["plate_barcode"] for r in rows],
        "Model": [r.get("model_id") or "—" for r in rows],
        "Read at": [str(r.get("read_time") or "—") for r in rows],
        "Verdict": [r.get("qc_status", "") for r in rows],
        "Z′": [_num(r.get("z_prime"), 3) for r in rows],
        "Vehicle CV": [_pct(r.get("vehicle_cv_pct")) for r in rows],
        "Signal window": [_num(r.get("signal_window"), 1) for r in rows],
        "Controls (veh/kill)": [f"{r.get('n_vehicle', 0)}/{r.get('n_kill', 0)}"
                                for r in rows],
        "Wells excluded": [int(r.get("n_excluded_wells") or 0) for r in rows],
        "Why it failed": [r.get("qc_reasons") or "" for r in rows],
        "Rules": [r.get("rule_version", "") for r in rows],
    })


def _num(value, places: int) -> str:
    return "—" if _missing(value) else f"{float(value):.{places}f}"


def _pct(value) -> str:
    return "—" if _missing(value) else f"{float(value):.1f}%"
