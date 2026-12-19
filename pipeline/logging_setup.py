"""Structured logging: JSON Lines to logs/, human-readable text to console.

Two audiences, one logging call:

  * logs/pipeline.jsonl  one JSON object per line, queryable afterwards.
    Counting corrections per plate is then a SQL query, not a grep.
  * the console           plain text, so a person watching a run can see at a
    glance what happened and what went wrong.

Extra context is attached with the `extra=` argument and lands as top-level
keys in the JSON object, e.g.
    log.info("excluded well", extra={"plate": "MC384-10234", "well": "P1"})
"""

from __future__ import annotations

import datetime as dt
import json
import logging

from pipeline import paths

# Attributes LogRecord always carries; anything else was added via extra=.
_STANDARD = {
    "args", "asctime", "created", "exc_info", "exc_text", "filename",
    "funcName", "levelname", "levelno", "lineno", "message", "module",
    "msecs", "msg", "name", "pathname", "process", "processName",
    "relativeCreated", "stack_info", "taskName", "thread", "threadName",
}


class JsonLinesFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": dt.datetime.fromtimestamp(
                record.created, tz=dt.timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = repr(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    """Compact console line; appends extra context as key=value."""

    def format(self, record: logging.LogRecord) -> str:
        extras = " ".join(
            f"{k}={v}"
            for k, v in record.__dict__.items()
            if k not in _STANDARD and not k.startswith("_")
        )
        base = f"{record.levelname:<7} {record.getMessage()}"
        return f"{base}  {extras}" if extras else base


def configure(level: int = logging.INFO, *, reset: bool = True) -> None:
    """Attach the JSONL file handler and the console handler to the root logger."""
    paths.ensure_output_dirs()

    root = logging.getLogger()
    if reset:
        for handler in list(root.handlers):
            root.removeHandler(handler)
    root.setLevel(level)

    # Fresh file each run: the log describes THIS run, so an old run's errors
    # can never be mistaken for current ones.
    file_handler = logging.FileHandler(paths.PIPELINE_LOG, mode="w", encoding="utf-8")
    file_handler.setFormatter(JsonLinesFormatter())
    file_handler.setLevel(level)
    root.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(ConsoleFormatter())
    console.setLevel(level)
    root.addHandler(console)
