"""Fault-injecting proxy against a live emulator: every fault type, outage, reproducibility (BON-1)."""
import threading
import time

import pytest

from Ammeters.client import AmmeterConnectionError, AmmeterProtocolError, request_current_from_ammeter
from src.emulation.faults import FaultProfile, FaultProxy

FEATURE = "Error simulation"
COMMAND = b"MEASURE_ENTES -get_data"


def read(proxy, timeout=0.3):
    return request_current_from_ammeter(proxy.port, COMMAND, timeout=timeout)


@pytest.mark.smoke
def test_without_faults_the_proxy_is_transparent(emulator_specs):
    with FaultProxy(emulator_specs["entes"], FaultProfile()) as proxy:
        assert 5 <= read(proxy) <= 200
        assert proxy.spec.port == proxy.port and proxy.spec.command == emulator_specs["entes"].command


@pytest.mark.sanity
@pytest.mark.parametrize("fault, error, message", [
    ("timeout", AmmeterConnectionError, "timed out"),
    ("reset", AmmeterConnectionError, None),
    ("drop", AmmeterProtocolError, "Empty response"),
    ("error", AmmeterProtocolError, "rejected command"),
    ("garbage", AmmeterProtocolError, "Non-numeric"),
    ("nan", AmmeterProtocolError, "Non-finite"),
])
def test_each_fault_is_classified_by_the_client(emulator_specs, fault, error, message):
    profile = FaultProfile(**{f"{fault}_rate": 1.0, "hold_s": 1})
    with FaultProxy(emulator_specs["entes"], profile) as proxy:
        with pytest.raises(error, match=message):
            read(proxy)
        assert proxy.injected[fault] == 1


def test_error_messages_stay_ascii_for_garbled_replies(emulator_specs):
    """Regression B18: garbled bytes used to reach error messages as non-ASCII text."""
    with FaultProxy(emulator_specs["entes"], FaultProfile(garbage_rate=1.0)) as proxy:
        with pytest.raises(AmmeterProtocolError) as info:
            read(proxy)
    str(info.value).encode("ascii")


def test_spike_multiplies_the_real_reading(emulator_specs):
    with FaultProxy(emulator_specs["entes"], FaultProfile(spike_rate=1.0, spike_factor=1000)) as proxy:
        assert read(proxy) >= 5 * 1000


def test_delay_adds_latency(emulator_specs):
    with FaultProxy(emulator_specs["entes"], FaultProfile(delay_ms=50)) as proxy:
        started = time.perf_counter()
        read(proxy, timeout=2)
        assert time.perf_counter() - started >= 0.05


def test_outage_window_affects_exactly_those_requests(emulator_specs):
    with FaultProxy(emulator_specs["entes"], FaultProfile(outage_after=2, outage_length=3)) as proxy:
        outcome = []
        for _ in range(7):
            try:
                read(proxy)
                outcome.append("ok")
            except AmmeterConnectionError:
                outcome.append("X")
    assert outcome == ["ok", "ok", "X", "X", "X", "ok", "ok"]


def test_same_seed_gives_the_same_fault_sequence(emulator_specs):
    profile = FaultProfile(drop_rate=0.3, error_rate=0.2)
    sequences = []
    for _ in range(2):
        with FaultProxy(emulator_specs["entes"], profile, seed=11) as proxy:
            sequence = []
            for _ in range(30):
                try:
                    read(proxy)
                    sequence.append("ok")
                except AmmeterProtocolError as exc:
                    sequence.append(str(exc).split(":")[0][:12])
            sequences.append(sequence)
    assert sequences[0] == sequences[1]


def test_rates_are_respected_and_counts_match_what_the_client_saw(emulator_specs):
    with FaultProxy(emulator_specs["entes"], FaultProfile(drop_rate=0.2, garbage_rate=0.1), seed=5) as proxy:
        failures = 0
        for _ in range(400):
            try:
                read(proxy)
            except AmmeterProtocolError:
                failures += 1
    assert failures == proxy.injected["drop"] + proxy.injected["garbage"]
    assert 0.2 <= failures / 400 <= 0.4


def test_a_held_connection_does_not_block_other_requests(emulator_specs):
    profile = FaultProfile(outage_after=None)
    with FaultProxy(emulator_specs["entes"], FaultProfile(timeout_rate=1.0, hold_s=3)) as held, \
            FaultProxy(emulator_specs["entes"], profile) as clean:
        blocker = threading.Thread(target=lambda: pytest.raises(AmmeterConnectionError, read, held, 0.5))
        blocker.start()
        time.sleep(0.05)
        started = time.perf_counter()
        assert read(clean) > 0
        assert time.perf_counter() - started < 0.5
        blocker.join()
