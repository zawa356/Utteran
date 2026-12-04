"""Route typed observations to the current private worker or smoke process sink."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from utteran_contracts.diagnostics import Diagnostic

_sink: ContextVar[Callable[[Diagnostic], None] | None] = ContextVar("diagnostic_sink", default=None)


@contextmanager
def capture_diagnostics(sink: Callable[[Diagnostic], None]) -> Iterator[None]:
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def diagnostics_enabled() -> bool:
    return _sink.get() is not None


def record_diagnostic(record: Diagnostic) -> None:
    sink = _sink.get()
    if sink is not None:
        sink(record)
