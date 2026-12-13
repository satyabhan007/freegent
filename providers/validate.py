#!/usr/bin/env python3
"""Stdlib-only validator for Freegent providers/registry.yaml.

Validates:
  1. Secret leakage scan (no hardcoded API keys, tokens, or private keys)
  2. JSON Schema shape against providers/schema.json
  3. Zero-cost invariant (unknown/missing/null/non-zero prices => error; no paid fallback)
  4. Approval & governance gates (status=approved requires terms_reviewed_at,
     pricing_verified_at, and reviewer; enabled=true requires status=approved;
     openrouter requires free_models_only=true and model_filter=":free")
  5. Plan provider inventory completeness (all 9 plan providers present)

Exit codes:
  0  Validation passed
  1  CLI usage error, missing file, or YAML/JSON parse error
  2  Schema shape, duplicate provider ID, or missing plan provider error
  3  Zero-cost / unknown-price policy violation
  4  Approval gate, enabled-status, or OpenRouter free-only marker violation
  5  Secret-looking string detected in registry file
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_IO_OR_PARSE = 1
EXIT_SCHEMA_ERROR = 2
EXIT_PRICING_ERROR = 3
EXIT_APPROVAL_ERROR = 4
EXIT_SECRET_ERROR = 5

REQUIRED_PLAN_PROVIDERS = (
    "ollama_cloud",
    "ollama_local",
    "gemini",
    "groq",
    "mistral",
    "openrouter",
    "cloudflare",
    "cerebras",
    "others",
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI/generic sk- key", re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{12,}\b")),
    ("OpenRouter key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{12,}\b")),
    ("Google/Gemini API key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("Groq API key", re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b")),
    ("Cerebras API key", re.compile(r"\bcsk-[A-Za-z0-9]{16,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("HuggingFace token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("Bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
INLINE_CREDENTIAL_RE = re.compile(
    r"""(?i)\b(?:api_key|api_token|secret_key|access_token|auth_token|password)\s*[:=]\s*["']?([A-Za-z0-9_./-]{16,})["']?"""
)


class YamlParseError(Exception):
    """Raised when the stdlib YAML subset parser encounters invalid syntax."""


@dataclass(frozen=True)
class ValidationIssue:
    category: str  # secret | schema | pricing | approval
    message: str
    path: str = "$"


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in text:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            cur.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            cur.append(ch)
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            cur.append(ch)
            continue
        if not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == sep and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _find_key_colon(text: str) -> int:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                return idx
    return -1


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "":
        return ""
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        try:
            return json.loads(val)
        except json.JSONDecodeError as exc:
            raise YamlParseError(f"Invalid double-quoted string {val}: {exc}") from exc
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1].replace("''", "'")
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item) for item in _split_top_level(inner, ",")]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for pair in _split_top_level(inner, ","):
            colon = _find_key_colon(pair)
            if colon < 0:
                raise YamlParseError(f"Invalid flow mapping entry: {pair!r}")
            k = str(_parse_scalar(pair[:colon]))
            v = _parse_scalar(pair[colon + 1 :])
            if k in result:
                raise YamlParseError(f"Duplicate key {k!r} in flow mapping")
            result[k] = v
        return result
    lower = val.lower()
    if lower in ("null", "~"):
        return None
    if lower == "true":
        return True
    if lower == "false":
        return False
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", val):
        return int(val)
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)\.[0-9]+", val):
        return float(val)
    return val


