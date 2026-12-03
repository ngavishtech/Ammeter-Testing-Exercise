"""Wire protocol between client and emulators, over real sockets (regressions for Phase 1 fixes)."""
import socket
import threading
import time

import pytest

from Ammeters.client import (AmmeterConnectionError, AmmeterProtocolError,
                             request_current_from_ammeter)
from Ammeters.Entes_Ammeter import EntesAmmeter
from Ammeters.Greenlee_Ammeter import GreenleeAmmeter

FEATURE = "Emulator infrastructure"


def start(cls, port=0, **kwargs):
    emulator = cls(port, **kwargs)
    threading.Thread(target=emulator.start_server, daemon=True).start()
    emulator.wait_until_ready(5)
    return emulator


@pytest.fixture
def entes():
    emulator = start(EntesAmmeter, connection_timeout=1.0)
    yield emulator
    emulator.stop()


def fake_server(replies):
    """A server that answers each connection with the next scripted reply."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def run():
        for reply in replies:
            conn, _ = server.accept()
            with conn:
                conn.recv(1024)
                conn.sendall(reply)
        server.close()

    threading.Thread(target=run, daemon=True).start()
    return server.getsockname()[1]


@pytest.mark.smoke
@pytest.mark.parametrize("name", ["greenlee", "entes", "circutor"])
def test_every_emulator_returns_a_float(emulator_specs, name):
    spec = emulator_specs[name]
    value = request_current_from_ammeter(spec.port, spec.command.encode())
    low, high = spec.expected_range
    assert isinstance(value, float) and low <= value <= high


@pytest.mark.sanity
def test_short_command_from_original_main_is_rejected_immediately(entes):
    """Regressions B1, B8, B15: rejected with ERROR at once, not a silent close or a timeout."""
    started = time.perf_counter()
    with pytest.raises(AmmeterProtocolError, match="rejected command"):
        request_current_from_ammeter(entes.port, b"MEASURE_ENTES")
    assert time.perf_counter() - started < 0.5


def test_server_survives_bad_requests(entes):
    for bad in (b"GARBAGE", b"MEASURE_ENTES", b"x" * 5000):
        with pytest.raises(AmmeterProtocolError):
            request_current_from_ammeter(entes.port, bad)
    assert request_current_from_ammeter(entes.port, b"MEASURE_ENTES -get_data") > 0


def test_command_split_across_tcp_segments_is_accepted(entes):
    """Regression B10."""
    with socket.create_connection(("127.0.0.1", entes.port), timeout=2) as s:
        s.sendall(b"MEASURE_ENTES")
        time.sleep(0.05)
        s.sendall(b" -get_data")
        assert float(s.recv(1024)) > 0


def test_trailing_newline_is_accepted(entes):
    assert request_current_from_ammeter(entes.port, b"MEASURE_ENTES -get_data\r\n") > 0


def test_idle_client_cannot_block_the_server_forever(entes):
    """Regression B9: served after the server's connection timeout (1 s here)."""
    idle = socket.create_connection(("127.0.0.1", entes.port))
    try:
        started = time.perf_counter()
        assert request_current_from_ammeter(entes.port, b"MEASURE_ENTES -get_data", timeout=5) > 0
        assert time.perf_counter() - started < 3
    finally:
        idle.close()


@pytest.mark.parametrize("reply, message", [
    (b"", "Empty response"),
    (b"abc", "Non-numeric"),
    (b"nan", "Non-finite"),
    (b"inf", "Non-finite"),
    (b"ERROR: boom", "rejected command"),
])
def test_invalid_replies_raise_protocol_error(reply, message):
    port = fake_server([reply])
    with pytest.raises(AmmeterProtocolError, match=message):
        request_current_from_ammeter(port, b"X")


def test_nobody_listening_raises_connection_error():
    with pytest.raises(AmmeterConnectionError):
        request_current_from_ammeter(1, b"X", connect_timeout=0.5)


def test_server_that_never_answers_times_out():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    try:
        started = time.perf_counter()
        with pytest.raises(AmmeterConnectionError, match="timed out"):
            request_current_from_ammeter(server.getsockname()[1], b"X", timeout=0.3)
        assert time.perf_counter() - started < 2
    finally:
        server.close()


def test_port_in_use_is_reported_not_hidden(entes):
    """Regression B11: bind failures surface through wait_until_ready()."""
    with pytest.raises(OSError):
        start(GreenleeAmmeter, entes.port)


def test_stop_and_restart_on_same_port():
    first = start(EntesAmmeter)
    port = first.port
    first.stop()
    time.sleep(0.7)                       # > accept poll interval
    second = start(EntesAmmeter, port)
    try:
        assert request_current_from_ammeter(port, b"MEASURE_ENTES -get_data") > 0
    finally:
        second.stop()


def test_request_latency_has_no_timer_tick_penalty(entes):
    """Regression B14: a connect timeout added ~15 ms per request on Windows."""
    latencies = []
    for _ in range(50):
        started = time.perf_counter()
        request_current_from_ammeter(entes.port, b"MEASURE_ENTES -get_data")
        latencies.append(time.perf_counter() - started)
    assert sorted(latencies)[len(latencies) // 2] < 0.010
