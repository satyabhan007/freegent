"""Offline pytest suite for providers/validate.py, providers/verify.py, and providers/registry.yaml."""

from __future__ import annotations

import ast
import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

PROVIDERS_DIR = Path(__file__).resolve().parent
REGISTRY_PATH = PROVIDERS_DIR / "registry.yaml"
SCHEMA_PATH = PROVIDERS_DIR / "schema.json"

if str(PROVIDERS_DIR) not in sys.path:
    sys.path.insert(0, str(PROVIDERS_DIR))

import export_catalog  # noqa: E402
import validate  # noqa: E402
import verify  # noqa: E402


def _to_yaml(value: Any, indent: int = 0) -> str:
    """Serialize simple Python structures to clean YAML for test fixtures."""
    pad = "  " * indent
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines: list[str] = []
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.append(_to_yaml(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {_scalar_yaml(v)}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "[]"
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                first = True
                for k, v in item.items():
                    prefix = f"{pad}- " if first else f"{pad}  "
                    first = False
                    if isinstance(v, (dict, list)) and v:
                        lines.append(f"{prefix}{k}:")
                        lines.append(_to_yaml(v, indent + 2))
                    else:
                        lines.append(f"{prefix}{k}: {_scalar_yaml(v)}")
            else:
                lines.append(f"{pad}- {_scalar_yaml(item)}")
        return "\n".join(lines)
    return _scalar_yaml(value)


def _scalar_yaml(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list) and not v:
        return "[]"
    if isinstance(v, dict) and not v:
        return "{}"
    return json.dumps(str(v))


@pytest.fixture()
def base_registry() -> dict[str, Any]:
    return copy.deepcopy(validate.load_yaml_stdlib(REGISTRY_PATH.read_text(encoding="utf-8")))


def _write_temp_registry(tmp_path: Path, data: dict[str, Any]) -> Path:
    target = tmp_path / "registry.yaml"
    target.write_text(_to_yaml(data) + "\n", encoding="utf-8")
    return target


def _provider_by_id(data: dict[str, Any], pid: str) -> dict[str, Any]:
    for prov in data["providers"]:
        if prov["id"] == pid:
            return prov
    raise KeyError(pid)


def test_shipped_registry_validates_cleanly() -> None:
    code, issues, data = validate.validate_registry(REGISTRY_PATH, SCHEMA_PATH)
    assert code == validate.EXIT_OK, f"Unexpected issues: {issues}"
    assert issues == []
    assert data is not None

    providers = data["providers"]
    ids = [p["id"] for p in providers]
    for required_id in validate.REQUIRED_PLAN_PROVIDERS:
        assert required_id in ids

    approved = [p["id"] for p in providers if p["status"] == "approved"]
    enabled = [p["id"] for p in providers if p["enabled"]]
    assert approved == ["ollama_local"]
    assert enabled == ["ollama_local"]


def test_stdlib_yaml_and_jsonschema_equivalence() -> None:
    yaml = pytest.importorskip("yaml")
    jsonschema = pytest.importorskip("jsonschema")

    raw = REGISTRY_PATH.read_text(encoding="utf-8")
    stdlib_parsed = validate.load_yaml_stdlib(raw)
    pyyaml_parsed = yaml.safe_load(raw)
    assert stdlib_parsed == pyyaml_parsed

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=pyyaml_parsed, schema=schema)


def test_unknown_or_null_price_rejected(tmp_path: Path, base_registry: dict[str, Any]) -> None:
    gemini = _provider_by_id(base_registry, "gemini")
    gemini["pricing"]["input_per_1m_tokens"] = None
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR
    assert any(i.category == "pricing" for i in issues)

    gemini["pricing"]["input_per_1m_tokens"] = "unknown"
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR

    del gemini["pricing"]
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR


def test_nonzero_price_and_budget_rejected(tmp_path: Path, base_registry: dict[str, Any]) -> None:
    groq = _provider_by_id(base_registry, "groq")
    groq["pricing"]["output_per_1m_tokens"] = 0.25
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, _, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR

    groq["pricing"]["output_per_1m_tokens"] = 0
    groq["pricing"]["budget_limit"] = 5
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, _, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR


def test_paid_fallback_rejected(tmp_path: Path, base_registry: dict[str, Any]) -> None:
    mistral = _provider_by_id(base_registry, "mistral")
    mistral["pricing"]["paid_fallback_allowed"] = True
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, _, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR

    mistral["pricing"]["paid_fallback_allowed"] = False
    base_registry["zero_cost_policy"]["allow_paid_fallback"] = True
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, _, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_PRICING_ERROR


@pytest.mark.parametrize("missing_field", ["terms_reviewed_at", "pricing_verified_at", "reviewer"])
def test_approved_requires_review_metadata(
    tmp_path: Path, base_registry: dict[str, Any], missing_field: str
) -> None:
    gemini = _provider_by_id(base_registry, "gemini")
    gemini["status"] = "approved"
    gemini["terms_reviewed_at"] = "2026-12-13"
    gemini["pricing_verified_at"] = "2026-12-13"
    gemini["reviewer"] = "sec-reviewer"
    gemini[missing_field] = None

    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_APPROVAL_ERROR
    assert any(missing_field in i.message for i in issues)


def test_enabled_requires_approved_status(tmp_path: Path, base_registry: dict[str, Any]) -> None:
    cloudflare = _provider_by_id(base_registry, "cloudflare")
    cloudflare["enabled"] = True
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_APPROVAL_ERROR
    assert any("enabled=true" in i.message for i in issues)


def test_openrouter_requires_free_models_only_marker(
    tmp_path: Path, base_registry: dict[str, Any]
) -> None:
    openrouter = _provider_by_id(base_registry, "openrouter")
    openrouter["free_models_only"] = False
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_APPROVAL_ERROR
    assert any("free_models_only" in i.message for i in issues)

    openrouter["free_models_only"] = True
    openrouter["model_filter"] = None
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_APPROVAL_ERROR
    assert any("model_filter" in i.message for i in issues)


@pytest.mark.parametrize(
    "secret_sample",
    [
        "sk-or-v1-abcdef1234567890",
        "AIzaSyDummySecretValue1234567890",
        "gsk_1234567890abcdef123456",
        "Bearer eyJhbGciOiJIUzI1NiJ9.dummy",
    ],
)
def test_secret_strings_rejected(
    tmp_path: Path, base_registry: dict[str, Any], secret_sample: str
) -> None:
    gemini = _provider_by_id(base_registry, "gemini")
    gemini["notes"] = f"Accidentally pasted credential: {secret_sample}"
    reg_file = _write_temp_registry(tmp_path, base_registry)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_SECRET_ERROR
    assert any(i.category == "secret" for i in issues)


def test_schema_errors_duplicate_and_missing_inventory(
    tmp_path: Path, base_registry: dict[str, Any]
) -> None:
    # Missing required plan provider
    trimmed = copy.deepcopy(base_registry)
    trimmed["providers"] = [p for p in trimmed["providers"] if p["id"] != "cerebras"]
    reg_file = _write_temp_registry(tmp_path, trimmed)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH, require_inventory=True)
    assert code == validate.EXIT_SCHEMA_ERROR
    assert any("cerebras" in i.message for i in issues)

    # Duplicate ID
    dup = copy.deepcopy(base_registry)
    dup["providers"].append(copy.deepcopy(_provider_by_id(dup, "gemini")))
    reg_file = _write_temp_registry(tmp_path, dup)
    code, issues, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_SCHEMA_ERROR
    assert any("Duplicate provider id" in i.message for i in issues)

    # Unexpected extra field
    extra = copy.deepcopy(base_registry)
    _provider_by_id(extra, "groq")["unexpected_field"] = "nope"
    reg_file = _write_temp_registry(tmp_path, extra)
    code, _, _ = validate.validate_registry(reg_file, SCHEMA_PATH)
    assert code == validate.EXIT_SCHEMA_ERROR


