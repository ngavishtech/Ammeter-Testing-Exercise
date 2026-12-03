"""Start the ammeter emulators and request current measurements from each of them.

Usage:
    python main.py                  # one reading per ammeter
    python main.py -n 5             # five readings per ammeter
    python main.py -v               # also log emulator internals (the inputs of each formula)
    python main.py --seed 42        # reproducible readings
    python main.py --config other.yaml

Results go to stdout; logs go to stderr, so the output can be piped or redirected cleanly.
Exit codes: 0 = all readings OK, 1 = at least one reading failed, 2 = configuration error,
3 = an emulator failed to start.

For sampling, statistics and archived test runs use ``run_tests.py``.
"""
import argparse
import logging
import sys
from typing import Dict, List, Optional

from Ammeters.client import AmmeterError
from src.core.models import AmmeterSpec
from src.devices.ammeter import Ammeter, build_ammeters
from src.devices.registry import load_ammeter_specs
from src.emulation.manager import EmulatorManager
from src.utils.config import ConfigError, load_config

EXIT_OK, EXIT_READING_FAILED, EXIT_CONFIG_ERROR, EXIT_STARTUP_ERROR = 0, 1, 2, 3
LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"


def collect_measurements(ammeters: Dict[str, Ammeter], count: int) -> Dict[str, List[Optional[float]]]:
    """Request ``count`` readings from every ammeter. Failed readings are recorded as None."""
    results: Dict[str, List[Optional[float]]] = {}
    for name, ammeter in ammeters.items():
        readings: List[Optional[float]] = []
        for _ in range(count):
            try:
                readings.append(ammeter.read())
            except AmmeterError as exc:
                logging.getLogger("main").error("%s: %s", name, exc)
                readings.append(None)
        results[name] = readings
    return results


def print_results(specs: Dict[str, AmmeterSpec], results: Dict[str, List[Optional[float]]]) -> None:
    print(f"{'Ammeter':<10} {'Port':>5}  {'Command':<36} {'#':>3}  {'Current [A]':>14}")
    print("-" * 74)
    for name, readings in results.items():
        spec = specs[name]
        for i, value in enumerate(readings, start=1):
            shown = f"{value:14.6f}" if value is not None else f"{'FAILED':>14}"
            print(f"{name:<10} {spec.port:>5}  {spec.command:<36} {i:>3}  {shown}")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start the ammeter emulators and read currents.")
    parser.add_argument("--config", default="config/config.yaml", help="path to the YAML config")
    parser.add_argument("-n", "--count", type=int, default=1, help="readings per ammeter (default 1)")
    parser.add_argument("--seed", type=int, default=None, help="seed for reproducible readings")
    parser.add_argument("-v", "--verbose", action="store_true", help="log emulator internals")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be >= 1")
    return args


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):           # never crash on non-UTF-8 consoles
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        stream=sys.stderr, format=LOG_FORMAT)
    log = logging.getLogger("main")

    try:
        config = load_config(args.config)
        specs = load_ammeter_specs(config)
        manager = EmulatorManager.from_config(specs, config.get("emulators"), seed=args.seed)
    except ConfigError as exc:
        log.error("Configuration error: %s", exc)
        return EXIT_CONFIG_ERROR

    try:
        specs = manager.start()                       # real ports (supports port 0)
    except (OSError, TimeoutError) as exc:
        log.error("Emulator startup failed: %s", exc)
        return EXIT_STARTUP_ERROR

    try:
        results = collect_measurements(build_ammeters(specs, config.get("client")), args.count)
    finally:
        manager.stop()

    print_results(specs, results)
    failed = sum(value is None for readings in results.values() for value in readings)
    if failed:
        log.error("%d reading(s) failed", failed)
        return EXIT_READING_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
