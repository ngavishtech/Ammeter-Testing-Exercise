"""Run metadata: where, when, with what and from which code a run was produced (RES-2)."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from src.utils.config import PROJECT_ROOT


def git_commit() -> Optional[str]:
    """Short commit hash of the framework code, or None outside a git checkout."""
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha[:12]
    try:
        out = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=PROJECT_ROOT,
                             capture_output=True, text=True, timeout=5)
        if out.returncode != 0:
            return None
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def config_hash(config: Dict[str, Any]) -> str:
    """Stable fingerprint of the effective configuration: equal hash = comparable runs."""
    canonical = json.dumps(config, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


def environment() -> Dict[str, Any]:
    """Execution environment. Deliberately excludes host and user names (privacy)."""
    env: Dict[str, Any] = {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "git_commit": git_commit(),
    }
    if os.environ.get("GITHUB_ACTIONS") == "true":
        env["ci"] = {
            "provider": "github-actions",
            "repository": os.environ.get("GITHUB_REPOSITORY"),
            "workflow": os.environ.get("GITHUB_WORKFLOW"),
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_number": os.environ.get("GITHUB_RUN_NUMBER"),
            "ref": os.environ.get("GITHUB_REF_NAME"),
            "event": os.environ.get("GITHUB_EVENT_NAME"),
        }
    return env


def relative_to_project(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return Path(path).as_posix()
