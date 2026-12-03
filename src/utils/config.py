from pathlib import Path
from typing import Dict, Union

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(Exception):
    """The configuration file is missing, unreadable or invalid."""


def load_config(config_path: Union[str, Path]) -> Dict:
    """
    Load the YAML configuration file.

    Relative paths are tried against the current working directory first and then against the
    project root, so scripts work no matter which directory they are started from.
    """
    path = Path(config_path)
    if not path.is_absolute() and not path.exists():
        path = PROJECT_ROOT / path
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Config file {path} is empty or not a mapping")
    return data


def deep_merge(base: Dict, override: Dict) -> Dict:
    """Return ``base`` updated recursively with ``override`` (neither input is modified).

    A ``None`` in ``override`` replaces the base value: it means "explicitly unset".
    """
    merged = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
