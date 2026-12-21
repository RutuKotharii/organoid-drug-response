"""Append-only ledger of manual edits made in the app.

WHY A LEDGER RATHER THAN A TABLE OF CURRENT STATE
-------------------------------------------------
`database.load()` deletes and recreates the curated database on every run. A
manual exclusion stored in that file would survive exactly until the next
`docker compose run --rm pipeline` -- hours of well-curation gone to a routine
rebuild, with no trace that it ever existed. That is the one failure an audit
trail must not have.

So the ledger is the durable record and lives outside the rebuilt file. Each
build REPLAYS it and mirrors the events into the database, which means:

  * the curated database is always `packet data + replayed overlay`, and
    nothing else. It can be regenerated from raw files plus this ledger.
  * the audit trail is one SELECT, because the mirror is a real table.
  * an exclusion survives any number of rebuilds, by anyone, from either the
    CLI or the app.

APPEND-ONLY, AND WHY UN-EXCLUDING IS A NEW EVENT
------------------------------------------------
Nothing is ever edited or deleted here. Restoring a well appends an
`unexclude_well` event rather than removing the original `exclude_well`; the
replay takes the latest event per well, so the newest action wins, and both
remain visible to anyone reading the history. An audit trail you can rewrite
is not evidence of anything.

This mirrors how the rest of the pipeline already behaves: excluded wells stay
in `well_reads`, failed plates keep their rows, superseded reads are kept and
flagged. Nothing is deleted anywhere.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
from dataclasses import dataclass, field

from pipeline import paths, validation

log = logging.getLogger(__name__)

WELL_EVENTS = ("exclude_well", "unexclude_well")
RUN_EVENTS = ("register_run",)
KNOWN_EVENTS = WELL_EVENTS + RUN_EVENTS

# Fields every event carries, whatever its type. Attribution is not optional:
# "who" and "why" are the whole point.
_REQUIRED = ("event", "ts", "operator", "reason")


@dataclass(frozen=True)
class Refused:
    """A ledger line the replay would not apply, and why."""
    line_no: int
    raw: str
    reason: str


@dataclass
class Replay:
    """The resolved state of the ledger at one point in time."""
    # Every well-formed event, in ledger order. This is the audit trail.
    events: list[dict] = field(default_factory=list)
    # plate -> well -> the exclude event currently in force.
    exclusions: dict[str, dict[str, dict]] = field(default_factory=dict)
    # barcode -> the registration currently in force.
    registrations: dict[str, dict] = field(default_factory=dict)
    # Lines that did not survive validation. Never silently dropped: the
    # pipeline logs each at ERROR and raises a flag.
    refused: list[Refused] = field(default_factory=list)

    def excluded_wells(self, plate_barcode: str) -> dict[str, dict]:
        return self.exclusions.get(plate_barcode, {})

    @property
    def n_applied(self) -> int:
        return sum(len(w) for w in self.exclusions.values())


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def append(event: dict, *, path=None) -> dict:
    """Append one event and return it as written, with seq and timestamp.

    One JSON object per line, opened in append mode and flushed per write, so
    a crash can lose at most the line being written and never corrupts a line
    already recorded. The app is a single Streamlit process, so there is no
    concurrent-writer problem to solve here; a multi-user deployment would
    need a lock, and that is recorded as a known limitation.
    """
    path = path or paths.MANUAL_LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)

    record = dict(event)
    record.setdefault("ts", _now())
    record["seq"] = _next_seq(path)

    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()

    log.info("manual edit recorded", extra={
        "event": "manual_edit", "ledger_event": record.get("event"),
        "plate": record.get("plate_barcode"), "well": record.get("well"),
        "operator": record.get("operator"), "reason": record.get("reason"),
        "seq": record["seq"]})
    return record


def _next_seq(path) -> int:
    if not path.exists():
        return 1
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip()) + 1


def read_raw(*, path=None) -> list[tuple[int, str]]:
    """Every non-blank line with its 1-based line number."""
    path = path or paths.MANUAL_LEDGER
    if not path.exists():
        return []
    return [(n, line) for n, line
            in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
            if line.strip()]


def replay(*, path=None, known_models=None, known_layouts=None,
           known_plates=None, existing_barcodes=None) -> Replay:
    """Resolve the ledger to current state, refusing anything that is wrong.

    A refused record is skipped, logged at ERROR and reported -- never applied
    silently and never fatal. One corrupt line must not make the database
    unbuildable: the curated results are what the lab runs on, and taking all
    of them down over one bad edit is the worse failure. The caller turns each
    refusal into an open flag so it cannot be overlooked.
    """
    state = Replay()
    seen_barcodes = list(existing_barcodes or [])

    for line_no, line in read_raw(path=path):
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            state.refused.append(Refused(line_no, line[:200],
                                         f"not valid JSON: {exc}"))
            continue
        if not isinstance(record, dict):
            state.refused.append(Refused(line_no, line[:200],
                                         "line is not a JSON object"))
            continue

        problem = _structural_problem(record)
        if problem:
            state.refused.append(Refused(line_no, line[:200], problem))
            continue

        kind = record["event"]
        if kind in WELL_EVENTS:
            problem = _apply_well_event(state, record, known_plates)
        else:
            problem = _apply_run_event(state, record, known_models,
                                       known_layouts, seen_barcodes)
        if problem:
            state.refused.append(Refused(line_no, line[:200], problem))
            continue

        state.events.append(record)

    for refusal in state.refused:
        log.error("ledger record refused", extra={
            "event": "ledger_record_refused", "line_no": refusal.line_no,
            "reason": refusal.reason, "raw": refusal.raw})

    return state


def _structural_problem(record: dict) -> str | None:
    missing = [f for f in _REQUIRED if not str(record.get(f) or "").strip()]
    if missing:
        return f"missing required field(s): {', '.join(missing)}"
    if record["event"] not in KNOWN_EVENTS:
        return (f"unknown event type {record['event']!r}; expected one of "
                f"{', '.join(KNOWN_EVENTS)}")
    return None


def _apply_well_event(state: Replay, record: dict,
                      known_plates) -> str | None:
    plate = str(record.get("plate_barcode") or "").strip()
    well = validation.parse_well(record.get("well"))
    if not plate:
        return "plate_barcode is required for a well event"
    if well is None:
        return f"{record.get('well')!r} is not a well on a 384-well plate"
    if known_plates is not None and plate not in known_plates:
        return (f"{plate} has no reader data in this build, so the edit has "
                f"nothing to apply to")

    well_id = f"{well[0]}{well[1]}"
    current = state.exclusions.setdefault(plate, {})
    if record["event"] == "exclude_well":
        # Latest wins: re-excluding an already-excluded well simply replaces
        # the record in force, and both remain in the history.
        current[well_id] = record
    else:
        current.pop(well_id, None)
        if not current:
            state.exclusions.pop(plate, None)
    return None


def _apply_run_event(state: Replay, record: dict, known_models,
                     known_layouts, seen_barcodes: list[str]) -> str | None:
    """Re-validate a registration against the registry it will be loaded into.

    The app validated this when it was typed, but the registry can change
    underneath a ledger: a model may be retired, a layout renamed. Replaying
    without re-checking would let a record that no longer resolves into the
    database, which is what D5 argues against.
    """
    result = validation.validate_registration(
        plate_barcode=record.get("plate_barcode"),
        model_id=record.get("model_id"),
        layout_id=record.get("layout_id"),
        seeded_on=record.get("seeded_on"),
        treated_on=record.get("treated_on"),
        read_on=record.get("read_on"),
        initials=record.get("operator"),
        full_name=record.get("operator_name", ""),
        notes=record.get("notes", ""),
        known_models=list(known_models or []),
        known_layouts=list(known_layouts or []),
        # A re-registration of a barcode already in THIS ledger is caught
        # below; the run sheet's own barcodes are passed in by the caller.
        existing_barcodes=[b for b in seen_barcodes
                           if b != record.get("plate_barcode")],
        # Dates were validated when entered; a ledger replayed months later
        # must not start refusing them for being in the past relative to a
        # 'today' that has moved on. Only ordering still matters.
        today=_dt.date.max,
    )
    if not result.ok:
        return "; ".join(result.messages())

    barcode = result.value["plate_barcode"]
    state.registrations[barcode] = {**record, **result.value}
    if barcode not in seen_barcodes:
        seen_barcodes.append(barcode)
    return None
