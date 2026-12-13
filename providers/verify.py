#!/usr/bin/env python3
"""Offline-by-default verification gate runner for Freegent providers.

Modes:
  --dry-run (default)  Validates the registry and prints the per-provider human
                       verification checklist (balance, model IDs, limits, region,
                       data terms, and zero-cost/paid-fallback locks).
  --live               Refuses unless ALLOW_LIVE_PROVIDER_PROBES=1 is set in the
                       environment. Even when enabled, invokes only a single
                       minimal request stub that raises NotImplementedError so
                       this repository never calls external provider APIs.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

# Ensure sibling imports work whether invoked from repo root or providers/
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from validate import EXIT_OK, validate_registry  # noqa: E402

PROVIDER_CHECKS: dict[str, list[str]] = {
    "ollama_local": [
        "Balance / billing: Confirm local Ollama daemon runs on controlled host with zero external API billing.",
        "Model IDs & licenses: Confirm pulled models match pinned aliases (e.g., local-small, local-code) and licenses permit intended use.",
        "Limits / hardware: Confirm CPU/GPU RAM, context caps, and concurrency limits prevent memory exhaustion.",
        "Network / region: Confirm Ollama binds to loopback (127.0.0.1) or private network only; never expose unauthenticated port publicly.",
        "Data terms: Confirm zero external egress; approved for sensitive-local and restricted ERP payloads.",
    ],
    "ollama_cloud": [
        "Balance: Confirm active free allowance in Ollama account usage console (https://ollama.com/settings/usage).",
        "Model IDs: Discover current cloud model IDs dynamically; do not hardcode catalog examples as guaranteed free.",
        "Limits: Record cloud RPM/TPM/RPD/credits separately from Local Ollama; disable cloud routing if balance is exhausted or unknown.",
        "Region & auth: Verify official Ollama account flow and OLLAMA_API_KEY scope; confirm no auto-upgrade or paid overage.",
        "Data terms: Review hosted Ollama Cloud retention and training terms; block restricted ERP payloads unless explicitly cleared.",
    ],
    "gemini": [
        "Balance / tier: Confirm project is strictly on Google Gemini free API tier (no linked paid billing fallback).",
        "Model IDs: Confirm exact model IDs currently eligible on free tier via official Gemini rate-limit docs.",
        "Limits: Record per-model RPM, TPM, RPD, and daily reset timezone in account console.",
        "Region: Verify free tier availability in deployment account region.",
        "Data terms: Verify Google free-tier prompt logging/human-review/training terms; keep allows_restricted_erp=false unless enterprise zero-retention applies.",
    ],
    "groq": [
        "Balance / tier: Confirm Groq developer account is on free tier with no paid spend enabled.",
        "Model IDs: Confirm eligible model IDs in Groq console.",
        "Limits: Record actual RPM, TPM, RPD, and TPD limits for each shortlisted model.",
        "Region & auth: Confirm GROQ_API_KEY is active in deployment region and scoped cleanly.",
        "Data terms: Review Groq logging/data retention policy before routing non-public prompts.",
    ],
    "mistral": [
        "Balance / tier: Confirm Mistral console balance, trial/experiment eligibility, and zero-spend ceiling.",
        "Model IDs: Confirm eligible free/experiment model IDs.",
        "Limits: Record RPM/TPM/RPD/TPD and any credit expiry date.",
        "Region & auth: Confirm MISTRAL_API_KEY eligibility in account region.",
        "Data terms: Review Mistral free/experiment data retention and model training opt-out terms.",
    ],
    "openrouter": [
        "Balance / billing: Confirm account credit/spend cap is 0 and paid fallbacks are disabled.",
        "Model IDs: Enforce ':free' suffix filter and free_models_only=true; reject any model without ':free'.",
        "Limits: Record account-specific RPM and RPD limits on :free endpoints.",
        "Region & auth: Confirm OPENROUTER_API_KEY permissions and OpenRouter routing policy.",
        "Data terms: Check upstream model provider privacy/training flags on :free routes; forbid restricted ERP data.",
    ],
    "cloudflare": [
        "Balance / neurons: Confirm daily free Neurons allowance and ensure pay-as-you-go Workers AI billing is disabled.",
        "Model IDs: Confirm free/included Workers AI model IDs.",
        "Limits: Record daily Neurons cap and reset timezone separately from token/request dimensions.",
        "Region & auth: Confirm CLOUDFLARE_API_TOKEN least-privilege scope (Workers AI Read/Run only) and region.",
        "Data terms: Review Cloudflare Workers AI data retention and logging guarantees.",
    ],
    "cerebras": [
        "Balance / tier: Confirm Cerebras free developer tier eligibility and zero-spend limit.",
        "Model IDs: Confirm currently supported free-tier model IDs.",
        "Limits: Record live RPM, TPM, RPD, and TPD caps from console.",
        "Region & auth: Confirm CEREBRAS_API_KEY eligibility and region availability.",
        "Data terms: Review Cerebras privacy/data retention policy before approval.",
    ],
    "others": [
        "Default state: Keep status=blocked and enabled=false for all unverified OmniRoute catalog entries.",
        "Onboarding gate: Any individual catalog entry must be split into its own explicit registry record and pass full balance, model ID, limit, region, and data-terms review before approval.",
    ],
}


def format_provider_checklist(provider: dict[str, Any]) -> str:
    """Format a human-readable verification checklist for a single provider."""
    pid = provider.get("id", "<unknown>")
    name = provider.get("display_name", pid)
    status = provider.get("status", "<unknown>")
    enabled = provider.get("enabled", False)
    access_type = provider.get("access_type", "<unknown>")
    auth_env = provider.get("auth_env_var") or "none (local/no key)"
    reviewer = provider.get("reviewer") or "UNREVIEWED"
    terms_at = provider.get("terms_reviewed_at") or "PENDING"
    pricing_at = provider.get("pricing_verified_at") or "PENDING"
    reset_tz = provider.get("reset_tz") or "UNVERIFIED"
    dims = provider.get("free_quota", {}).get("dimensions", {})
    docs = provider.get("docs", [])

    lines = [
        f"=== [{pid}] {name} ===",
        f"  Access type        : {access_type}",
        f"  Status / Enabled   : {status} / enabled={enabled}",
        f"  Reviewer / Dates   : reviewer={reviewer}, terms_reviewed_at={terms_at}, pricing_verified_at={pricing_at}",
        f"  Auth env var       : {auth_env}",
        f"  Reset TZ           : {reset_tz}",
        (
            "  Quota dimensions   : "
            f"rpm={dims.get('rpm')}, tpm={dims.get('tpm')}, rpd={dims.get('rpd')}, "
            f"tpd={dims.get('tpd')}, cloud_credits={dims.get('cloud_credits')}, neurons={dims.get('neurons')}"
        ),
        "  Human verification checklist:",
    ]
    checks = PROVIDER_CHECKS.get(
        pid,
        [
            "Balance: Confirm zero-cost/free allowance and disabled paid fallback.",
            "Model IDs: Confirm active free model IDs.",
            "Limits: Record RPM/TPM/RPD/TPD/credits/neurons and reset_tz.",
            "Region: Confirm account region eligibility.",
            "Data terms: Confirm retention and training policy.",
        ],
    )
    for item in checks:
        lines.append(f"    [ ] {item}")
    if docs:
        lines.append("  Reference docs:")
        for doc in docs:
            lines.append(f"    - {doc}")
    return "\n".join(lines)


def run_minimal_probe_stub(provider: dict[str, Any]) -> None:
    """Single minimal live probe stub. Intentionally raises NotImplementedError."""
    pid = provider.get("id", "<unknown>")
    raise NotImplementedError(
        f"Live probe stub for provider {pid!r} is intentionally unimplemented: "
        "this repository must not make network calls or spend credits against AI providers."
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline-by-default provider verification gate runner.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Offline mode (default): validate registry and print per-provider verification checklist.",
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Refuses unless ALLOW_LIVE_PROVIDER_PROBES=1; even then only executes a NotImplementedError stub.",
    )
    parser.add_argument(
        "--provider",
        type=str,
        default=None,
        help="Optional provider id filter (e.g., gemini, openrouter, ollama_local).",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=_THIS_DIR / "registry.yaml",
        help="Path to provider registry YAML (default: providers/registry.yaml).",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=_THIS_DIR / "schema.json",
        help="Path to JSON schema (default: providers/schema.json).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    exit_code, issues, data = validate_registry(args.registry, args.schema)
    if exit_code != EXIT_OK or data is None:
        for issue in issues:
            print(f"ERROR [{issue.category}] {issue.path}: {issue.message}", file=sys.stderr)
        return exit_code

    providers: list[dict[str, Any]] = data.get("providers", [])
    if args.provider:
        providers = [p for p in providers if p.get("id") == args.provider]
        if not providers:
            print(f"ERROR: provider {args.provider!r} not found in {args.registry}", file=sys.stderr)
            return 1

    if args.live:
        if os.environ.get("ALLOW_LIVE_PROVIDER_PROBES") != "1":
            print(
                "REFUSED: --live requires ALLOW_LIVE_PROVIDER_PROBES=1. "
                "Offline mode is enforced by default to guarantee zero network calls and ₹0 spend.",
                file=sys.stderr,
            )
            return 2
        # Single minimal probe stub only (never iterates/spams or makes network requests)
        run_minimal_probe_stub(providers[0])
        return 0

    print("Freegent Provider Verification Checklist (OFFLINE DRY-RUN — no network calls made)")
    print(f"Registry: {args.registry} | Providers listed: {len(providers)}\n")
    for idx, prov in enumerate(providers):
        if idx > 0:
            print()
        print(format_provider_checklist(prov))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
