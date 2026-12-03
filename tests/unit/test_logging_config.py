"""Tests for clinvar_link.logging_config."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator

import pytest
import structlog

from clinvar_link.logging_config import configure_logging


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """Save and restore root logger handlers/level and structlog config."""
    saved_handlers = logging.root.handlers[:]
    saved_level = logging.root.level
    yield
    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)
    for handler in saved_handlers:
        logging.root.addHandler(handler)
    logging.root.setLevel(saved_level)
    structlog.reset_defaults()
    structlog.contextvars.clear_contextvars()


def test_logging_routes_to_stderr_not_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    """Configured stdlib StreamHandler and structlog must write to sys.stderr, not sys.stdout."""
    logger = configure_logging("INFO", "json")
    stream_handlers = [
        h for h in logging.getLogger().handlers if isinstance(h, logging.StreamHandler)
    ]
    assert stream_handlers
    assert all(h.stream is sys.stderr for h in stream_handlers)
    assert all(h.stream is not sys.stdout for h in stream_handlers)

    logging.getLogger("clinvar_link.test_stderr").info("stdlib-stderr-check")
    logger.info("structlog-stderr-check")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "stdlib-stderr-check" in captured.err
    assert "structlog-stderr-check" in captured.err
