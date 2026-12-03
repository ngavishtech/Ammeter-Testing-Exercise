"""Device contract: AmmeterSpec validation and registry (API-1, BON-3, EVA-3)."""
import pytest

from src.core.models import AmmeterSpec
from src.devices.registry import load_ammeter_specs, select_ammeters
from src.utils.config import ConfigError

FEATURE = "Unified measurement API"

VALID = {"host": "127.0.0.1", "port": 5000, "command": "CMD", "expected_range": [0.1, 10]}


@pytest.mark.smoke
def test_project_config_defines_three_ammeters_matching_readme(project_config):
    specs = load_ammeter_specs(project_config)
    assert {n: (s.port, s.command) for n, s in specs.items()} == {
        "greenlee": (5000, "MEASURE_GREENLEE -get_measurement"),
        "entes": (5001, "MEASURE_ENTES -get_data"),
        "circutor": (5002, "MEASURE_CIRCUTOR -get_measurement"),
    }


def test_spec_from_config_parses_all_fields():
    spec = AmmeterSpec.from_config("x", {**VALID, "unit": "mA", "method": "m"})
    assert spec == AmmeterSpec("x", "127.0.0.1", 5000, "CMD", "mA", (0.1, 10.0), "m")


def test_spec_defaults_host_and_unit():
    spec = AmmeterSpec.from_config("x", {"port": 1, "command": "C"})
    assert (spec.host, spec.unit, spec.expected_range) == ("127.0.0.1", "A", None)


@pytest.mark.parametrize("raw, message", [
    ("not a dict", "expected a mapping"),
    ({"command": "C"}, "missing required key(s): port"),
    ({"port": 1}, "missing required key(s): command"),
    ({"port": 70000, "command": "C"}, "port must be an integer"),
    ({"port": "5000", "command": "C"}, "port must be an integer"),
    ({"port": True, "command": "C"}, "port must be an integer"),
    ({"port": 1, "command": "  "}, "command must be a non-empty string"),
    ({"port": 1, "command": "C", "expected_range": [5, 1]}, "min < max"),
    ({"port": 1, "command": "C", "expected_range": [1]}, "min < max"),
])
def test_invalid_spec_is_rejected_with_clear_message(raw, message):
    with pytest.raises(ConfigError, match=message.replace("(", r"\(").replace(")", r"\)")):
        AmmeterSpec.from_config("x", raw)


def test_duplicate_ports_are_rejected():
    with pytest.raises(ConfigError, match="Duplicate ammeter port"):
        load_ammeter_specs({"ammeters": {"a": VALID, "b": VALID}})


def test_port_zero_may_repeat():
    zero = {**VALID, "port": 0}
    assert len(load_ammeter_specs({"ammeters": {"a": zero, "b": zero}})) == 2


@pytest.mark.parametrize("config", [{}, {"ammeters": None}, {"ammeters": []}])
def test_missing_ammeters_section_is_rejected(config):
    with pytest.raises(ConfigError, match="No ammeters defined"):
        load_ammeter_specs(config)


def test_adding_a_fourth_device_needs_only_configuration():
    """Extensibility (EVA-2/EVA-5): a new device type is a config entry, not a code change."""
    config = {"ammeters": {"greenlee": VALID, "fluke": {**VALID, "port": 5009, "command": "FLUKE"}}}
    assert list(load_ammeter_specs(config)) == ["greenlee", "fluke"]


@pytest.mark.parametrize("selection, expected", [
    (None, ["a", "b"]), (["all"], ["a", "b"]), ([], ["a", "b"]), (["b"], ["b"]),
])
def test_select_ammeters(selection, expected):
    specs = {"a": None, "b": None}
    assert select_ammeters(specs, selection) == expected


def test_select_unknown_ammeter_is_rejected():
    with pytest.raises(ConfigError, match="Unknown ammeter"):
        select_ammeters({"a": None}, ["zzz"])
