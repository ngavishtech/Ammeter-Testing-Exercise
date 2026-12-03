# Ammeter Emulators and Testing Framework

This project provides emulators for three types of ammeters (Greenlee, ENTES and CIRCUTOR) and a testing framework that talks to them. Each emulator runs a TCP server on its own thread and answers current-measurement requests.

Design decisions, the fix log and justifications are in [DOCUMENTATION.md](DOCUMENTATION.md).

## Requirements

- Python 3.9 or newer (tested with 3.12.4 on Windows 11)
- One third-party library: `PyYAML` (see `requirements.txt`). Everything else is the standard library.

### Libraries installed

| Library | Version | Why |
|---|---|---|
| PyYAML | 6.0.4 | Reads `config/config.yaml`. The standard library has no YAML parser. |

## Setup

```sh
python -m venv .venv
# Windows:      .venv\Scripts\activate
# Linux/macOS:  source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

Start the emulators and read one current value from each:
```sh
python main.py
```

Options:
```sh
python main.py -n 5              # five readings per ammeter
python main.py -v                # also log emulator internals (formula inputs) to stderr
python main.py --seed 42         # reproducible readings
python main.py --config my.yaml  # alternative configuration
```

Results go to **stdout** and logs to **stderr**, so `python main.py > readings.txt` stores only the table.

| Exit code | Meaning |
|---|---|
| 0 | All readings succeeded |
| 1 | At least one reading failed |
| 2 | Configuration error |
| 3 | An emulator failed to start (for example, its port is already in use) |

## Project Structure

- `main.py`: starts the emulators and requests current measurements (config-driven).
- `Ammeters/`
  - `base_ammeter.py`: base class for all emulators (TCP server, lifecycle, error handling).
  - `Greenlee_Ammeter.py`, `Entes_Ammeter.py`, `Circutor_Ammeter.py`: the three emulators.
  - `client.py`: requests a measurement and returns it as a `float`; raises typed errors.
- `config/config.yaml`: device contract (host, port, command), timeouts and seed.
- `src/`
  - `testing/test_framework.py`: `AmmeterTestFramework` (sampling and analysis, next phase).
  - `utils/config.py`: configuration loading.
  - `utils/logger.py`: per-test file and console logging.
  - `utils/Utils.py`: `generate_random_float`.
- `examples/run_tests.py`: legacy example, not used.
- `Exam/`: the exercise specification.

## Ammeter Emulators

### Greenlee Ammeter
- **Port**: 5000
- **Command**: `MEASURE_GREENLEE -get_measurement`
- **Measurement logic**: calculates current from a voltage (1 V to 10 V) and a resistance (0.1 Ω to 100 Ω).
- **Measurement method**: Ohm's law, I = V / R

### ENTES Ammeter
- **Port**: 5001
- **Command**: `MEASURE_ENTES -get_data`
- **Measurement logic**: calculates current from a magnetic field strength (0.01 T to 0.1 T) and a calibration factor (500 to 2000).
- **Measurement method**: Hall effect, I = B * K

### CIRCUTOR Ammeter
- **Port**: 5002
- **Command**: `MEASURE_CIRCUTOR -get_measurement`
- **Measurement logic**: calculates current from 10 voltage values (0.1 V to 1.0 V) and a random time step (0.001 s to 0.01 s).
- **Measurement method**: Rogowski coil integration, I = ∫V dt

### Protocol

One TCP connection per measurement. The client sends the command and half-closes its side of the connection. The server replies with the current as UTF-8 text (for example `57.468881`) and closes the connection. An unknown command gets `ERROR: unknown command`.