def load_yaml_stdlib(text: str) -> Any:
    """Parse standard indentation-based YAML (mappings, lists, flow collections, scalars)."""
    tokens: list[tuple[int, int, str]] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]:
            raise YamlParseError(f"Line {lineno}: tabs are not allowed in indentation")
        stripped_comment = _strip_comment(raw_line).rstrip()
        if not stripped_comment.strip():
            continue
        indent = len(stripped_comment) - len(stripped_comment.lstrip(" "))
        tokens.append((lineno, indent, stripped_comment.lstrip(" ")))

    if not tokens:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        lineno, indent, content = tokens[idx]
        if indent < min_indent:
            raise YamlParseError(f"Line {lineno}: unexpected indentation")
        if content == "-" or content.startswith("- "):
            return parse_list(idx, indent)
        return parse_dict(idx, indent)

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            lineno, indent, content = tokens[idx]
            if indent < list_indent:
                break
            if indent > list_indent:
                raise YamlParseError(f"Line {lineno}: unexpected indentation inside list")
            if not (content == "-" or content.startswith("- ")):
                break

            rest = content[1:].lstrip(" ") if len(content) > 1 else ""
            if not rest:
                idx += 1
                if idx >= len(tokens) or tokens[idx][1] <= list_indent:
                    items.append(None)
                else:
                    val, idx = parse_block(idx, list_indent + 1)
                    items.append(val)
                continue

            colon = _find_key_colon(rest)
            if colon >= 0:
                # Mapping starts on the "- key: val" line
                item_indent = lineno_indent = list_indent + (len(content) - len(rest))
                del lineno_indent
                item_dict: dict[str, Any] = {}
                key = str(_parse_scalar(rest[:colon]))
                val_raw = rest[colon + 1 :].strip()
                idx += 1
                if val_raw:
                    item_dict[key] = _parse_scalar(val_raw)
                else:
                    if idx < len(tokens) and tokens[idx][1] > item_indent:
                        nested, idx = parse_block(idx, item_indent + 1)
                        item_dict[key] = nested
                    else:
                        item_dict[key] = None
                while idx < len(tokens):
                    n_lineno, n_indent, n_content = tokens[idx]
                    if n_indent < item_indent:
                        break
                    if n_indent > item_indent:
                        raise YamlParseError(f"Line {n_lineno}: unexpected indentation in list item mapping")
                    if n_content == "-" or n_content.startswith("- "):
                        break
                    n_colon = _find_key_colon(n_content)
                    if n_colon < 0:
                        raise YamlParseError(f"Line {n_lineno}: expected mapping entry, got {n_content!r}")
                    nk = str(_parse_scalar(n_content[:n_colon]))
                    if nk in item_dict:
                        raise YamlParseError(f"Line {n_lineno}: duplicate key {nk!r}")
                    nv_raw = n_content[n_colon + 1 :].strip()
                    idx += 1
                    if nv_raw:
                        item_dict[nk] = _parse_scalar(nv_raw)
                    else:
                        if idx < len(tokens) and tokens[idx][1] > item_indent:
                            nested, idx = parse_block(idx, item_indent + 1)
                            item_dict[nk] = nested
                        else:
                            item_dict[nk] = None
                items.append(item_dict)
            else:
                items.append(_parse_scalar(rest))
                idx += 1
        return items, idx

    def parse_dict(idx: int, dict_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while idx < len(tokens):
            lineno, indent, content = tokens[idx]
            if indent < dict_indent:
                break
            if indent > dict_indent:
                raise YamlParseError(f"Line {lineno}: unexpected indentation in mapping")
            if content == "-" or content.startswith("- "):
                break
            colon = _find_key_colon(content)
            if colon < 0:
                raise YamlParseError(f"Line {lineno}: expected 'key: value', got {content!r}")
            key = str(_parse_scalar(content[:colon]))
            if key in mapping:
                raise YamlParseError(f"Line {lineno}: duplicate key {key!r}")
            val_raw = content[colon + 1 :].strip()
            idx += 1
            if val_raw:
                mapping[key] = _parse_scalar(val_raw)
            else:
                if idx < len(tokens) and tokens[idx][1] > dict_indent:
                    nested, idx = parse_block(idx, dict_indent + 1)
                    mapping[key] = nested
                else:
                    mapping[key] = None
        return mapping, idx

    parsed, next_idx = parse_block(0, 0)
    if next_idx != len(tokens):
        raise YamlParseError(f"Line {tokens[next_idx][0]}: trailing unparsed content")
    return parsed


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool))
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def validate_against_schema(
    instance: Any,
    schema: dict[str, Any],
    root_schema: dict[str, Any] | None = None,
    path: str = "$",
) -> list[ValidationIssue]:
    """Validate instance against a JSON Schema subset using only stdlib."""
    if root_schema is None:
        root_schema = schema
    issues: list[ValidationIssue] = []

    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError(f"Unsupported $ref: {ref}")
        def_name = ref.split("/", 2)[2]
        target = root_schema.get("$defs", {}).get(def_name)
        if target is None:
            raise ValueError(f"Missing $defs target: {def_name}")
        return validate_against_schema(instance, target, root_schema, path)

    if "type" in schema:
        allowed_types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_matches_json_type(instance, t) for t in allowed_types):
            issues.append(
                ValidationIssue(
                    "schema",
                    f"Expected type {allowed_types}, got {type(instance).__name__}",
                    path,
                )
            )
            return issues

    if "const" in schema and instance != schema["const"]:
        issues.append(ValidationIssue("schema", f"Expected constant {schema['const']!r}, got {instance!r}", path))

    if "enum" in schema and instance not in schema["enum"]:
        issues.append(ValidationIssue("schema", f"Value {instance!r} not in allowed enum {schema['enum']}", path))

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            issues.append(ValidationIssue("schema", f"String length {len(instance)} < minLength {schema['minLength']}", path))
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            issues.append(ValidationIssue("schema", f"String {instance!r} does not match pattern {schema['pattern']!r}", path))

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            issues.append(ValidationIssue("schema", f"Value {instance} < minimum {schema['minimum']}", path))

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            issues.append(ValidationIssue("schema", f"Array has {len(instance)} items, expected >= {schema['minItems']}", path))
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(instance):
                issues.extend(validate_against_schema(item, item_schema, root_schema, f"{path}[{idx}]"))

    if isinstance(instance, dict):
        for req_key in schema.get("required", []):
            if req_key not in instance:
                issues.append(ValidationIssue("schema", f"Missing required field {req_key!r}", path))
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in instance:
                if key not in props:
                    issues.append(ValidationIssue("schema", f"Unexpected property {key!r}", path))
        for key, prop_schema in props.items():
            if key in instance:
                issues.extend(validate_against_schema(instance[key], prop_schema, root_schema, f"{path}.{key}"))

    return issues


