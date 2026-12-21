"""Validation for manually entered data: run registrations and well edits.

WHY THIS LIVES IN pipeline/ AND NOT app/
----------------------------------------
Both sides import it. The app validates at the point of entry so a technician
gets a readable message while the value is still on screen. The pipeline
re-validates every record it replays out of the ledger, so a hand-edited or
corrupted ledger cannot inject a record that bypassed the rules. D5's stance --
refuse what will not resolve -- has to apply to app-entered data too, or the
guarantee only holds for the packet's own files.

These are pure functions. No Streamlit import, no database access, no I/O:
every rule is testable by calling it.

THE GOVERNING RULE: NOTHING IS STORED SILENTLY
----------------------------------------------
Two distinct outcomes, and they are not the same thing:

  * a PROBLEM blocks the write. The value is wrong and the app says why.
  * a CHANGE does not block, but must be shown and confirmed before the write.
    'mc384 10240' becomes 'MC384-10240'; that is a correction, and a human
    approves it rather than discovering it later in a corrections table.

A validator that silently fixed its input would satisfy the schema and defeat
the point.
"""

from __future__ import annotations

import datetime as _dt
import difflib
import re
from dataclasses import dataclass, field

from pipeline.config import (UnmappedValueError, canonical_layout,
                             canonical_model, canonical_plate)
from pipeline.config import load as config_load

_WELL_RE = re.compile(r"^\s*([A-Za-z])\s*(\d{1,2})\s*$")


def well_grid() -> tuple[list[str], int, int]:
    """Plate dimensions, from config rather than hard-coded.

    `reader.grid_rows` / `grid_cols` already drive the parsers. Repeating
    "A-P, 1-24" here would mean a lab moving to a 96- or 1536-well plate
    changes the config, sees the pipeline follow, and finds the app silently
    rejecting valid wells.
    """
    reader = config_load()["reader"]
    n_rows, n_cols = int(reader["grid_rows"]), int(reader["grid_cols"])
    rows = [chr(ord("A") + i) for i in range(n_rows)]
    return rows, 1, n_cols

# Initials as the lab already writes them on the run sheet: JK, EH, RS.
_INITIALS_RE = re.compile(r"^[A-Za-z]{2,3}$")

# A reason has to carry information. Two characters is someone pressing keys
# to get past the form, which is the failure mode a required field invites.
MIN_REASON_CHARS = 6


@dataclass(frozen=True)
class Problem:
    """A reason the write is refused. Blocking."""
    field: str
    message: str
    suggestions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Change:
    """A canonicalization the user must see and confirm. Not blocking."""
    field: str
    raw: str
    canonical: str

    @property
    def message(self) -> str:
        return f"{self.field}: read {self.raw!r} as {self.canonical!r}"


@dataclass
class Result:
    """Outcome of validating one submission.

    `ok` means it may be written. `changes` may be non-empty on a valid
    submission: that is the confirm-before-write case, not an error.
    """
    problems: list[Problem] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    value: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def needs_confirmation(self) -> bool:
        return self.ok and bool(self.changes)

    def problem(self, field_name: str, message: str,
                suggestions: tuple[str, ...] = ()) -> None:
        self.problems.append(Problem(field_name, message, suggestions))

    def messages(self) -> list[str]:
        return [p.message for p in self.problems]


# --------------------------------------------------------------------------
# identifiers
# --------------------------------------------------------------------------