def test_io_and_parse_errors(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.yaml"
    code, _, _ = validate.validate_registry(missing, SCHEMA_PATH)
    assert code == validate.EXIT_IO_OR_PARSE

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("version: '1.0'\n\tproviders: []\n", encoding="utf-8")
    code, _, _ = validate.validate_registry(bad_yaml, SCHEMA_PATH)
    assert code == validate.EXIT_IO_OR_PARSE


def test_verify_dry_run_prints_all_providers(capsys: pytest.CaptureFixture[str]) -> None:
    rc = verify.main(["--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "OFFLINE DRY-RUN" in out
    for pid in validate.REQUIRED_PLAN_PROVIDERS:
        assert f"[{pid}]" in out
    assert "OPENROUTER_API_KEY" in out
    assert "CLOUDFLARE_API_TOKEN" in out


def test_verify_live_refuses_without_env_and_stubs_with_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ALLOW_LIVE_PROVIDER_PROBES", raising=False)
    rc = verify.main(["--live", "--provider", "gemini"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "ALLOW_LIVE_PROVIDER_PROBES=1" in err

    monkeypatch.setenv("ALLOW_LIVE_PROVIDER_PROBES", "1")
    with pytest.raises(NotImplementedError):
        verify.main(["--live", "--provider", "gemini"])


def test_export_catalog_deterministic_and_no_timestamps(
    tmp_path: Path, base_registry: dict[str, Any]
) -> None:
    out_a = tmp_path / "catalog_a.json"
    out_b = tmp_path / "catalog_b.json"

    rc_a = export_catalog.main(
        ["--registry", str(REGISTRY_PATH), "--schema", str(SCHEMA_PATH), "--output", str(out_a)]
    )
    assert rc_a == 0
    bytes_a = out_a.read_bytes()

    # Reverse provider order, models, and task_profiles in a copy and export again
    reordered = copy.deepcopy(base_registry)
    reordered["providers"].reverse()
    for prov in reordered["providers"]:
        if isinstance(prov.get("models"), list):
            prov["models"].reverse()
        if isinstance(prov.get("capabilities", {}).get("task_profiles"), list):
            prov["capabilities"]["task_profiles"].reverse()

    reg_b = _write_temp_registry(tmp_path, reordered)
    rc_b = export_catalog.main(
        ["--registry", str(reg_b), "--schema", str(SCHEMA_PATH), "--output", str(out_b)]
    )
    assert rc_b == 0
    bytes_b = out_b.read_bytes()
    assert bytes_a == bytes_b

    # Shipped catalog.json matches deterministic export byte-for-byte
    shipped_catalog = PROVIDERS_DIR / "catalog.json"
    assert shipped_catalog.exists()
    assert shipped_catalog.read_bytes() == bytes_a

    catalog = json.loads(bytes_a.decode("utf-8"))
    for forbidden_ts in ("updated_at", "generated_at", "terms_reviewed_at", "pricing_verified_at"):
        assert forbidden_ts not in catalog
        for prov in catalog["providers"]:
            assert forbidden_ts not in prov

    ids = [p["id"] for p in catalog["providers"]]
    assert ids == sorted(ids)
    expected_keys = {
        "id",
        "status",
        "access_type",
        "base_url",
        "models",
        "capabilities",
        "free_quota",
    }
    for prov in catalog["providers"]:
        assert set(prov.keys()) == expected_keys
        if prov["id"] == "ollama_local":
            assert prov["status"] == "approved"
            assert prov["base_url"] == "http://127.0.0.1:11434"
            assert prov["models"] == ["local-code", "local-small"]
        else:
            assert prov["models"] == []


def test_export_catalog_fail_closed_on_validation_error(
    tmp_path: Path, base_registry: dict[str, Any]
) -> None:
    # Case 1: Missing output stays absent on validation failure
    invalid_price = copy.deepcopy(base_registry)
    _provider_by_id(invalid_price, "gemini")["pricing"]["input_per_1m_tokens"] = None
    bad_reg = _write_temp_registry(tmp_path, invalid_price)
    missing_out = tmp_path / "should_not_exist.json"

    rc = export_catalog.main(
        ["--registry", str(bad_reg), "--schema", str(SCHEMA_PATH), "--output", str(missing_out)]
    )
    assert rc == validate.EXIT_PRICING_ERROR
    assert not missing_out.exists()

    # Case 2: Existing valid catalog is untouched on validation failure
    existing_out = tmp_path / "existing_catalog.json"
    assert export_catalog.main(
        ["--registry", str(REGISTRY_PATH), "--schema", str(SCHEMA_PATH), "--output", str(existing_out)]
    ) == 0
    original_bytes = existing_out.read_bytes()

    unapproved_enabled = copy.deepcopy(base_registry)
    _provider_by_id(unapproved_enabled, "groq")["enabled"] = True
    bad_reg2 = _write_temp_registry(tmp_path, unapproved_enabled)
    rc2 = export_catalog.main(
        ["--registry", str(bad_reg2), "--schema", str(SCHEMA_PATH), "--output", str(existing_out)]
    )
    assert rc2 == validate.EXIT_APPROVAL_ERROR
    assert existing_out.read_bytes() == original_bytes


def test_validate_and_verify_are_stdlib_only_and_network_free() -> None:
    stdlib_modules = sys.stdlib_module_names
    forbidden_network = {"urllib", "http", "socket", "requests", "httpx", "aiohttp", "ssl"}

    for script in (
        PROVIDERS_DIR / "validate.py",
        PROVIDERS_DIR / "verify.py",
        PROVIDERS_DIR / "export_catalog.py",
    ):
        tree = ast.parse(script.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        local_siblings = {"validate", "verify"}
        non_stdlib = imported - stdlib_modules - local_siblings
        assert not non_stdlib, f"{script.name} imports non-stdlib modules: {non_stdlib}"
        assert not (imported & forbidden_network), f"{script.name} imports network modules: {imported & forbidden_network}"