def scan_for_secrets(raw_text: str) -> list[ValidationIssue]:
    """Detect hardcoded secret-looking strings while permitting bare env var names."""
    issues: list[ValidationIssue] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                issues.append(
                    ValidationIssue(
                        "secret",
                        f"Line {lineno}: potential secret detected ({label})",
                        f"line:{lineno}",
                    )
                )
        for match in INLINE_CREDENTIAL_RE.finditer(line):
            candidate = match.group(1)
            # Allow documented env var names such as OPENROUTER_API_KEY
            if ENV_VAR_NAME_RE.fullmatch(candidate):
                continue
            issues.append(
                ValidationIssue(
                    "secret",
                    f"Line {lineno}: potential hardcoded credential value {candidate[:6]}...",
                    f"line:{lineno}",
                )
            )
    return issues


def _is_zero_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def check_pricing_policy(data: dict[str, Any]) -> list[ValidationIssue]:
    """Enforce zero-cost policy: unknown/missing/null/non-zero prices => error."""
    issues: list[ValidationIssue] = []
    policy = data.get("zero_cost_policy")
    if not isinstance(policy, dict):
        issues.append(ValidationIssue("pricing", "Missing top-level zero_cost_policy", "$.zero_cost_policy"))
    else:
        if policy.get("enforce_zero_cost") is not True:
            issues.append(ValidationIssue("pricing", "zero_cost_policy.enforce_zero_cost must be true", "$.zero_cost_policy.enforce_zero_cost"))
        if policy.get("unknown_price_action") != "deny":
            issues.append(ValidationIssue("pricing", "zero_cost_policy.unknown_price_action must be 'deny'", "$.zero_cost_policy.unknown_price_action"))
        if policy.get("allow_paid_fallback") is not False:
            issues.append(ValidationIssue("pricing", "zero_cost_policy.allow_paid_fallback must be false", "$.zero_cost_policy.allow_paid_fallback"))
        if not _is_zero_number(policy.get("budget_limit_inr")):
            issues.append(ValidationIssue("pricing", "zero_cost_policy.budget_limit_inr must be 0", "$.zero_cost_policy.budget_limit_inr"))

    providers = data.get("providers")
    if not isinstance(providers, list):
        return issues

    for idx, prov in enumerate(providers):
        if not isinstance(prov, dict):
            continue
        pid = prov.get("id", f"index_{idx}")
        p_path = f"$.providers[{idx}]({pid})"
        pricing = prov.get("pricing")
        if not isinstance(pricing, dict):
            issues.append(ValidationIssue("pricing", f"Provider {pid!r}: missing pricing metadata (unknown price => deny)", p_path))
            continue

        for price_field in ("input_per_1m_tokens", "output_per_1m_tokens"):
            val = pricing.get(price_field)
            if val is None or (isinstance(val, str) and val.strip().lower() in ("", "unknown", "tbd", "na", "n/a")):
                issues.append(
                    ValidationIssue(
                        "pricing",
                        f"Provider {pid!r}: {price_field} is unknown/missing ({val!r}); unknown price => error",
                        f"{p_path}.pricing.{price_field}",
                    )
                )
            elif not _is_zero_number(val):
                issues.append(
                    ValidationIssue(
                        "pricing",
                        f"Provider {pid!r}: {price_field} must be 0 to satisfy ₹0 hard cap, got {val!r}",
                        f"{p_path}.pricing.{price_field}",
                    )
                )

        budget_limit = pricing.get("budget_limit")
        if not _is_zero_number(budget_limit):
            issues.append(
                ValidationIssue(
                    "pricing",
                    f"Provider {pid!r}: pricing.budget_limit must be 0, got {budget_limit!r}",
                    f"{p_path}.pricing.budget_limit",
                )
            )
        if pricing.get("paid_fallback_allowed") is not False:
            issues.append(
                ValidationIssue(
                    "pricing",
                    f"Provider {pid!r}: pricing.paid_fallback_allowed must be false",
                    f"{p_path}.pricing.paid_fallback_allowed",
                )
            )
    return issues


