"""Structured logging: JSON Lines to logs/, human-readable text to console.

Two audiences, one logging call:

  * logs/pipeline.jsonl  one JSON object per line, queryable afterwards.
    Counting corrections per plate is then a SQL query, not a grep.
  * the console           plain text, so a person watching a run can see at a
    glance what happened and what went wrong.

Extra context is attached with the `extra=` argument and lands as top-level
keys in the JSON object, e.g.
    log.info("excluded well", extra={"plate": "MC384-10234", "well": "P1"})

RUNS, AND WHY A PREVIEW IS (ALMOST) SILENT
------------------------------------------
Every line logged inside `run_context()` carries a `run_id` and a `run_kind`
(pipeline | app_rebuild | preview), so lines from different builds can never
be mixed up. A real build -- the CLI, or the app rebuilding after an edit --
starts the log file afresh, so logs/pipeline.jsonl always describes the
database as it now stands.

A PREVIEW is the app running the pipeline with a candidate edit to show its
effect, and then throwing the result away. Its per-step lines are dropped:
otherwise a preview that was cancelled would leave "data correction" lines in
the log for a change that was never made. It writes exactly one line, marked
`preview_summary`, saying what was previewed and that nothing was applied.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import json
import logging
import uuid

from pipeline import paths

# Attributes LogRecord always carries; anything else was added via extra=.
_STANDARD = {
    "args", "asctime", "created", "exc_info", "exc_text", "filename",
    "funcName", "levelname", "levelno", "lineno", "message", "module",
    "msecs", "msg", "name", "pathname", "process", "processName",
    "relativeCreated", "stack_info", "taskName", "thread", "threadName",
}


_RUN: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "pipeline_run", default=None)


@contextlib.contextmanager
def run_context(kind: str):
    """Tag every line logged inside with a run id; silence a preview's lines."""
    token = _RUN.set({"run_id": uuid.uuid4().hex[:8], "run_kind": kind})
    try:
        yield _RUN.get()
    finally:
        _RUN.reset(token)


class _RunFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        run = _RUN.get()
        if run is None:
            return True
        record.run_id = run["run_id"]
        record.run_kind = run["run_kind"]
        if run["run_kind"] == "preview":
            return bool(getattr(record, "preview_summary", False))
        return True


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


class _PipelineFileHandler(logging.FileHandler):
    """Marker type, so start_new_log() can find and replace exactly this one."""


def _file_handler(level: int, mode: str) -> logging.Handler:
    handler = _PipelineFileHandler(paths.PIPELINE_LOG, mode=mode,
                                   encoding="utf-8")
    handler.setFormatter(JsonLinesFormatter())
    handler.setLevel(level)
    handler.addFilter(_RunFilter())
    return handler


def configure(level: int = logging.INFO, *, reset: bool = True,
              file_mode: str = "w") -> None:
    """Attach the JSONL file handler and the console handler to the root logger.

    `file_mode="w"` (the CLI) starts a fresh file: the log describes THIS run,
    so an old run's errors can never be mistaken for current ones. The app
    passes "a" so that merely opening it does not wipe the log of the last
    pipeline run; its own real builds call start_new_log().
    """
    paths.ensure_output_dirs()

    root = logging.getLogger()
    if reset:
        for handler in list(root.handlers):
            root.removeHandler(handler)
    root.setLevel(level)

    root.addHandler(_file_handler(level, file_mode))

    console = logging.StreamHandler()
    console.setFormatter(ConsoleFormatter())
    console.setLevel(level)
    console.addFilter(_RunFilter())
    root.addHandler(console)


def start_new_log() -> None:
    """Truncate the log file before a real build, keeping the other handlers."""
    root = logging.getLogger()
    level = logging.INFO
    for handler in list(root.handlers):
        if isinstance(handler, _PipelineFileHandler):
            level = handler.level
            root.removeHandler(handler)
            handler.close()
    paths.ensure_output_dirs()
    root.addHandler(_file_handler(level, "w"))
