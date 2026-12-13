"""Zero-cost routing policy engine (pure Python, no network, no DB).

The engine implements the routing pipeline from plan.md sections 6-9:

    classify -> hard filters (precedence) -> score -> ordered candidates

Hard filters always precede scoring.  Any model whose price or terms are
unknown/unverified, or which is not explicitly approved, is excluded.  When no
candidate survives the engine raises a typed error:

    * ZeroCostViolation  - a zero-cost/terms gate rejected the options (fail closed)
    * CapacityExhausted  - healthy, zero-cost capacity is simply not available

Nothing here performs I/O; `registry` is any iterable of :class:`Model`
(or an object with a ``models`` attribute) and `state` is a
:class:`RoutingState`.  The gateway can build state from a live ledger via
:func:`state_from_ledger`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterable, Mapping

__all__ = [
    "PROFILES",
    "WEIGHTS",
    "Capabilities",
    "Model",
    "RouteRequest",
    "RoutingState",
    "ExclusionReason",
    "Evaluation",
    "PolicyError",
    "CapacityExhausted",
    "ZeroCostViolation",
    "classify",
    "filter_candidates",
    "score",
    "evaluate",
    "decide",
    "state_from_ledger",
]

PROFILES = ("fast", "balanced", "coding", "reasoning", "long-context", "sensitive-local")

# Plan section 6: suggested initial score weights.
WEIGHTS = {
    "task_quality": 0.35,
    "quota_headroom": 0.25,
    "reliability": 0.20,
    "latency": 0.10,
    "token_efficiency": 0.10,
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-12

LONG_CONTEXT_TOKENS = 32_000
FAST_MAX_TOKENS = 1_024

SENSITIVE_PRIVACY = frozenset({"restricted", "sensitive", "private", "local_only", "local-only"})
SENSITIVE_TASKS = frozenset(
    {"medical", "candidate", "financial", "fee", "pii", "sensitive", "health"}
)
CODING_TASKS = frozenset({"coding", "code", "codegen", "debug", "refactor", "programming"})
REASONING_TASKS = frozenset({"reasoning", "math", "analysis", "planning", "research"})
FAST_TASKS = frozenset({"fast", "qa", "classification", "extraction", "summarize_short"})

# Reverification cadence from plan section 4 (weekly price, monthly terms).
PRICING_MAX_AGE = timedelta(days=7)
TERMS_MAX_AGE = timedelta(days=30)

# Data-retention values permitted per privacy level.  Fail closed: unknown
# privacy levels and unknown retention values are never permitted.
_LOCAL_ONLY = frozenset({"local", "none"})
_ALLOWED_RETENTION = {
    "restricted": _LOCAL_ONLY,
    "sensitive": frozenset({"local", "none", "ephemeral"}),
    "private": frozenset({"local", "none", "ephemeral"}),
    "local_only": _LOCAL_ONLY,
    "local-only": _LOCAL_ONLY,
    "public": frozenset({"local", "none", "ephemeral", "30d", "retained", "standard"}),
    "public_general_qa": frozenset({"local", "none", "ephemeral", "30d", "retained", "standard"}),
}

APPROVED_STATUS = "approved"
FREE_ACCESS_TYPES = frozenset({"local", "free_api", "free_tier", "free"})


# --------------------------------------------------------------------------- #
# Registry model
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Capabilities:
    """What a model can do.  ``tasks`` holds task-profile names it serves."""

    tasks: frozenset[str] = frozenset()
    features: frozenset[str] = frozenset()
    context_window: int = 0


@dataclass
class Model:
    """Provider registry entry (fields mirror README hand-off contract)."""

    id: str
    provider_id: str
    access_type: str = "free_api"  # local | free_api | free_tier | paid
    status: str = "draft"  # draft | approved | blocked
    terms_reviewed_at: datetime | None = None
    pricing_verified_at: datetime | None = None
    # Price per 1k tokens.  None == unknown.  Both must be 0.0 to be zero-cost.
    price_per_1k_input: float | None = None
    price_per_1k_output: float | None = None
    free_quota: Mapping[str, float] | None = None  # rpm,tpm,rpd,tpd,cloud_credits,neurons
    reset_tz: str | None = None
    data_retention: str | None = None  # none | ephemeral | local | 30d | ...
    capabilities: Capabilities = field(default_factory=Capabilities)
    # Per-profile quality in [0, 1]; falls back to "balanced".
    quality: Mapping[str, float] = field(default_factory=dict)
    reliability: float = 0.9
    latency_ms: float = 1_000.0
    token_efficiency: float = 0.7
    quota_id: str | None = None


@dataclass
class RouteRequest:
    privacy_level: str = "restricted"
    task_type: str = "general"
    tokens_estimate: int = 0
    needs: Mapping[str, bool] = field(default_factory=dict)
    profile: str | None = None  # optional explicit override, still hard-filtered


@dataclass
class RoutingState:
    """Runtime view used by the filters/scorer.

    ``quota_headroom`` is a fraction in [0, 1] per model id, ``quota_available``
    says whether a model still has headroom for this request, and ``health``
    defaults to healthy when unset.  ``profile`` is filled by ``evaluate``.
    """

    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    health: Mapping[str, bool] = field(default_factory=dict)
    quota_headroom: Mapping[str, float] = field(default_factory=dict)
    quota_available: Mapping[str, bool] = field(default_factory=dict)
    profile: str = "balanced"

    def is_healthy(self, model: Model) -> bool:
        return self.health.get(model.id, True)

    def headroom(self, model: Model) -> float:
        return self.quota_headroom.get(model.id, 1.0)

    def has_quota(self, model: Model) -> bool:
        return self.quota_available.get(model.id, True)


# --------------------------------------------------------------------------- #
# Typed errors
# --------------------------------------------------------------------------- #
class PolicyError(Exception):
    """Base class for routing failures."""

    def __init__(self, message: str, *, excluded: Iterable[tuple[str, "ExclusionReason"]] = ()):
        super().__init__(message)
        self.excluded = list(excluded)


class ZeroCostViolation(PolicyError):
    """No option could be proven zero-cost / approved (fail closed)."""


class CapacityExhausted(PolicyError):
    """Zero-cost options exist in principle but none is currently available."""


class ExclusionReason(str, Enum):
    DATA_POLICY = "data_policy"
    NOT_APPROVED = "not_approved"
    TERMS_UNVERIFIED = "terms_unverified"
    UNKNOWN_PRICE = "unknown_price"
    PAID_MODEL = "paid_model"
    CAPABILITY = "capability"
    CONTEXT_WINDOW = "context_window"
    UNHEALTHY = "unhealthy"
    NO_QUOTA = "no_quota"


ZERO_COST_REASONS = frozenset(
    {
        ExclusionReason.NOT_APPROVED,
        ExclusionReason.TERMS_UNVERIFIED,
        ExclusionReason.UNKNOWN_PRICE,
        ExclusionReason.PAID_MODEL,
    }
)


@dataclass
class Evaluation:
    profile: str
    request: RouteRequest
    candidates: list[Model]
    excluded: list[tuple[str, ExclusionReason]]
    error: PolicyError | None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _clamp01(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return float(value)


def _iter_models(registry) -> Iterable[Model]:
    if hasattr(registry, "models"):
        return registry.models
    return registry


def _fresh(stamp: datetime | None, now: datetime, max_age: timedelta) -> bool:
    stamp = _utc(stamp)
    if stamp is None:
        return False
    return timedelta(0) <= (now - stamp) <= max_age


# --------------------------------------------------------------------------- #
# 1. Classification
# --------------------------------------------------------------------------- #
def classify(
    privacy_level: str,
    task_type: str,
    tokens_estimate: int = 0,
    needs: Mapping[str, bool] | None = None,
) -> str:
    """Map request attributes to one of :data:`PROFILES`.

    Precedence (first match wins): sensitive-local > long-context > coding >
    reasoning > fast > balanced.  Privacy wins over everything so restricted
    data never lands on a public profile.
    """

    privacy = (privacy_level or "restricted").strip().lower()
    task = (task_type or "general").strip().lower()
    needs = needs or {}

    if privacy in SENSITIVE_PRIVACY or task in SENSITIVE_TASKS:
        return "sensitive-local"
    if needs.get("long_context") or (tokens_estimate and tokens_estimate >= LONG_CONTEXT_TOKENS):
        return "long-context"
    if task in CODING_TASKS:
        return "coding"
    if task in REASONING_TASKS or needs.get("reasoning"):
        return "reasoning"
    if needs.get("fast") or (0 < tokens_estimate <= FAST_MAX_TOKENS) or task in FAST_TASKS:
        return "fast"
    return "balanced"


# --------------------------------------------------------------------------- #
# 2. Hard filters (strict precedence, first failure wins)
# --------------------------------------------------------------------------- #
def _data_policy_ok(model: Model, privacy_level: str) -> bool:
    privacy = (privacy_level or "restricted").strip().lower()
    allowed = _ALLOWED_RETENTION.get(privacy, _LOCAL_ONLY)
    retention = (model.data_retention or "unknown").strip().lower()
    return retention in allowed


def _zero_cost_reason(model: Model, now: datetime) -> ExclusionReason | None:
    if model.status != APPROVED_STATUS:
        return ExclusionReason.NOT_APPROVED
    if (model.access_type or "").strip().lower() not in FREE_ACCESS_TYPES:
        return ExclusionReason.PAID_MODEL
    if not _fresh(model.terms_reviewed_at, now, TERMS_MAX_AGE):
        return ExclusionReason.TERMS_UNVERIFIED
    if not _fresh(model.pricing_verified_at, now, PRICING_MAX_AGE):
        return ExclusionReason.UNKNOWN_PRICE
    if model.price_per_1k_input is None or model.price_per_1k_output is None:
        return ExclusionReason.UNKNOWN_PRICE
    if model.price_per_1k_input != 0 or model.price_per_1k_output != 0:
        return ExclusionReason.PAID_MODEL
    return None


def _capability_ok(model: Model, profile: str, request: RouteRequest) -> bool:
    caps = model.capabilities
    if profile not in caps.tasks:
        return False
    required = {name for name, needed in (request.needs or {}).items() if needed}
    return required.issubset(caps.features)


def _exclusion_reason(
    model: Model, request: RouteRequest, profile: str, state: RoutingState
) -> ExclusionReason | None:
    # Precedence is fixed and matches plan section 6: data policy, zero-price
    # verification, capability, context, health, quota.  First failure wins.
    if not _data_policy_ok(model, request.privacy_level):
        return ExclusionReason.DATA_POLICY
    zero_reason = _zero_cost_reason(model, _utc(state.now))
    if zero_reason is not None:
        return zero_reason
    if not _capability_ok(model, profile, request):
        return ExclusionReason.CAPABILITY
    if model.capabilities.context_window < max(request.tokens_estimate, 0):
        return ExclusionReason.CONTEXT_WINDOW
    if not state.is_healthy(model):
        return ExclusionReason.UNHEALTHY
    if not state.has_quota(model):
        return ExclusionReason.NO_QUOTA
    return None


def filter_candidates(
    registry, request: RouteRequest, state: RoutingState | None = None
) -> list[Model]:
    """Return every model that passes all hard filters (registry order)."""

    state = state or RoutingState()
    profile = request.profile or classify(
        request.privacy_level, request.task_type, request.tokens_estimate, request.needs
    )
    state.profile = profile
    return [
        model
        for model in _iter_models(registry)
        if _exclusion_reason(model, request, profile, state) is None
    ]


# --------------------------------------------------------------------------- #
# 3. Scoring (deterministic)
# --------------------------------------------------------------------------- #
def score(model: Model, state: RoutingState | None = None, profile: str | None = None) -> float:
    """Weighted score from plan section 6.  Pure and deterministic."""

    state = state or RoutingState()
    profile = profile or state.profile
    quality = model.quality.get(profile, model.quality.get("balanced", 0.0))
    headroom = state.headroom(model)
    latency = 1.0 / (1.0 + max(model.latency_ms, 0.0) / 1_000.0)
    components = {
        "task_quality": _clamp01(quality),
        "quota_headroom": _clamp01(headroom),
        "reliability": _clamp01(model.reliability),
        "latency": _clamp01(latency),
        "token_efficiency": _clamp01(model.token_efficiency),
    }
    return sum(WEIGHTS[name] * value for name, value in components.items())


# --------------------------------------------------------------------------- #
# 4. Decide
# --------------------------------------------------------------------------- #
def evaluate(
    registry, request: RouteRequest, state: RoutingState | None = None
) -> Evaluation:
    """Run the full pipeline and return candidates plus exclusion diagnostics."""

    state = state or RoutingState()
    profile = request.profile or classify(
        request.privacy_level, request.task_type, request.tokens_estimate, request.needs
    )
    state.profile = profile

    passing: list[Model] = []
    excluded: list[tuple[str, ExclusionReason]] = []
    for model in _iter_models(registry):
        reason = _exclusion_reason(model, request, profile, state)
        if reason is None:
            passing.append(model)
        else:
            excluded.append((model.id, reason))

    passing.sort(key=lambda m: (-score(m, state, profile), m.id))

    error: PolicyError | None = None
    if not passing:
        reasons = {reason for _, reason in excluded}
        if reasons & ZERO_COST_REASONS:
            error = ZeroCostViolation(
                "no candidate passed the zero-cost/terms gate", excluded=excluded
            )
        else:
            error = CapacityExhausted(
                "no zero-cost candidate is currently available", excluded=excluded
            )
    return Evaluation(profile=profile, request=request, candidates=passing, excluded=excluded, error=error)


def decide(registry, request: RouteRequest, state: RoutingState | None = None) -> list[Model]:
    """Return ordered candidates, or raise :class:`ZeroCostViolation` /
    :class:`CapacityExhausted`."""

    result = evaluate(registry, request, state)
    if result.error is not None:
        raise result.error
    return result.candidates


# --------------------------------------------------------------------------- #
# Ledger adapter
# --------------------------------------------------------------------------- #
def state_from_ledger(registry, ledger, now: datetime | None = None) -> RoutingState:
    """Build a :class:`RoutingState` from a ledger-like object.

    The ledger only needs ``headroom_fraction(quota_id)`` and
    ``has_headroom(quota_id)``; see :mod:`policy.ledger`.
    """

    now = now or datetime.now(timezone.utc)
    headroom: dict[str, float] = {}
    available: dict[str, bool] = {}
    for model in _iter_models(registry):
        quota_id = model.quota_id or model.id
        headroom[model.id] = ledger.headroom_fraction(quota_id)
        available[model.id] = ledger.has_headroom(quota_id)
    return RoutingState(now=now, quota_headroom=headroom, quota_available=available)
