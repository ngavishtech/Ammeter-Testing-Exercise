"""CI hygiene guard: finds every remote action in a workflow (no network needed)."""
import importlib.util

from tests.conftest import PROJECT_ROOT

FEATURE = "CI hygiene"

_spec = importlib.util.spec_from_file_location(
    "check_action_runtimes", PROJECT_ROOT / ".github" / "scripts" / "check_action_runtimes.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

WORKFLOW = """
jobs:
  a:
    steps:
      - uses: actions/checkout@v7
      - name: x
        uses: actions/upload-artifact@v7
      - uses: github/codeql-action/init@v3
      - uses: ./local-action
      - uses: docker://alpine:3
      - uses: actions/checkout@v7
"""


def test_finds_remote_actions_with_subpaths_and_skips_local_and_docker():
    assert check.actions_in(WORKFLOW) == [
        ("actions/checkout", "", "v7"),
        ("actions/upload-artifact", "", "v7"),
        ("github/codeql-action", "init", "v3"),
    ]


def test_runtime_line_is_parsed_with_or_without_quotes():
    assert check.USING.search("runs:\n  using: 'node24'\n  main: x.js").group(1) == "node24"
    assert check.USING.search("runs:\n  using: node20\n").group(1) == "node20"


def test_project_workflow_has_actions_to_check():
    text = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ("actions/upload-artifact", "", "v7") in check.actions_in(text)
