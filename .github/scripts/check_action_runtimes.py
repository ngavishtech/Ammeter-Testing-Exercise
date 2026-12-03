"""Fail when a workflow uses a GitHub Action that runs on a deprecated Node.js runtime.

GitHub only *warns* when an action targets a deprecated runtime (e.g. node20); this check turns
that into a failure so runs stay clean. Standard library only.

Usage: python .github/scripts/check_action_runtimes.py [.github/workflows/*.yml ...]
"""
from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

ALLOWED_NODE = {"node24"}
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([\w.-]+/[\w.-]+)(/[\w./-]+)?@([\w.-]+)\s*$")
USING = re.compile(r"^\s*using:\s*['\"]?([\w-]+)['\"]?\s*$", re.MULTILINE)


def actions_in(workflow_text: str) -> List[Tuple[str, str, str]]:
    """(repo, subpath, ref) for every remote action; local (./) and docker:// refs are skipped."""
    found = []
    for line in workflow_text.splitlines():
        match = USES.match(line)
        if match:
            found.append((match.group(1), (match.group(2) or "").strip("/"), match.group(3)))
    return sorted(set(found))


def runtime_of(repo: str, subpath: str, ref: str) -> Optional[str]:
    for name in ("action.yml", "action.yaml"):
        path = f"{subpath}/{name}" if subpath else name
        url = f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                match = USING.search(response.read().decode("utf-8", "replace"))
                return match.group(1) if match else None
        except OSError:
            continue
    return None


def main(paths: Iterable[str]) -> int:
    files = [Path(p) for p in paths] or sorted(Path(".github/workflows").glob("*.y*ml"))
    problems = []
    for workflow in files:
        for repo, subpath, ref in actions_in(workflow.read_text(encoding="utf-8")):
            name = f"{repo}{'/' + subpath if subpath else ''}@{ref}"
            runtime = runtime_of(repo, subpath, ref)
            if runtime is None:
                problems.append(f"{workflow}: {name}: action.yml not found")
            elif runtime.startswith("node") and runtime not in ALLOWED_NODE:
                problems.append(f"{workflow}: {name} runs on deprecated {runtime}")
            print(f"{name:<40} {runtime}")
    for problem in problems:
        print(f"::error title=Deprecated action runtime::{problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
