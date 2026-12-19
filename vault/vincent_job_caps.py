"""Named caps for Hub page-plan jobs (Rung 2 slice 1)."""

from __future__ import annotations

MAX_STEPS = 24
MAX_SECONDS = 600
STALE_GRACE_SECONDS = 60
# TODO: populate when isolated worker exists — slice 1 has no host matcher
HOSTILE_HOST_SUFFIXES: frozenset[str] = frozenset()


def should_isolate(*, isolated: bool, url: str) -> bool:
    """Slice 1: explicit flag only. Host patterns deferred to worker slice."""
    return bool(isolated)
