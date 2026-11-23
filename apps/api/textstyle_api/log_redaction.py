"""Log redaction (CLAUDE.md rule 4: no message text in logs).

Application code never logs message text. This filter is defence in depth:
- For `textstyle_api` loggers, every str argument is replaced by a placeholder
  unless it is wrapped in `SafeStr` (used only for ids, routes and enum values).
- For every logger, exception messages are dropped and only the exception type
  and traceback frames are kept, because exception messages (e.g. pydantic
  validation errors) can embed input values.

It is installed through the log record factory, so it applies to every record
before any handler (including test capture handlers) sees it.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

APP_LOGGER = "textstyle_api"
REDACTED = "[redacted]"


class SafeStr(str):
    """A string the caller asserts carries no user content (ids, route templates)."""


_SAFE_TYPES = (SafeStr, int, float, bool, type(None), UUID, datetime, Enum)


def _redact_value(value: Any) -> Any:
    return value if isinstance(value, _SAFE_TYPES) else REDACTED


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == APP_LOGGER or record.name.startswith(APP_LOGGER + "."):
            if isinstance(record.args, Mapping):
                record.args = {k: _redact_value(v) for k, v in record.args.items()}
            elif record.args:
                record.args = tuple(_redact_value(v) for v in record.args)
        if record.exc_info and record.exc_info[1] is not None:
            exc_type, _exc, tb = record.exc_info
            frames = "".join(traceback.format_tb(tb)) if tb is not None else ""
            name = exc_type.__name__ if exc_type is not None else "Exception"
            record.exc_text = f"Traceback (most recent call last):\n{frames}{name}: {REDACTED}"
            record.exc_info = None
        return True


_installed = False


def install_log_redaction() -> None:
    """Wrap the global log record factory once (idempotent)."""
    global _installed
    if _installed:
        return
    base = logging.getLogRecordFactory()
    redactor = RedactionFilter()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = base(*args, **kwargs)
        redactor.filter(record)
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
