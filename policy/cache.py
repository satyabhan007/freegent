"""Cache keys and the semantic-cache eligibility gate (plan.md section 7).

Exact cache keys bind a normalized prompt to the model version, system policy
and privacy scope, so a cached answer can never cross a privacy boundary or be
reused across model versions.  Semantic caching is gated to low-risk
``public_general_qa`` traffic only.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass

__all__ = [
    "KEY_VERSION",
    "PUBLIC_GENERAL_QA",
    "normalize_prompt",
    "exact_key",
    "semantic_cache_eligible",
    "SemanticCacheGate",
]

KEY_VERSION = "v1"
PUBLIC_GENERAL_QA = "public_general_qa"


def normalize_prompt(text: str) -> str:
    """Unicode NFKC + whitespace collapse + trim.

    Case is preserved: lowering the text can change meaning for code, names and
    identifiers, which would make cached answers wrong rather than merely
    non-matching.
    """

    if text is None:
        text = ""
    normalized = unicodedata.normalize("NFKC", str(text))
    return " ".join(normalized.split())


def _normalize_label(value: str) -> str:
    return normalize_prompt(value).lower()


def exact_key(
    prompt: str,
    model_version: str,
    system_policy: str,
    privacy_scope: str,
) -> str:
    """Stable SHA-256 key over the normalized cache identity tuple."""

    payload = {
        "prompt": normalize_prompt(prompt),
        "model_version": str(model_version),
        "system_policy": normalize_prompt(system_policy),
        "privacy_scope": _normalize_label(privacy_scope),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"exact:{KEY_VERSION}:{digest}"


def semantic_cache_eligible(privacy_scope: str) -> bool:
    """Semantic cache is allowed only for the public_general_qa scope."""

    return _normalize_label(privacy_scope) == PUBLIC_GENERAL_QA


@dataclass(frozen=True)
class SemanticCacheGate:
    """Eligibility plus a calibrated similarity threshold.

    Callers must additionally confirm the task is low-risk informational; the
    gate's single hard requirement is the public_general_qa privacy scope.
    """

    threshold: float = 0.95

    def eligible(self, privacy_scope: str) -> bool:
        return semantic_cache_eligible(privacy_scope)

    def hit(self, privacy_scope: str, similarity: float) -> bool:
        return self.eligible(privacy_scope) and similarity >= self.threshold
