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
