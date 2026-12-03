"""Builds the device contract (``AmmeterSpec`` per ammeter) from the configuration."""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from src.core.models import AmmeterSpec
from src.utils.config import ConfigError


def load_ammeter_specs(config: dict) -> Dict[str, AmmeterSpec]:
    raw = config.get("ammeters")
    if not raw or not isinstance(raw, dict):
        raise ConfigError("No ammeters defined under 'ammeters' in the config")
    specs = {name: AmmeterSpec.from_config(name, value) for name, value in raw.items()}
    fixed_ports = [s.port for s in specs.values() if s.port != 0]   # 0 = "let the OS choose"
    duplicates = sorted({p for p in fixed_ports if fixed_ports.count(p) > 1})
    if duplicates:
        raise ConfigError(f"Duplicate ammeter port(s): {', '.join(map(str, duplicates))}")
    return specs


def select_ammeters(specs: Dict[str, AmmeterSpec], names: Optional[Iterable[str]]) -> List[str]:
    """Resolve a user selection (None or 'all' means every configured ammeter)."""
    if names is None:
        return list(specs)
    selected = list(names)
    if not selected or "all" in selected:
        return list(specs)
    unknown = [n for n in selected if n not in specs]
    if unknown:
        raise ConfigError(f"Unknown ammeter(s): {', '.join(unknown)} (configured: {', '.join(specs)})")
    return selected
