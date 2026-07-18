"""Framework-independent durable-run transition policy."""

from __future__ import annotations

_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running", "canceled"}),
    "running": frozenset({"awaiting_approval", "succeeded", "failed", "canceled"}),
    "awaiting_approval": frozenset({"approved", "failed", "canceled"}),
    "approved": frozenset({"succeeded"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "canceled": frozenset(),
}


def can_transition_run(current: str, target: str) -> bool:
    """Return whether a lifecycle transition is permitted.

    ``RunStatus`` is a ``StrEnum`` and therefore satisfies this domain-level
    string contract without making the domain depend on application models.
    """

    current_value = str(current)
    target_value = str(target)
    return target_value == current_value or target_value in _TRANSITIONS.get(
        current_value, frozenset()
    )