def check_approval_gates(data: dict[str, Any], require_inventory: bool = True) -> list[ValidationIssue]:
    """Enforce approval prerequisites, enabled guard, OpenRouter :free marker, and inventory."""
    issues: list[ValidationIssue] = []
    providers = data.get("providers")
    if not isinstance(providers, list):
        return issues

    seen_ids: set[str] = set()
    for idx, prov in enumerate(providers):
        if not isinstance(prov, dict):
            continue
        pid = prov.get("id")
        p_path = f"$.providers[{idx}]({pid})"
        if isinstance(pid, str):
            if pid in seen_ids:
                issues.append(ValidationIssue("schema", f"Duplicate provider id {pid!r}", p_path))
            seen_ids.add(pid)

        status = prov.get("status")
        enabled = prov.get("enabled")

        if status == "approved":
            for req_field in ("terms_reviewed_at", "pricing_verified_at", "reviewer"):
                val = prov.get(req_field)
                if not isinstance(val, str) or not val.strip():
                    issues.append(
                        ValidationIssue(
                            "approval",
                            f"Provider {pid!r}: status=approved requires non-empty {req_field}",
                            f"{p_path}.{req_field}",
                        )
                    )

        if enabled is True and status != "approved":
            issues.append(
                ValidationIssue(
                    "approval",
                    f"Provider {pid!r}: enabled=true is forbidden when status={status!r} (must be 'approved')",
                    f"{p_path}.enabled",
                )
            )

        if pid == "openrouter":
            if prov.get("free_models_only") is not True:
                issues.append(
                    ValidationIssue(
                        "approval",
                        "Provider 'openrouter' requires free_models_only=true",
                        f"{p_path}.free_models_only",
                    )
                )
            if prov.get("model_filter") != ":free":
                issues.append(
                    ValidationIssue(
                        "approval",
                        "Provider 'openrouter' requires model_filter=':free'",
                        f"{p_path}.model_filter",
                    )
                )

    if require_inventory:
        missing = [req_id for req_id in REQUIRED_PLAN_PROVIDERS if req_id not in seen_ids]
        if missing:
            issues.append(
                ValidationIssue(
                    "schema",
                    f"Missing required plan providers: {', '.join(missing)}",
                    "$.providers",
                )
            )
    return issues


