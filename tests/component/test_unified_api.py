"""Unified measurement API and emulator lifecycle (API-1, EVA-3)."""
import pytest

from Ammeters.client import AmmeterConnectionError, AmmeterProtocolError
from src.core.models import AmmeterSpec
from src.devices.ammeter import Ammeter, SocketAmmeter, build_ammeters
from src.emulation.manager import EmulatorManager
from src.utils.config import ConfigError

FEATURE = "Unified measurement API"


@pytest.mark.smoke
def test_all_ammeter_types_are_used_through_one_interface(emulator_specs, project_config):
    ammeters = build_ammeters(emulator_specs, project_config["client"])
    for name, ammeter in ammeters.items():
        assert isinstance(ammeter, Ammeter)
        low, high = ammeter.spec.expected_range
        assert low <= ammeter.read() <= high, name


def test_build_ammeters_applies_client_settings(emulator_specs):
    ammeters = build_ammeters(emulator_specs, {"timeout_seconds": 1.5, "retries": 3,
                                               "retry_delay_seconds": 0.01})
    entes = ammeters["entes"]
    assert (entes.timeout, entes.retries, entes.retry_delay) == (1.5, 3, 0.01)


def test_connection_errors_are_retried_then_raised(monkeypatch):
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        raise AmmeterConnectionError("refused")

    monkeypatch.setattr("src.devices.ammeter.request_current_from_ammeter", flaky)
    ammeter = SocketAmmeter(AmmeterSpec("x", "127.0.0.1", 1, "C"), retries=2, retry_delay=0)
    with pytest.raises(AmmeterConnectionError):
        ammeter.read()
    assert len(calls) == 3


def test_transient_connection_error_recovers_on_retry(monkeypatch):
    outcomes = [AmmeterConnectionError("reset"), 4.2]

    def flaky(*args, **kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("src.devices.ammeter.request_current_from_ammeter", flaky)
    assert SocketAmmeter(AmmeterSpec("x", "h", 1, "C"), retries=1, retry_delay=0).read() == 4.2


def test_protocol_errors_are_not_retried(monkeypatch):
    calls = []

    def garbage(*args, **kwargs):
        calls.append(1)
        raise AmmeterProtocolError("garbage")

    monkeypatch.setattr("src.devices.ammeter.request_current_from_ammeter", garbage)
    with pytest.raises(AmmeterProtocolError):
        SocketAmmeter(AmmeterSpec("x", "h", 1, "C"), retries=5).read()
    assert len(calls) == 1


def test_manager_resolves_os_assigned_ports():
    specs = {"entes": AmmeterSpec("entes", "127.0.0.1", 0, "MEASURE_ENTES -get_data")}
    with EmulatorManager(specs) as live:
        assert live["entes"].port > 0
        assert SocketAmmeter(live["entes"]).read() > 0


def test_manager_rejects_unknown_device_type():
    with pytest.raises(ConfigError, match="No emulator implementation"):
        EmulatorManager({"fluke": AmmeterSpec("fluke", "127.0.0.1", 0, "X")})


def test_manager_stops_everything_when_one_emulator_cannot_start(emulator_specs):
    busy = emulator_specs["entes"].port
    specs = {"greenlee": AmmeterSpec("greenlee", "127.0.0.1", 0, "G"),
             "entes": AmmeterSpec("entes", "127.0.0.1", busy, "E")}
    manager = EmulatorManager(specs)
    with pytest.raises(OSError):
        manager.start()
    assert all(e._stop.is_set() for e in manager.emulators.values())
