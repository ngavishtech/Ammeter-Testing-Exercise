"""Test doubles and reporting helpers shared by the test suite."""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, List, Optional, Union

from Ammeters.client import AmmeterConnectionError, AmmeterProtocolError
from src.core.models import AmmeterSpec
from src.devices.ammeter import Ammeter

try:  # Allure is optional: tests run the same without it.
    import allure
except ImportError:  # pragma: no cover
    allure = None


class FakeClock:
    """Deterministic clock: sleeping advances time instantly."""

    def __init__(self, start: float = 1000.0):
        self.t = start
        self.sleeps: List[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += max(0.0, seconds)

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeAmmeter(Ammeter):
    """Returns scripted readings. An exception instance in the script (including KeyboardInterrupt) is raised instead.

    ``cost_s`` advances the fake clock on every read, to simulate request latency.
    """

    def __init__(self, script: Iterable[Union[float, BaseException]], clock: Optional[FakeClock] = None,
                 cost_s: float = 0.0, name: str = "fake", expected_range=None):
        super().__init__(AmmeterSpec(name=name, host="127.0.0.1", port=0, command="X",
                                     expected_range=expected_range))
        self._script = list(script)
        self._clock = clock
        self._cost_s = cost_s
        self.calls = 0

    def read(self) -> float:
        item = self._script[self.calls % len(self._script)]
        self.calls += 1
        if self._clock is not None:
            self._clock.advance(self._cost_s)
        if isinstance(item, BaseException):
            raise item
        return item


def connection_error(msg: str = "refused") -> AmmeterConnectionError:
    return AmmeterConnectionError(msg)


def protocol_error(msg: str = "garbage") -> AmmeterProtocolError:
    return AmmeterProtocolError(msg)


# ----------------------------------------------------------------------------- Allure helpers
def attach_json(name: str, data) -> None:
    if allure:
        allure.attach(json.dumps(data, indent=2, default=str), name=name,
                      attachment_type=allure.attachment_type.JSON)


def attach_text(name: str, text: str) -> None:
    if allure:
        allure.attach(text, name=name, attachment_type=allure.attachment_type.TEXT)


def attach_file(path: Path, name: Optional[str] = None) -> None:
    if allure and Path(path).exists():
        kind = {".csv": allure.attachment_type.CSV, ".json": allure.attachment_type.JSON,
                ".png": allure.attachment_type.PNG}.get(Path(path).suffix, allure.attachment_type.TEXT)
        allure.attach.file(str(path), name=name or Path(path).name, attachment_type=kind)


@contextmanager
def step(title: str):
    if allure:
        with allure.step(title):
            yield
    else:
        yield