def validate_registry(
    registry_path: Path,
    schema_path: Path,
    require_inventory: bool = True,
) -> tuple[int, list[ValidationIssue], dict[str, Any] | None]:
    """Run all validation checks and return (exit_code, issues, parsed_data)."""
    try:
        raw_yaml = registry_path.read_text(encoding="utf-8")
    except OSError as exc:
        return EXIT_IO_OR_PARSE, [ValidationIssue("parse", f"Cannot read registry file: {exc}")], None

    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return EXIT_IO_OR_PARSE, [ValidationIssue("parse", f"Cannot load schema file: {exc}")], None

    issues: list[ValidationIssue] = []
    issues.extend(scan_for_secrets(raw_yaml))

    try:
        data = load_yaml_stdlib(raw_yaml)
    except YamlParseError as exc:
        issues.append(ValidationIssue("parse", f"YAML parse error: {exc}"))
        return EXIT_IO_OR_PARSE, issues, None

    if not isinstance(data, dict):
        issues.append(ValidationIssue("schema", "Registry root must be a YAML mapping"))
        return EXIT_SCHEMA_ERROR, issues, None

    issues.extend(validate_against_schema(data, schema))
    issues.extend(check_pricing_policy(data))
    issues.extend(check_approval_gates(data, require_inventory=require_inventory))

    if not issues:
        return EXIT_OK, [], data

    # Deterministic exit code priority: secret > pricing > approval > schema
    categories = {issue.category for issue in issues}
    if "secret" in categories:
        return EXIT_SECRET_ERROR, issues, data
    if "pricing" in categories:
        return EXIT_PRICING_ERROR, issues, data
    if "approval" in categories:
        return EXIT_APPROVAL_ERROR, issues, data
    return EXIT_SCHEMA_ERROR, issues, data


def build_arg_parser() -> argparse.ArgumentParser:
    default_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Validate Freegent providers/registry.yaml using Python stdlib only.",
        epilog=(
            "Exit codes: 0=valid, 1=IO/parse error, 2=schema/inventory error, "
            "3=zero-cost/unknown-price error, 4=approval/openrouter gate error, 5=secret detected."
        ),
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=default_dir / "registry.yaml",
        help="Path to provider registry YAML (default: providers/registry.yaml)",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=default_dir / "schema.json",
        help="Path to JSON schema (default: providers/schema.json)",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Skip full 9-provider plan inventory check (useful for testing subsets).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    exit_code, issues, data = validate_registry(
        args.registry,
        args.schema,
        require_inventory=not args.allow_partial,
    )
    if exit_code == EXIT_OK and data is not None:
        providers = data.get("providers", [])
        approved = [p["id"] for p in providers if p.get("status") == "approved"]
        draft = [p["id"] for p in providers if p.get("status") == "draft"]
        blocked = [p["id"] for p in providers if p.get("status") == "blocked"]
        print(
            f"OK: {args.registry} valid ({len(providers)} providers: "
            f"approved={approved}, draft={draft}, blocked={blocked})"
        )
        return EXIT_OK

    for issue in issues:
        print(f"ERROR [{issue.category}] {issue.path}: {issue.message}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
