"""Shared record types for everything the pipeline changes or caveats.

Two ideas, kept deliberately separate:

* Correction - something the pipeline CHANGED. Every correction carries both
  a `citation` (the documentary evidence: which file, which line, what the
  bench note actually said) and a `verification` (what in the data proves the
  change is right). A change is applied only when `verified` is true: a note
  is a CLAIM the pipeline checks, never an instruction it obeys.

* Flag - something the pipeline COULD NOT resolve. A flag changes no data. It
  travels with the plate and its results so the caveat is visible at the
  point of use. `requires_confirmation` marks the ones a human must close out
  (for example a pending mycoplasma result), which no amount of analysis of
  this dataset can settle.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass


@dataclass
class Correction:
    """A change the pipeline made to incoming data, with its justification."""

    entity: str             # 'plate_run' | 'plate_read' | 'well'
    entity_key: str         # e.g. 'MC384-10238' or 'MC384-10234:P1'
    field: str              # e.g. 'model_id'
    old_value: str
    new_value: str
    reason: str             # why the change is correct, in plain words
    rule: str               # which rule fired, e.g. 'annotated_model_correction'
    citation: str = ""      # documentary evidence: file, line, and the quote
    verification: str = ""  # data evidence that independently confirms it
    verified: bool = True   # False = claimed but NOT confirmed by the data

    def summary(self) -> str:
        return (f"{self.entity_key} {self.field}: {self.old_value!r} -> "
                f"{self.new_value!r} [{self.rule}]")


@dataclass
class Flag:
    """An unresolved caveat attached to a plate and its results."""

    plate_barcode: str
    code: str               # short machine-readable key
    severity: str           # 'info' | 'warning' | 'blocker'
    message: str
    citation: str = ""
    verification: str = ""
    # True when the data in this packet cannot settle it and a human must.
    requires_confirmation: bool = False
    resolved: bool = False

    @property
    def is_open(self) -> bool:
        return self.requires_confirmation and not self.resolved


_log = logging.getLogger(__name__)

_CITED_FILE = re.compile(r"[A-Za-z0-9_./-]+\.(?:csv|txt|md|yaml|xlsx|jsonl)\b")


def _locate(c: "Correction") -> dict:
    """Plate, well, read time and source file as fields of their own.

    entity_key packs them into one string ('MC384-10233:F17',
    'MC384-10236@2026-11-07 10:17:05'), which is unambiguous but means a
    filter on a plate has to parse it. Splitting them here keeps the key as
    stored and makes every correction findable by plain field match."""
    where: dict = {}
    key = c.entity_key or ""
    if "@" in key:                       # plate@read_time
        where["plate"], where["read_time"] = key.split("@", 1)
    elif c.entity == "well" and ":" in key:   # plate:well
        where["plate"], where["well"] = key.split(":", 1)
    elif key:
        where["plate"] = key
    cited = _CITED_FILE.match(c.citation or "")
    if cited:
        where["file"] = cited.group(0)
    return where


def log_corrections(corrections: "list[Correction]", *, stage: str) -> None:
    """Emit one structured log line per correction.

    Challenge 1 requires every data correction to be logged, and warns that
    silent fixes count against you even when the result is right. Logging at
    the point each correction is *created* turned out to miss most of them:
    48 of 51 reached the database without a log line, because only the few
    narratively interesting ones had a hand-written log call beside them.

    So this logs the collected list instead. Completeness is then structural
    -- a correction cannot enter the database without passing through here --
    rather than depending on whoever adds the next correction remembering to
    log it.

    An UNVERIFIED correction is logged at WARNING: it was claimed by a bench
    note but the data did not confirm it, which a reader should see at a
    glance.
    """
    for c in corrections:
        _log.log(
            logging.INFO if c.verified else logging.WARNING,
            "data_correction",
            extra={
                "event": "data_correction",
                "stage": stage,
                "entity": c.entity,
                "entity_key": c.entity_key,
                **_locate(c),
                "field": c.field,
                "old_value": c.old_value,
                "new_value": c.new_value,
                "rule": c.rule,
                "reason": c.reason,
                "citation": c.citation,
                "verification": c.verification,
                "verified": c.verified,
            },
        )
