"""Evaluation epoch memoization for frozen optical state.

Inspired by Optiland's MIT-licensed ``optiland._epoch`` module (Copyright (c) 2024
Kramer Harrison). Provides a lightweight, engine-neutral, per-thread ``ContextVar``
memo store so repeated derived queries inside a single analysis or diagnostics pass
do not re-read native backends or recompute immutable quantities.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Hashable, Iterator, Optional, TypeVar

T = TypeVar("T")

_ACTIVE_EPOCH: ContextVar[Optional["EvaluationEpoch"]] = ContextVar(
    "optiforge_active_epoch", default=None
)


class EvaluationEpoch:
    """Short-lived memo store scoped to one frozen prescription/model state."""

    def __init__(self) -> None:
        self._memo: dict[tuple[int, Hashable], tuple[Any, Any]] = {}
        self.hits: int = 0
        self.misses: int = 0

    def __len__(self) -> int:
        return len(self._memo)

    def get_or_compute(
        self,
        owner: object,
        key: Hashable,
        compute: Callable[[], T],
    ) -> T:
        """Return memoized value for ``(owner, key)``, computing at most once."""
        memo_key = (id(owner), key)
        if memo_key in self._memo:
            stored_owner, value = self._memo[memo_key]
            if stored_owner is owner:
                self.hits += 1
                return value
        self.misses += 1
        value = compute()
        self._memo[memo_key] = (owner, value)
        return value


def current_epoch() -> Optional[EvaluationEpoch]:
    """Return the active evaluation epoch for the current context, or None."""
    return _ACTIVE_EPOCH.get()


@contextmanager
def evaluation_epoch() -> Iterator[EvaluationEpoch]:
    """Enter a new evaluation epoch, or reuse the enclosing one if active."""
    existing = _ACTIVE_EPOCH.get()
    if existing is not None:
        yield existing
        return
    epoch = EvaluationEpoch()
    token = _ACTIVE_EPOCH.set(epoch)
    try:
        yield epoch
    finally:
        _ACTIVE_EPOCH.reset(token)
