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
"""
import argparse
import logging
import sys
import threading
from typing import Dict, List, Optional

from Ammeters.base_ammeter import AmmeterEmulatorBase
from Ammeters.Circutor_Ammeter import CircutorAmmeter
from Ammeters.Entes_Ammeter import EntesAmmeter
from Ammeters.Greenlee_Ammeter import GreenleeAmmeter
from Ammeters.client import AmmeterError, request_current_from_ammeter
from src.utils.config import ConfigError, load_config

# Maps the names used in config.yaml to the emulator implementations.
EMULATOR_CLASSES = {
    "greenlee": GreenleeAmmeter,
    "entes": EntesAmmeter,
    "circutor": CircutorAmmeter,
}

EXIT_OK, EXIT_READING_FAILED, EXIT_CONFIG_ERROR, EXIT_STARTUP_ERROR = 0, 1, 2, 3


def start_emulators(ammeters: Dict[str, dict], emulator_cfg: dict,
                    seed: Optional[int]) -> Dict[str, AmmeterEmulatorBase]:
    """Start one emulator per configured ammeter in a daemon thread and wait until all listen."""
    emulators = {}
    for index, (name, spec) in enumerate(ammeters.items()):
        emulator = EMULATOR_CLASSES[name](
            port=spec["port"],
            host=spec.get("host", "127.0.0.1"),
            seed=None if seed is None else seed + index,   # distinct but reproducible per device
            connection_timeout=emulator_cfg.get("connection_timeout_seconds", 2),
        )
        threading.Thread(target=emulator.start_server, name=name, daemon=True).start()
        emulators[name] = emulator
    try:
        for emulator in emulators.values():
            emulator.wait_until_ready(emulator_cfg.get("startup_timeout_seconds", 5))
    except (OSError, TimeoutError):
        for emulator in emulators.values():            # don't leave half the fleet running
            emulator.stop()
        raise
    return emulators


def collect_measurements(ammeters: Dict[str, dict], count: int,
                         timeout: float) -> Dict[str, List[Optional[float]]]:
    """Request ``count`` readings from every ammeter. Failed readings are recorded as None."""
    results: Dict[str, List[Optional[float]]] = {}
    for name, spec in ammeters.items():
        readings: List[Optional[float]] = []
        for _ in range(count):
            try:
                readings.append(request_current_from_ammeter(
                    spec["port"], spec["command"].encode("utf-8"),
                    host=spec.get("host", "127.0.0.1"), timeout=timeout))
            except AmmeterError as exc:
                logging.getLogger("main").error("%s: %s", name, exc)
                readings.append(None)
        results[name] = readings
    return results


def print_results(ammeters: Dict[str, dict], results: Dict[str, List[Optional[float]]]) -> None:
    print(f"{'Ammeter':<10} {'Port':>5}  {'Command':<36} {'#':>3}  {'Current [A]':>14}")
    print("-" * 74)
    for name, readings in results.items():
        spec = ammeters[name]
        for i, value in enumerate(readings, start=1):
            shown = f"{value:14.6f}" if value is not None else f"{'FAILED':>14}"
            print(f"{name:<10} {spec['port']:>5}  {spec['command']:<36} {i:>3}  {shown}")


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
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s")
    log = logging.getLogger("main")

    try:
        config = load_config(args.config)
        ammeters = config.get("ammeters") or {}
        if not ammeters:
            raise ConfigError("No ammeters defined under 'ammeters' in the config")
        unknown = sorted(set(ammeters) - set(EMULATOR_CLASSES))
        if unknown:
            raise ConfigError(f"No emulator implementation for ammeter(s): {', '.join(unknown)} "
                              f"(known: {', '.join(EMULATOR_CLASSES)})")
        for name, spec in ammeters.items():
            if not isinstance(spec, dict) or "port" not in spec or "command" not in spec:
                raise ConfigError(f"Ammeter '{name}' needs at least 'port' and 'command'")
        emulator_cfg = config.get("emulators") or {}
        client_timeout = (config.get("client") or {}).get("timeout_seconds", 2)
        seed = args.seed if args.seed is not None else emulator_cfg.get("seed")
    except ConfigError as exc:
        log.error("Configuration error: %s", exc)
        return EXIT_CONFIG_ERROR

    try:
        emulators = start_emulators(ammeters, emulator_cfg, seed)
    except (OSError, TimeoutError) as exc:
        log.error("Emulator startup failed: %s", exc)
        return EXIT_STARTUP_ERROR

    try:
        results = collect_measurements(ammeters, args.count, client_timeout)
    finally:
        for emulator in emulators.values():
            emulator.stop()

    print_results(ammeters, results)
    failed = sum(value is None for readings in results.values() for value in readings)
    if failed:
        log.error("%d reading(s) failed", failed)
        return EXIT_READING_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
