from datetime import datetime, timedelta, timezone

import pytest

from policy.engine import (
    Capabilities,
    CapacityExhausted,
    ExclusionReason,
    Model,
    RouteRequest,
    RoutingState,
    ZeroCostViolation,
    classify,
    decide,
    evaluate,
    filter_candidates,
    score,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
ALL_PROFILES = frozenset(
    {"fast", "balanced", "coding", "reasoning", "long-context", "sensitive-local"}
)


def make_model(model_id="m1", **overrides):
    defaults = dict(
        provider_id="prov",
        access_type="free_api",
        status="approved",
        terms_reviewed_at=NOW - timedelta(days=1),
        pricing_verified_at=NOW - timedelta(days=1),
        price_per_1k_input=0.0,
        price_per_1k_output=0.0,
        free_quota={"rpm": 60, "tpm": 100_000},
        data_retention="30d",
        capabilities=Capabilities(
            tasks=ALL_PROFILES,
            features=frozenset({"streaming", "json", "tools"}),
            context_window=128_000,
        ),
        quality={profile: 0.8 for profile in ALL_PROFILES},
        reliability=0.9,
        latency_ms=1_000.0,
        token_efficiency=0.7,
    )
    defaults.update(overrides)
    return Model(id=model_id, **defaults)


def make_request(**overrides):
    defaults = dict(
        privacy_level="public",
        task_type="coding",
        tokens_estimate=500,
        needs={},
    )
    defaults.update(overrides)
    return RouteRequest(**defaults)


def make_state(**overrides):
    defaults = dict(now=NOW)
    defaults.update(overrides)
    return RoutingState(**defaults)


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
def test_classify_sensitive_privacy_wins_over_everything():
    profile = classify("restricted", "coding", tokens_estimate=200_000, needs={"long_context": True})
    assert profile == "sensitive-local"


def test_classify_sensitive_task_type():
    assert classify("public", "medical", 100, {}) == "sensitive-local"


def test_classify_long_context_by_tokens_and_flag():
    assert classify("public", "general", 40_000, {}) == "long-context"
    assert classify("public", "general", 100, {"long_context": True}) == "long-context"


def test_classify_coding_reasoning_fast_balanced():
    assert classify("public", "coding", 500, {}) == "coding"
    assert classify("public", "math", 500, {}) == "reasoning"
    assert classify("public", "general", 500, {}) == "fast"
    assert classify("public", "general", 5_000, {}) == "balanced"


# --------------------------------------------------------------------------- #
# Hard filters
# --------------------------------------------------------------------------- #
def test_data_policy_is_checked_before_price():
    # Fails data policy (restricted data -> public retention) and also has an
    # unknown price; precedence must report the data-policy reason first.
    model = make_model(provider_id="pub", data_retention="30d", pricing_verified_at=None,
                       price_per_1k_input=None, price_per_1k_output=None)
    result = evaluate([model], make_request(privacy_level="restricted"), make_state())
    assert result.candidates == []
    assert result.excluded == [("m1", ExclusionReason.DATA_POLICY)]


def test_unknown_price_is_denied():
    model = make_model(pricing_verified_at=None, price_per_1k_input=None, price_per_1k_output=None)
    with pytest.raises(ZeroCostViolation):
        decide([model], make_request(), make_state())
    result = evaluate([model], make_request(), make_state())
    assert ("m1", ExclusionReason.UNKNOWN_PRICE) in result.excluded


def test_stale_price_is_denied():
    model = make_model(pricing_verified_at=NOW - timedelta(days=30))
    with pytest.raises(ZeroCostViolation):
        decide([model], make_request(), make_state())
    result = evaluate([model], make_request(), make_state())
    assert ("m1", ExclusionReason.UNKNOWN_PRICE) in result.excluded


def test_unverified_terms_is_denied():
    model = make_model(terms_reviewed_at=None)
    with pytest.raises(ZeroCostViolation):
        decide([model], make_request(), make_state())
    result = evaluate([model], make_request(), make_state())
    assert ("m1", ExclusionReason.TERMS_UNVERIFIED) in result.excluded


def test_paid_model_is_denied_no_fallback():
    model = make_model(price_per_1k_input=0.5, price_per_1k_output=1.5)
    with pytest.raises(ZeroCostViolation):
        decide([model], make_request(), make_state())


def test_unapproved_or_blocked_model_is_denied():
    for status in ("draft", "blocked"):
        model = make_model(status=status)
        with pytest.raises(ZeroCostViolation):
            decide([model], make_request(), make_state())


def test_unknown_data_retention_is_denied():
    model = make_model(data_retention=None)
    result = evaluate([model], make_request(), make_state())
    assert result.excluded == [("m1", ExclusionReason.DATA_POLICY)]


def test_capability_and_feature_filter():
    no_coding = make_model(capabilities=Capabilities(
        tasks=frozenset({"fast"}), features=frozenset(), context_window=10_000))
    result = evaluate([no_coding], make_request(task_type="coding"), make_state())
    assert result.excluded == [("m1", ExclusionReason.CAPABILITY)]

    no_tools = make_model(capabilities=Capabilities(
        tasks=ALL_PROFILES, features=frozenset({"json"}), context_window=10_000))
    result = evaluate([no_tools], make_request(needs={"tools": True}), make_state())
    assert result.excluded == [("m1", ExclusionReason.CAPABILITY)]


def test_context_window_filter():
    small = make_model(capabilities=Capabilities(
        tasks=ALL_PROFILES, features=frozenset(), context_window=1_000))
    result = evaluate([small], make_request(tokens_estimate=5_000), make_state())
    assert result.excluded == [("m1", ExclusionReason.CONTEXT_WINDOW)]


def test_health_and_quota_failures_are_capacity_not_zero_cost():
    model = make_model()
    unhealthy = evaluate([model], make_request(), make_state(health={"m1": False}))
    assert unhealthy.excluded == [("m1", ExclusionReason.UNHEALTHY)]
    with pytest.raises(CapacityExhausted):
        decide([model], make_request(), make_state(health={"m1": False}))

    no_quota = evaluate([model], make_request(), make_state(quota_available={"m1": False}))
    assert no_quota.excluded == [("m1", ExclusionReason.NO_QUOTA)]
    with pytest.raises(CapacityExhausted):
        decide([model], make_request(), make_state(quota_available={"m1": False}))


def test_filter_candidates_returns_only_passing_in_registry_order():
    good = make_model("good")
    blocked = make_model("blocked", status="blocked")
    passing = filter_candidates([blocked, good], make_request(), make_state())
    assert [m.id for m in passing] == ["good"]


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
def test_score_matches_documented_formula():
    model = make_model()
    state = make_state(quota_headroom={"m1": 0.5})
    # 0.35*0.8 + 0.25*0.5 + 0.20*0.9 + 0.10*(1/(1+1)) + 0.10*0.7
    expected = 0.35 * 0.8 + 0.25 * 0.5 + 0.20 * 0.9 + 0.10 * 0.5 + 0.10 * 0.7
    assert score(model, state, "coding") == pytest.approx(expected)


def test_decide_orders_by_score_descending():
    strong = make_model("strong", quality={"coding": 0.99}, reliability=1.0,
                        latency_ms=100.0, token_efficiency=1.0)
    weak = make_model("weak", quality={"coding": 0.10}, reliability=0.1,
                      latency_ms=9_000.0, token_efficiency=0.1)
    ordered = decide([weak, strong], make_request(), make_state())
    assert [m.id for m in ordered] == ["strong", "weak"]


def test_hard_filters_precede_scoring():
    # A perfect-quality model with unknown price must still lose to a modest
    # but fully verified model: filters are absolute.
    perfect_but_unknown = make_model(
        "perfect", quality={"coding": 1.0}, reliability=1.0,
        pricing_verified_at=None, price_per_1k_input=None, price_per_1k_output=None)
    modest = make_model("modest", quality={"coding": 0.4})
    ordered = decide([perfect_but_unknown, modest], make_request(), make_state())
    assert [m.id for m in ordered] == ["modest"]


def test_deterministic_tie_break_by_id():
    a = make_model("aaa")
    b = make_model("bbb")
    assert [m.id for m in decide([b, a], make_request(), make_state())] == ["aaa", "bbb"]
