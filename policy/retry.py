"""Retry and fallback planner (plan.md section 6).

Pure decision logic: the caller executes the returned action.

Rules
-----
* 429            -> honor ``Retry-After`` and move to a distinct permitted
                    provider; if none, wait and retry the same provider up to the
                    per-provider retry cap, else capacity-exhausted.
* 5xx / timeout  -> exponential backoff with jitter, maximum 2 retries per
                    provider, then move provider / exhaust.
* 401/403/402    -> block the credential, never retry or route around billing.
* non-idempotent -> never retry (e.g. destructive agent tool calls).
* other 4xx      -> fail fast.

``jitter_fn(attempt) -> float`` is injectable so tests are deterministic; the
default returns a random jitter in ``[0, base_delay * 2**attempt]``.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

__all__ = [
    "Action",
    "AttemptError",
    "RetryDecision",
    "RetryPlanner",
    "plan_retry",
]

MAX_RETRIES_PER_PROVIDER = 2


class Action(str, Enum):
    RETRY = "retry_same_provider"
    RETRY_AFTER = "retry_same_provider_after_delay"
    NEXT_PROVIDER = "retry_next_provider"
    BLOCK_CREDENTIAL = "block_credential"
    NO_RETRY = "no_retry_non_idempotent"
    FAIL = "fail"
    EXHAUSTED = "capacity_exhausted"


@dataclass
class AttemptError:
    status: int | None = None
    error_type: str | None = None  # "timeout" | "connection" | ...
    retry_after: float | None = None
    idempotent: bool = True


@dataclass
class RetryDecision:
    action: Action
    delay: float
    reason: str
    retries_used: int = 0
    block_credential: bool = False


def _default_jitter(attempt: int, base_delay: float) -> float:
    return random.uniform(0.0, base_delay * (2**attempt))


def plan_retry(
    error: AttemptError,
    retries_done: int,
    has_next_provider: bool,
    *,
    base_delay: float = 0.5,
    max_delay: float = 30.0,
    max_retries: int = MAX_RETRIES_PER_PROVIDER,
    jitter_fn: Callable[[int], float] | None = None,
) -> RetryDecision:
    """Return the next action for a failed attempt on the current provider."""

    if not error.idempotent:
        return RetryDecision(Action.NO_RETRY, 0.0, "non-idempotent call is never retried")

    status = error.status
    if status in (401, 402, 403):
        return RetryDecision(
            Action.BLOCK_CREDENTIAL,
            0.0,
            f"authorization/billing failure ({status}); block credential",
            retries_done,
            block_credential=True,
        )

    is_transient = error.error_type == "timeout" or (
        status is not None and 500 <= status < 600
    )
    if is_transient:
        if retries_done < max_retries:
            delay = min(base_delay * (2**retries_done), max_delay)
            if jitter_fn is not None:
                delay += jitter_fn(retries_done)
            return RetryDecision(
                Action.RETRY,
                delay,
                f"transient failure ({error.error_type or status}); backoff and retry",
                retries_done,
            )
        if has_next_provider:
            return RetryDecision(
                Action.NEXT_PROVIDER,
                0.0,
                "retry cap reached on provider; fall back to next provider",
                retries_done,
            )
        return RetryDecision(
            Action.EXHAUSTED,
            0.0,
            "retry cap reached and no fallback provider",
            retries_done,
        )

    if status == 429:
        delay = (
            error.retry_after
            if error.retry_after is not None
            else min(base_delay * (2**retries_done), max_delay)
        )
        if has_next_provider:
            return RetryDecision(
                Action.NEXT_PROVIDER,
                delay,
                "rate limited; honor Retry-After and move to another provider",
                retries_done,
            )
        if retries_done < max_retries:
            return RetryDecision(
                Action.RETRY_AFTER,
                delay,
                "rate limited; honor Retry-After and retry same provider",
                retries_done,
            )
        return RetryDecision(
            Action.EXHAUSTED,
            delay,
            "rate limited, retry cap reached and no fallback provider",
            retries_done,
        )

    return RetryDecision(
        Action.FAIL, 0.0, f"non-retryable failure ({error.error_type or status})", retries_done
    )


@dataclass
class RetryPlanner:
    """Small stateful wrapper that tracks attempts per provider and blocked
    credentials plus an ordered candidate list."""

    candidates: list[str]
    base_delay: float = 0.5
    max_delay: float = 30.0
    max_retries: int = MAX_RETRIES_PER_PROVIDER
    jitter_fn: Callable[[int], float] | None = None
    attempts: dict[str, int] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)
    _index: int = 0

    @property
    def current(self) -> str | None:
        while self._index < len(self.candidates):
            provider = self.candidates[self._index]
            if provider not in self.blocked:
                return provider
            self._index += 1
        return None

    def _next_available(self) -> bool:
        for provider in self.candidates[self._index + 1 :]:
            if provider not in self.blocked:
                return True
        return False

    def on_failure(self, error: AttemptError) -> RetryDecision:
        provider = self.current
        if provider is None:
            return RetryDecision(Action.EXHAUSTED, 0.0, "no provider candidates remain")

        retries_done = self.attempts.get(provider, 0)
        decision = plan_retry(
            error,
            retries_done,
            self._next_available(),
            base_delay=self.base_delay,
            max_delay=self.max_delay,
            max_retries=self.max_retries,
            jitter_fn=self.jitter_fn,
        )

        if decision.action is Action.BLOCK_CREDENTIAL:
            self.blocked.add(provider)
            return decision
        if decision.action in (Action.RETRY, Action.RETRY_AFTER):
            self.attempts[provider] = retries_done + 1
            return decision
        if decision.action is Action.NEXT_PROVIDER:
            self._index += 1
            return decision
        return decision

    def reset_attempts(self, provider: str) -> None:
        """Call when a provider recovered, so its retry budget is fresh again."""

        self.attempts.pop(provider, None)
