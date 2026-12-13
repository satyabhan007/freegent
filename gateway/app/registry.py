"""Provider registry loader from YAML.

Loads provider registry from ../providers/registry.yaml (or override via
FREEGENT_REGISTRY env var). Fail-closed if file is missing or invalid.
"""

import os
import sys
from pathlib import Path
from typing import Dict, Any, Optional
import yaml

from app.schemas import ProviderInfo, ProviderStatus


class RegistryLoadError(Exception):
    """Raised when registry cannot be loaded or is invalid."""


def load_registry() -> Dict[str, ProviderInfo]:
    """Load provider registry from YAML file.
    
    Looks for registry file at:
    1. FREEGENT_REGISTRY env var (if set)
    2. ../providers/registry.yaml relative to gateway directory
    
    Returns:
        Dict mapping provider_id to ProviderInfo
        
    Raises:
        RegistryLoadError: If file is missing or invalid
    """
    registry_path = os.getenv("FREEGENT_REGISTRY")
    
    if registry_path:
        path = Path(registry_path)
    else:
        gateway_dir = Path(__file__).parent.parent
        path = gateway_dir.parent / "providers" / "registry.yaml"
    
    if not path.exists():
        raise RegistryLoadError(
            f"Registry file not found at {path}. "
            f"Set FREEGENT_REGISTRY env var or ensure ../providers/registry.yaml exists."
        )
    
    try:
        with open(path, "r") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise RegistryLoadError(f"Invalid YAML in registry file {path}: {e}")
    except Exception as e:
        raise RegistryLoadError(f"Error reading registry file {path}: {e}")
    
    if not isinstance(data, dict):
        raise RegistryLoadError(f"Registry file {path} must contain a YAML dict")
    
    if "providers" not in data:
        raise RegistryLoadError(f"Registry file {path} missing 'providers' key")
    
    providers = data["providers"]
    if not isinstance(providers, list):
        raise RegistryLoadError(f"Registry 'providers' must be a list")
    
    registry: Dict[str, ProviderInfo] = {}
    
    for provider_data in providers:
        if not isinstance(provider_data, dict):
            raise RegistryLoadError(f"Provider entry must be a dict")
        
        provider_id = provider_data.get("id")
        if not provider_id or not isinstance(provider_id, str):
            raise RegistryLoadError(f"Provider entry missing 'id' field")
        
        try:
            status = ProviderStatus(provider_data.get("status", "draft"))
        except ValueError:
            raise RegistryLoadError(
                f"Provider {provider_id} has invalid status: {provider_data.get('status')}"
            )
        
        free_quota = provider_data.get("free_quota", {})
        dimensions = free_quota.get("dimensions", {}) if isinstance(free_quota, dict) else {}
        
        registry[provider_id] = ProviderInfo(
            id=provider_id,
            access_type=provider_data.get("access_type", "unknown"),
            status=status,
            terms_reviewed_at=provider_data.get("terms_reviewed_at"),
            pricing_verified_at=provider_data.get("pricing_verified_at"),
            free_quota=dimensions if dimensions else None,
            reset_tz=provider_data.get("reset_tz"),
            data_retention=provider_data.get("data_retention", {}).get("policy") if isinstance(provider_data.get("data_retention"), dict) else provider_data.get("data_retention"),
            capabilities=provider_data.get("capabilities")
        )
    
    if not registry:
        raise RegistryLoadError(f"Registry file {path} contains no valid providers")
    
    return registry


def try_load_registry() -> Optional[Dict[str, ProviderInfo]]:
    """Try to load registry, return None on failure (non-fatal)."""
    try:
        return load_registry()
    except RegistryLoadError:
        return None
