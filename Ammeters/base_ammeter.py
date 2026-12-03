import logging
import random
import socket
import sys
import threading
from abc import ABC, abstractmethod
from typing import Optional

NotImplementedErrorMsg = "Subclasses must implement this property."

DEFAULT_HOST = "127.0.0.1"          # explicit IPv4 loopback: no name resolution, no IPv6 surprises
RECV_BUFFER_SIZE = 1024
MAX_COMMAND_SIZE = 4096             # guard against a client streaming garbage forever
MAX_DRAIN_SIZE = 65536              # max unread bytes discarded on close (see _close_gracefully)
ACCEPT_POLL_SECONDS = 0.5           # how often the accept loop checks the stop flag
ERROR_RESPONSE = b"ERROR: unknown command"


class AmmeterEmulatorBase(ABC):
    """Base class for all ammeter emulators.

    Protocol (unchanged from the original): one TCP connection per measurement. The client sends
    the device command; the server replies with the measured current as UTF-8 text and closes the
    connection.

    Hardening compared to the original implementation (see DOCUMENTATION.md, section 4):
      * per-instance random generator (optionally seeded) instead of re-seeding the global one
      * unknown commands get an explicit ``ERROR`` reply instead of a silent close
      * per-connection timeout, so an idle client cannot block the server forever
      * commands split across TCP segments / trailing whitespace are handled
      * an exception while serving one client is logged and does not kill the server thread
      * bind errors are captured and exposed (``startup_error``) instead of dying silently
      * readiness (``wait_until_ready``) and graceful shutdown (``stop``) support
    """

    def __init__(self, port: int, host: str = DEFAULT_HOST, seed: Optional[int] = None,
                 connection_timeout: float = 2.0):
        self.port = port
        self.host = host
        self.connection_timeout = connection_timeout
        # Independent generator per emulator. seed=None -> seeded from OS entropy.
        self.rng = random.Random(seed)
        self.log = logging.getLogger(f"Ammeters.{self.__class__.__name__}")
        self.startup_error: Optional[OSError] = None
        self._ready = threading.Event()
        self._stop = threading.Event()

    # ------------------------------------------------------------------ lifecycle
    def start_server(self):
        """
        Starts the server to listen for client requests.
        The server runs until ``stop()`` is called, handling one client request at a time.
        """
        try:
            server = self._create_server_socket()
        except OSError as exc:
            self.startup_error = exc
            self.log.error("Cannot listen on %s:%s - %s", self.host, self.port, exc)
            self._ready.set()                       # release waiters; they check startup_error
            return

        with server:
            server.listen()
            server.settimeout(ACCEPT_POLL_SECONDS)
            self.port = server.getsockname()[1]     # resolves the real port when port=0 was requested
            self.log.info("%s is running on %s:%s", self.__class__.__name__, self.host, self.port)
            self._ready.set()
            while not self._stop.is_set():
                try:
                    conn, addr = server.accept()
                except socket.timeout:
                    continue
                self._handle_connection(conn, addr)
        self.log.info("%s on port %s stopped", self.__class__.__name__, self.port)

    def wait_until_ready(self, timeout: float = 5.0) -> None:
        """Block until the server is listening. Raises if it failed to start or timed out."""
        if not self._ready.wait(timeout):
            raise TimeoutError(f"{self.__class__.__name__} did not start within {timeout}s")
        if self.startup_error is not None:
            raise self.startup_error

    def stop(self) -> None:
        """Ask the server loop to exit (takes effect within ACCEPT_POLL_SECONDS)."""
        self._stop.set()

    # ------------------------------------------------------------------ internals
    def _create_server_socket(self) -> socket.socket:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                # On Windows SO_REUSEADDR would allow another process to hijack the port.
                exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
                if exclusive is not None:
                    server.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            else:
                # On POSIX this allows an immediate restart while the old socket is in TIME_WAIT.
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self.host, self.port))
        except OSError:
            server.close()
            raise
        return server

    def _handle_connection(self, conn: socket.socket, addr) -> None:
        with conn:
            conn.settimeout(self.connection_timeout)
            try:
                command = self._receive_command(conn)
                if command == self.get_current_command:
                    # Call the specific measure_current() method defined in subclasses
                    current = self.measure_current()
                    conn.sendall(str(current).encode("utf-8"))
                elif command:
                    shown = command if len(command) <= 80 else command[:80] + b"..."
                    self.log.warning("Unknown command %r (%d bytes) from %s", shown, len(command), addr)
                    conn.sendall(ERROR_RESPONSE)
                else:
                    # Connected and closed without a command (e.g. a readiness probe).
                    self.log.debug("Empty request from %s", addr)
                self._close_gracefully(conn)
            except socket.timeout:
                self.log.warning("Client %s timed out after %ss", addr, self.connection_timeout)
            except Exception:  # never let one bad request kill the server thread
                self.log.exception("Error while serving %s", addr)

    @staticmethod
    def _close_gracefully(conn: socket.socket) -> None:
        """Half-close, then drain unread request bytes (bounded).

        Closing a socket that still has unread input makes TCP send a reset, and the client
        would see "connection reset" instead of the reply (e.g. for an oversized command).
        """
        try:
            conn.shutdown(socket.SHUT_WR)
            drained = 0
            while drained < MAX_DRAIN_SIZE:
                chunk = conn.recv(RECV_BUFFER_SIZE)
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass  # the client may already be gone - nothing left to protect

    def _receive_command(self, conn: socket.socket) -> bytes:
        """Read until the full command arrived, the client closed, or it can no longer match."""
        expected = self.get_current_command
        buffer = b""
        while True:
            chunk = conn.recv(RECV_BUFFER_SIZE)
            if not chunk:
                return buffer.strip()
            buffer += chunk
            candidate = buffer.strip()
            if (candidate == expected or not expected.startswith(candidate)
                    or len(buffer) > MAX_COMMAND_SIZE):
                return candidate

    # ------------------------------------------------------------------ device specifics
    @property
    @abstractmethod
    def get_current_command(self) -> bytes:
        """
        This property must be implemented by each subclass to provide the specific
        command to get the current measurement.
        """
        raise NotImplementedError(NotImplementedErrorMsg)

    @abstractmethod
    def measure_current(self) -> float:
        """
        This method must be implemented by each subclass to provide the specific
        logic for current measurement.
        """
        raise NotImplementedError(NotImplementedErrorMsg)
