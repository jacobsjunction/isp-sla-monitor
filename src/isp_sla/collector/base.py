"""Backend protocol + registry.

A backend performs *one* measurement and returns a :class:`Measurement`. It must
never raise for an ordinary network failure: a failed test is itself a data
point (it is how outages are observed), so it is returned with
``status="failed"`` and a sanitised error string.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from isp_sla.schema import STATUS_FAILED, Measurement, to_frame
from isp_sla.storage import LoadResult, ParquetLake

_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6 = re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}\b")
_URL = re.compile(r"https?://\S+")


def sanitise_error(exc: BaseException | str, limit: int = 200) -> str:
    """Strip IPs and URLs (which can name a test server near home) from errors."""
    text = f"{type(exc).__name__}: {exc}" if isinstance(exc, BaseException) else str(exc)
    text = _URL.sub("<url>", text)
    text = _IPV4.sub("<ip>", text)
    text = _IPV6.sub("<ip>", text)
    return text[:limit]


class Backend(Protocol):
    name: str

    def measure(self) -> Measurement: ...


_REGISTRY: dict[str, Callable[..., Backend]] = {}


def register_backend(name: str) -> Callable[[Callable[..., Backend]], Callable[..., Backend]]:
    def deco(factory: Callable[..., Backend]) -> Callable[..., Backend]:
        _REGISTRY[name] = factory
        return factory

    return deco


def get_backend(name: str, **kwargs) -> Backend:
    # import for registration side effects
    from isp_sla.collector import ookla, speedtest_cli  # noqa: F401

    try:
        return _REGISTRY[name](**kwargs)
    except KeyError:
        raise ValueError(f"unknown backend {name!r}; available: {sorted(_REGISTRY)}") from None


def failed(source: str, exc: BaseException | str, at: datetime | None = None) -> Measurement:
    return Measurement(
        measured_at=at or datetime.now(UTC),
        source=source,
        status=STATUS_FAILED,
        error=sanitise_error(exc),
    )


def run_collection(backend: Backend, lake: ParquetLake) -> tuple[Measurement, LoadResult]:
    """Take one measurement and land it in the lake."""
    m = backend.measure()
    return m, lake.upsert(to_frame([m]))