def _canonicalize(result: Result, field_name: str, raw: object,
                  fn, label: str) -> str | None:
    """Canonicalize one identifier, recording either a Change or a Problem.

    The canonicalizers raise UnmappedValueError with an explanation aimed at a
    developer reading a log. Here the same failure has to be readable by a
    technician looking at a form, so the message is rewritten.
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        result.problem(field_name, f"{label} is required.")
        return None
    try:
        canonical = fn(text)
    except UnmappedValueError as exc:
        result.problem(field_name, f"{text!r} is not a valid {label}. {exc}")
        return None
    if canonical != text:
        result.changes.append(Change(field_name, text, canonical))
    return canonical


def suggest_models(raw: object, known: list[str], limit: int = 3) -> list[str]:
    """Registry entries a mistyped model id most plausibly meant.

    Tried first within the same tissue code, because that is where a
    transposition lands: ORG-OV-091 and ORG-OV-019 differ by two digits and
    share a tissue, which is exactly how D3 happened on the run sheet. Falling
    back to a plain similarity search keeps it useful when the tissue code
    itself was mistyped.
    """
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    if not text or not known:
        return []

    tissue = match.group(1) if (match := re.match(r"ORG([A-Z]{2})", text)) else None
    same_tissue = [m for m in known
                   if tissue and m.replace("-", "").startswith(f"ORG{tissue}")]

    pool = same_tissue or known
    hits = difflib.get_close_matches(text, [m.replace("-", "") for m in pool],
                                     n=limit, cutoff=0.5)
    squashed = {m.replace("-", ""): m for m in pool}
    found = [squashed[h] for h in hits if h in squashed]
    # A single same-tissue candidate is worth offering even when the string
    # similarity is poor, because the tissue code is the stronger signal.
    if not found and len(same_tissue) == 1:
        return same_tissue
    return found


# --------------------------------------------------------------------------
# people
# --------------------------------------------------------------------------

def validate_operator(initials: object, full_name: object = "") -> Result:
    """Who is making the change.

    Self-attested, not authenticated: there is no login in this app, and
    pretending otherwise in an audit trail would be worse than stating it.
    The README records that limitation. Initials match how the lab already
    signs the run sheet and the bench notes (JK, EH, RS).
    """
    result = Result()
    text = "" if initials is None else str(initials).strip()
    if not text:
        result.problem("initials",
                       "Enter your initials in the sidebar before making "
                       "changes. Every edit is recorded against a person.")
    elif not _INITIALS_RE.fullmatch(text):
        result.problem("initials",
                       f"{text!r} does not look like initials. Use 2-3 "
                       f"letters, as on the run sheet (for example JK).")
    name = "" if full_name is None else str(full_name).strip()
    if result.ok:
        result.value = {"operator": text.upper(), "operator_name": name}
    return result


def _validate_reason(result: Result, reason: object, *, action: str) -> str:
    text = "" if reason is None else str(reason).strip()
    if not text:
        result.problem("reason", f"A reason is required to {action} a well. "
                                 f"It is kept in the audit trail.")
    elif len(text) < MIN_REASON_CHARS:
        result.problem("reason",
                       f"The reason is too short to be useful to someone "
                       f"reading it later (needs {MIN_REASON_CHARS}+ "
                       f"characters). Say what you observed.")
    return text


# --------------------------------------------------------------------------
# wells
# --------------------------------------------------------------------------

def parse_well(raw: object) -> tuple[str, int] | None:
    """'p13', ' P13 ' -> ('P', 13). None when it is not a well on this plate."""
    match = _WELL_RE.match("" if raw is None else str(raw))
    if not match:
        return None
    row = match.group(1).upper()
    col = int(match.group(2))
    rows, min_col, max_col = well_grid()
    if row not in rows or not min_col <= col <= max_col:
        return None
    return row, col


def validate_exclusion(*, plate_barcode: object, well: object, reason: object,
                       initials: object, full_name: object = "",
                       known_plates: list[str], wells_on_plate: list[str],
                       already_excluded: list[str]) -> Result:
    """Exclude one well from a plate that exists, with a reason, by a person.

    This is the light gate: it checks that the subject of the edit is real and
    that the edit is attributable, and it stops there. It does NOT ask whether
    the data agrees that the well looks bad. A technician saw a bubble, a
    meniscus or a scratch, and none of that is in the RLU value. D12 gates a
    claim about something that already happened; this is a person reporting
    what is in front of them, and software that overruled them would be wrong.
    """
    result = Result()

    operator = validate_operator(initials, full_name)
    result.problems.extend(operator.problems)

    barcode = _canonicalize(result, "plate_barcode", plate_barcode,
                            canonical_plate, "plate barcode")
    if barcode and known_plates and barcode not in known_plates:
        result.problem("plate_barcode",
                       f"{barcode} has no reader data in the database. Only "
                       f"wells on a plate that was actually read can be "
                       f"excluded.",
                       tuple(sorted(known_plates)[:5]))

    parsed = parse_well(well)
    if parsed is None:
        result.problem("well",
                       f"{str(well).strip()!r} is not a well on a 384-well "
                       f"plate. Expected a row A-P and a column 1-24, "
                       f"for example P13.")
        well_id = None
    else:
        well_id = f"{parsed[0]}{parsed[1]}"
        if wells_on_plate and well_id not in wells_on_plate:
            result.problem("well",
                           f"{well_id} is not a well on {barcode}.")
        elif well_id in already_excluded:
            result.problem("well",
                           f"{well_id} on {barcode} is already excluded. "
                           f"Un-exclude it first if you want to change the "
                           f"recorded reason.")

    reason_text = _validate_reason(result, reason, action="exclude")

    if result.ok:
        result.value = {
            "event": "exclude_well", "plate_barcode": barcode,
            "well": well_id, "reason": reason_text, **operator.value,
        }
    return result


def validate_unexclusion(*, plate_barcode: object, well: object,
                         reason: object, initials: object,
                         full_name: object = "", known_plates: list[str],
                         currently_excluded: list[str]) -> Result:
    """Put a well back into the analysis.

    Reversibility is a requirement, not a convenience: an exclusion that
    cannot be undone is a one-way edit to reported results. The ledger is
    append-only, so this does not erase the original exclusion -- it records a
    later event that supersedes it, and both stay visible in the audit trail.
    """
    result = Result()

    operator = validate_operator(initials, full_name)
    result.problems.extend(operator.problems)

    barcode = _canonicalize(result, "plate_barcode", plate_barcode,
                            canonical_plate, "plate barcode")
    if barcode and known_plates and barcode not in known_plates:
        result.problem("plate_barcode",
                       f"{barcode} has no reader data in the database.")

    parsed = parse_well(well)
    if parsed is None:
        result.problem("well", f"{str(well).strip()!r} is not a valid well.")
        well_id = None
    else:
        well_id = f"{parsed[0]}{parsed[1]}"
        if well_id not in currently_excluded:
            result.problem("well",
                           f"{well_id} on {barcode} is not currently "
                           f"excluded, so there is nothing to restore. "
                           f"Wells excluded by the pipeline itself (a dried "
                           f"row, an unreadable token) are shown separately.")

    reason_text = _validate_reason(result, reason, action="restore")

    if result.ok:
        result.value = {
            "event": "unexclude_well", "plate_barcode": barcode,
            "well": well_id, "reason": reason_text, **operator.value,
        }
    return result


# --------------------------------------------------------------------------
# run registration
# --------------------------------------------------------------------------

def _as_date(result: Result, field_name: str, raw: object, label: str,
             *, required: bool, today: _dt.date) -> _dt.date | None:
    if raw in (None, ""):
        if required:
            result.problem(field_name, f"{label} is required.")
        return None
    if isinstance(raw, _dt.datetime):
        value = raw.date()
    elif isinstance(raw, _dt.date):
        value = raw
    else:
        # Typed dates are accepted ONLY as ISO. D4 cost three mis-dated runs
        # because 11/2/2026 and 02/11/2026 are both valid under two
        # conventions and the run sheet mixed them inside one file. The app
        # refuses to re-enter that ambiguity: the form uses date pickers, and
        # anything typed must be unambiguous.
        try:
            value = _dt.date.fromisoformat(str(raw).strip())
        except ValueError:
            result.problem(field_name,
                           f"{label} must be a date in YYYY-MM-DD form. "
                           f"{str(raw).strip()!r} is ambiguous: 11/02/2026 "
                           f"reads as two different days depending on who "
                           f"wrote it.")
            return None
    if value > today:
        result.problem(field_name,
                       f"{label} is in the future ({value.isoformat()}).")
        return None
    return value


def validate_registration(*, plate_barcode: object, model_id: object,
                          layout_id: object, seeded_on: object,
                          treated_on: object, read_on: object,
                          initials: object, full_name: object = "",
                          notes: object = "", known_models: list[str],
                          known_layouts: list[str],
                          existing_barcodes: list[str],
                          today: _dt.date | None = None) -> Result:
    """Register a plate run entered by hand at the bench.

    Every rule here corresponds to a defect that reached the database through
    the hand-filled run sheet: D5 (identifier formats), D3 (a model id that
    does not exist), D4 (ambiguous dates). The pipeline catches them after the
    fact and records a correction. Catching them at the keyboard is better,
    because the person who typed the value is still there to say what they
    meant.
    """
    result = Result()
    today = today or _dt.date.today()

    operator = validate_operator(initials, full_name)
    result.problems.extend(operator.problems)

    barcode = _canonicalize(result, "plate_barcode", plate_barcode,
                            canonical_plate, "plate barcode")
    if barcode and barcode in existing_barcodes:
        result.problem("plate_barcode",
                       f"{barcode} is already registered. A barcode "
                       f"identifies one physical plate, so it cannot be "
                       f"registered twice. (A plate READ twice is a "
                       f"different thing and the pipeline handles it.)")

    model = _canonicalize(result, "model_id", model_id,
                          canonical_model, "model id")
    if model and known_models and model not in known_models:
        # D3: ORG-OV-091 was on the run sheet and does not exist. The registry
        # is the authority, so this blocks -- but it offers what the person
        # most likely meant rather than just refusing.
        result.problem("model_id",
                       f"{model} is not in the model registry. Check the ID, "
                       f"or have the model added to the registry first.",
                       tuple(suggest_models(model, known_models)))

    layout = _canonicalize(result, "layout_id", layout_id,
                           canonical_layout, "layout id")
    if layout and known_layouts and layout not in known_layouts:
        result.problem("layout_id",
                       f"{layout} is not a known layout.",
                       tuple(sorted(known_layouts)))

    seeded = _as_date(result, "seeded_on", seeded_on, "Seeding date",
                      required=True, today=today)
    treated = _as_date(result, "treated_on", treated_on, "Treatment date",
                       required=False, today=today)
    read = _as_date(result, "read_on", read_on, "Read date",
                    required=False, today=today)

    # A plate is seeded, then treated, then read. Any other order is a typo,
    # and stored unchallenged it would silently corrupt the layout-revision
    # check in D13, which decides which version of a layout may be applied.
    if seeded and treated and treated < seeded:
        result.problem("treated_on",
                       f"Treatment ({treated.isoformat()}) is before seeding "
                       f"({seeded.isoformat()}).")
    if treated and read and read < treated:
        result.problem("read_on",
                       f"Read ({read.isoformat()}) is before treatment "
                       f"({treated.isoformat()}).")
    if seeded and read and read < seeded:
        result.problem("read_on",
                       f"Read ({read.isoformat()}) is before seeding "
                       f"({seeded.isoformat()}).")

    if result.ok:
        result.value = {
            "event": "register_run",
            "plate_barcode": barcode, "model_id": model, "layout_id": layout,
            "seeded_on": seeded.isoformat() if seeded else None,
            "treated_on": treated.isoformat() if treated else None,
            "read_on": read.isoformat() if read else None,
            "notes": str(notes or "").strip(),
            **operator.value,
        }
    return result
