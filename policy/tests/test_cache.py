import pytest

from policy.cache import (
    SemanticCacheGate,
    exact_key,
    normalize_prompt,
    semantic_cache_eligible,
)


def key(**overrides):
    args = dict(
        prompt="Explain zero-cost routing",
        model_version="model-2026-01",
        system_policy="default-policy-v1",
        privacy_scope="public_general_qa",
    )
    args.update(overrides)
    return exact_key(**args)


def test_normalization_collapses_whitespace_and_unicode():
    assert normalize_prompt("  a\t b\n c ") == "a b c"
    # NFKC folds full-width characters.
    assert normalize_prompt("ＡＢＣ") == "ABC"


def test_exact_key_is_deterministic():
    assert key() == key()
    assert key().startswith("exact:v1:")


def test_exact_key_ignores_insignificant_whitespace():
    assert key(prompt="a  b\n\tc") == key(prompt=" a b c ")


def test_exact_key_isolated_across_privacy_scopes():
    public = key(privacy_scope="public_general_qa")
    restricted = key(privacy_scope="restricted")
    assert public != restricted


def test_exact_key_isolated_across_model_and_policy():
    assert key(model_version="v1") != key(model_version="v2")
    assert key(system_policy="policy-a") != key(system_policy="policy-b")


def test_exact_key_preserves_case_semantics():
    assert key(prompt="Hello") != key(prompt="hello")


@pytest.mark.parametrize(
    "scope,expected",
    [
        ("public_general_qa", True),
        (" Public_General_QA ", True),
        ("public", False),
        ("restricted", False),
        ("sensitive", False),
        ("", False),
    ],
)
def test_semantic_cache_gate_limited_to_public_general_qa(scope, expected):
    assert semantic_cache_eligible(scope) is expected


def test_semantic_gate_threshold():
    gate = SemanticCacheGate(threshold=0.9)
    assert gate.hit("public_general_qa", 0.95) is True
    assert gate.hit("public_general_qa", 0.89) is False
    assert gate.hit("restricted", 1.0) is False
