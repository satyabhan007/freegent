#!/usr/bin/env python3
"""Deterministic, fail-closed catalog exporter for Freegent providers.

Validates providers/registry.yaml against providers/schema.json (plus zero-cost,
approval, OpenRouter, and secret-scan gates), then writes providers/catalog.json
deterministically with sorted keys and sorted providers and zero timestamps.

Fails closed on any validation error: exits non-zero and never creates or
modifies the output catalog file.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from validate import EXIT_IO_OR_PARSE, EXIT_OK, validate_registry  # noqa: E402


def _normalize_capabilities(raw: dict[str, Any]) -> dict[str, Any]:
    caps = copy.deepcopy(raw)
    profiles = caps.get("task_profiles")
    if isinstance(profiles, list):
        caps["task_profiles"] = sorted(str(item) for item in profiles)
    return caps


def _normalize_free_quota(raw: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(raw)


def _extract_models(prov: dict[str, Any]) -> list[str]:
    if "models" in prov and isinstance(prov["models"], list):
        return sorted(str(m) for m in prov["models"])
    if prov.get("status") == "approved" and isinstance(prov.get("model_aliases"), list):
        return sorted(str(m) for m in prov["model_aliases"])
    return []


def build_catalog(data: dict[str, Any]) -> dict[str, Any]:
    """Transform a validated registry mapping into a deterministic catalog dict (no timestamps)."""
    raw_providers = data.get("providers", [])
    exported_providers: list[dict[str, Any]] = []

    for prov in sorted(raw_providers, key=lambda item: str(item["id"])):
        exported_providers.append(
            {
                "id": prov["id"],
                "status": prov["status"],
                "access_type": prov["access_type"],
                "base_url": prov.get("base_url"),
                "models": _extract_models(prov),
                "capabilities": _normalize_capabilities(prov["capabilities"]),
                "free_quota": _normalize_free_quota(prov["free_quota"]),
            }
        )

    return {
        "version": data["version"],
        "zero_cost_policy": copy.deepcopy(data["zero_cost_policy"]),
        "providers": exported_providers,
    }


def serialize_catalog(catalog: dict[str, Any]) -> str:
    """Serialize catalog deterministically with sorted keys and trailing newline."""
    return json.dumps(catalog, sort_keys=True, indent=2) + "\n"


def export_catalog(
    registry_path: Path,
    schema_path: Path,
    output_path: Path,
    require_inventory: bool = True,
) -> int:
    """Validate registry and atomically write deterministic catalog.json; fail closed on error."""
    exit_code, issues, data = validate_registry(
        registry_path,
        schema_path,
        require_inventory=require_inventory,
    )
    if exit_code != EXIT_OK or data is None:
        for issue in issues:
            print(f"ERROR [{issue.category}] {issue.path}: {issue.message}", file=sys.stderr)
        return exit_code

    catalog = build_catalog(data)
    payload = serialize_catalog(catalog)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            dir=str(output_path.parent),
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, output_path)
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        print(f"ERROR [io] Cannot write catalog {output_path}: {exc}", file=sys.stderr)
        return EXIT_IO_OR_PARSE

    return EXIT_OK


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate providers/registry.yaml and deterministically export providers/catalog.json.",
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
    parser.add_argument(
        "--output",
        type=Path,
        default=_THIS_DIR / "catalog.json",
        help="Output JSON catalog path (default: providers/catalog.json).",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Skip full 9-provider plan inventory check (useful for testing subsets).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    rc = export_catalog(
        args.registry,
        args.schema,
        args.output,
        require_inventory=not args.allow_partial,
    )
    if rc == EXIT_OK:
        print(f"OK: exported deterministic catalog to {args.output}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
