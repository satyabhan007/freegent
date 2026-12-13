import pytest

from policy.retry import Action, AttemptError, RetryPlanner, plan_retry


def no_jitter(_attempt):
    return 0.0


def test_429_honors_retry_after_and_moves_provider():
    decision = plan_retry(
        AttemptError(status=429, retry_after=7.0), retries_done=0, has_next_provider=True)
    assert decision.action is Action.NEXT_PROVIDER
    assert decision.delay == 7.0


def test_429_without_fallback_waits_and_retries():
    decision = plan_retry(
        AttemptError(status=429, retry_after=3.0), retries_done=0, has_next_provider=False)
    assert decision.action is Action.RETRY_AFTER
    assert decision.delay == 3.0


def test_429_retry_cap_exhausts_without_fallback():
    decision = plan_retry(
        AttemptError(status=429, retry_after=2.0), retries_done=2, has_next_provider=False)
    assert decision.action is Action.EXHAUSTED


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_backoff_with_jitter_then_retry(status):
    d0 = plan_retry(AttemptError(status=status), 0, True, base_delay=0.5, jitter_fn=no_jitter)
    d1 = plan_retry(AttemptError(status=status), 1, True, base_delay=0.5, jitter_fn=no_jitter)
    assert d0.action is Action.RETRY and d0.delay == 0.5
    assert d1.action is Action.RETRY and d1.delay == 1.0


def test_timeout_is_transient():
    decision = plan_retry(AttemptError(error_type="timeout"), 0, True, jitter_fn=no_jitter)
    assert decision.action is Action.RETRY


def test_5xx_retry_cap_then_next_provider_then_exhausted():
    capped = plan_retry(AttemptError(status=503), 2, has_next_provider=True)
    assert capped.action is Action.NEXT_PROVIDER
    exhausted = plan_retry(AttemptError(status=503), 2, has_next_provider=False)
    assert exhausted.action is Action.EXHAUSTED


@pytest.mark.parametrize("status", [401, 402, 403])
def test_auth_and_billing_errors_block_credential(status):
    decision = plan_retry(AttemptError(status=status), 0, has_next_provider=True)
    assert decision.action is Action.BLOCK_CREDENTIAL
    assert decision.block_credential is True


def test_non_idempotent_calls_are_never_retried():
    decision = plan_retry(
        AttemptError(status=503, idempotent=False), 0, has_next_provider=True)
    assert decision.action is Action.NO_RETRY
    assert decision.delay == 0.0


def test_other_4xx_fails_fast():
    decision = plan_retry(AttemptError(status=400), 0, has_next_provider=True)
    assert decision.action is Action.FAIL


def test_planner_blocks_and_moves_to_next_provider():
    planner = RetryPlanner(["primary", "secondary"], jitter_fn=no_jitter)
    assert planner.current == "primary"

    blocked = planner.on_failure(AttemptError(status=401))
    assert blocked.action is Action.BLOCK_CREDENTIAL
    assert "primary" in planner.blocked
    assert planner.current == "secondary"


def test_planner_retries_then_falls_back():
    planner = RetryPlanner(["primary", "secondary"], jitter_fn=no_jitter)
    first = planner.on_failure(AttemptError(status=503))
    second = planner.on_failure(AttemptError(status=503))
    assert first.action is Action.RETRY and second.action is Action.RETRY
    third = planner.on_failure(AttemptError(status=503))
    assert third.action is Action.NEXT_PROVIDER
    assert planner.current == "secondary"


def test_planner_exhausts_when_all_blocked():
    planner = RetryPlanner(["only"], jitter_fn=no_jitter)
    planner.on_failure(AttemptError(status=403))
    assert planner.current is None
    decision = planner.on_failure(AttemptError(status=503))
    assert decision.action is Action.EXHAUSTED
