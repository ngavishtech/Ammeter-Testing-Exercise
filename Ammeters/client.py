"""Client side of the ammeter emulator protocol.

Protocol: one TCP connection per measurement. The client sends the device command and half-closes
its side of the connection (end of request); the server replies with the measured current as UTF-8 text (for example ``b"12.345"``) and closes the
connection. An unknown command is answered with ``b"ERROR: ..."``.
"""
import math
import socket
from typing import Optional

DEFAULT_HOST = "127.0.0.1"
DEFAULT_TIMEOUT_SECONDS = 2.0


class AmmeterError(Exception):
    """Base class for every error raised while talking to an ammeter."""


class AmmeterConnectionError(AmmeterError):
    """The ammeter could not be reached, or the connection broke or timed out."""


class AmmeterProtocolError(AmmeterError):
    """The ammeter answered, but the answer is not a valid measurement."""


def request_current_from_ammeter(port: int, command: bytes, host: str = DEFAULT_HOST,
                                 timeout: float = DEFAULT_TIMEOUT_SECONDS,
                                 connect_timeout: Optional[float] = None) -> float:
    """Request one current measurement and return it in amperes.

    :param timeout: max seconds to wait while sending the command and receiving the reply.
    :param connect_timeout: max seconds for the TCP connect. ``None`` (default) uses a blocking
        connect, which takes about 0.3 ms on loopback. A connect timeout makes Python use a
        non-blocking connect plus ``select()``, which on Windows adds about 15 ms (one timer tick)
        to every request and would cap the sampling rate at about 60 Hz. Set it for remote devices,
        where an unreachable host could otherwise block for the OS default (around 20 s).
    :raises AmmeterConnectionError: refused, reset, or no answer within ``timeout`` seconds.
    :raises AmmeterProtocolError: empty, rejected (``ERROR``), non-numeric or non-finite reply.
    """
    try:
        with socket.create_connection((host, port), timeout=connect_timeout) as s:
            s.settimeout(timeout)
            s.sendall(command)
            # Half-close: tells the server the command is complete, so a command that is a
            # prefix of a valid one (e.g. b"MEASURE_ENTES") is rejected at once, not after a timeout.
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while chunk := s.recv(1024):            # the server closes after replying -> read to EOF
                chunks.append(chunk)
    except OSError as exc:                          # includes socket.timeout / ConnectionRefusedError
        raise AmmeterConnectionError(f"{host}:{port} - {exc}") from exc

    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not raw:
        raise AmmeterProtocolError(f"Empty response from {host}:{port} for command {command!r}")
    if raw.startswith("ERROR"):
        raise AmmeterProtocolError(f"{host}:{port} rejected command {command!r}: {ascii(raw)}")
    try:
        value = float(raw)
    except ValueError as exc:
        raise AmmeterProtocolError(f"Non-numeric response from {host}:{port}: {ascii(raw)}") from exc
    if not math.isfinite(value):
        raise AmmeterProtocolError(f"Non-finite value from {host}:{port}: {ascii(raw)}")
    return value
