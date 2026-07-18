"""Run-lifecycle policy tests."""

from revenue_manager.application.models import RunStatus
from revenue_manager.domain.run_lifecycle import can_transition_run


def test_expected_run_transitions_are_allowed() -> None:
    assert can_transition_run(RunStatus.PENDING, RunStatus.RUNNING)
    assert can_transition_run(RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL)
    assert can_transition_run(RunStatus.AWAITING_APPROVAL, RunStatus.APPROVED)
    assert can_transition_run(RunStatus.APPROVED, RunStatus.SUCCEEDED)


def test_terminal_run_cannot_restart() -> None:
    assert not can_transition_run(RunStatus.SUCCEEDED, RunStatus.RUNNING)
    assert not can_transition_run(RunStatus.CANCELED, RunStatus.RUNNING)
