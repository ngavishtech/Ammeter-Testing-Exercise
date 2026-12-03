# Ammeter Emulators and Testing Framework

[![CI](https://github.com/ngavishtech/Ammeter-Testing-Exercise/actions/workflows/ci.yml/badge.svg)](https://github.com/ngavishtech/Ammeter-Testing-Exercise/actions/workflows/ci.yml)

A testing framework for current measurement with three ammeter types (Greenlee, ENTES and CIRCUTOR). Each ammeter is emulated by a TCP server. The framework samples readings on a precise schedule, analyzes them statistically, gives every run a verdict, and archives the results locally and on GitHub Pages (Allure report plus run archive).

- Design decisions, fix log and justifications: [DOCUMENTATION.md](DOCUMENTATION.md)
- Published results: [Allure report](https://ngavishtech.github.io/Ammeter-Testing-Exercise/allure/) · [run archive and trends](https://ngavishtech.github.io/Ammeter-Testing-Exercise/)
- Sample results in this repository: [`sample_results/`](sample_results/)

## Requirements

- Python 3.11 or newer (developed on 3.12.4; CI tests 3.11 and 3.13 on Windows and Linux, 3.13 on macOS)
- Runtime: **PyYAML only**. Everything else is the standard library. Charts optionally use matplotlib.

### Libraries installed

| Library | Version | Scope | Why |
|---|---|---|---|
| PyYAML | 6.0.4 | runtime (`requirements.txt`) | Reads `config/config.yaml`. The standard library has no YAML parser. |
| matplotlib | 3.11.2 | optional (`requirements-viz.txt`) | Charts. The framework runs without it. |
| pytest | 8.4.2 | development (`requirements-dev.txt`) | Test runner, fixtures, smoke/sanity/regression markers |
| pytest-timeout | 2.4.0 | development | A hung socket test fails instead of blocking CI |
| allure-pytest | 2.16.2 | development | Allure results; the report itself is generated in CI |

## Setup

```sh
python -m venv .venv
# Windows:      .venv\Scripts\activate
# Linux/macOS:  source .venv/bin/activate
pip install -r requirements.txt          # framework
pip install -r requirements-viz.txt      # + charts (optional)
pip install -r requirements-dev.txt      # + tests
```

## Usage

### Quick check: one reading per ammeter
```sh
python main.py              # options: -n 5, -v (formula inputs), --seed 42, --config FILE
```

### Test runs: sample, analyze, verdict, archive
```sh
python run_tests.py run                          # every ammeter, plan from config.yaml
python run_tests.py run -a entes -n 50 -f 25     # one ammeter, 50 readings at 25 Hz (-n/-d/-f: give two)
python run_tests.py run -d 10 -f 5 --seed 7      # 10 s at 5 Hz, reproducible readings
python run_tests.py run --json                   # machine-readable output
python run_tests.py run -a entes --faults corrupted_data   # error simulation (profiles in config)
python run_tests.py scenarios                    # test scenarios defined in config
python run_tests.py plot RUN_ID RUN_ID ...       # run charts + device comparison
python run_tests.py plot --trend all             # measurement trend per device
python run_tests.py accuracy                     # precision, model conformance, reference bench, reliability ranking
python run_tests.py run --scenario resilience_outage   # run one (negative tests expect 'failed')
python run_tests.py list [-a entes] [--status failed]
python run_tests.py show RUN_ID [--samples]
python run_tests.py compare RUN_ID RUN_ID ...    # first run is the baseline
```

### From Python
```python
from src.testing.test_framework import AmmeterTestFramework

with AmmeterTestFramework() as framework:
    result = framework.run_test("greenlee")     # dict: run_id, status, summary, checks, samples, metadata
    runs = framework.run_all()                  # {name: RunResult}
```

| Exit code | `main.py` | `run_tests.py` |
|---|---|---|
| 0 | all readings succeeded | every run passed (or degraded within limits) |
| 1 | a reading failed | a run failed or was aborted |
| 2 | configuration error | configuration or usage error, unknown run ID |
| 3 | an emulator failed to start | an emulator or device could not be started |

### Configuration (`config/config.yaml`)
- `testing.sampling`: any two of `measurements_count`, `total_duration_seconds`, `sampling_frequency_hz` (the third is derived), plus `overrun_policy`.
- `testing.acceptance`: verdict rules (minimum success rate, expected range, optional frequency and jitter limits).
- `ammeters`: the device contract (host, port, command, unit, expected range). A new device type is a new entry here.
- `emulators`, `client`: autostart, timeouts, retries, seed.
- `error_simulation`: fault profiles (timeouts, resets, drops, garbage, NaN, spikes, outages, delays) and which ammeter gets which.
- `scenarios`: named test scenarios (devices, plan, acceptance, faults, tags, expected verdict). A new test is a new entry here.
- `accuracy`: theoretical model means, reference-bench levels, tolerance and error models, reliability weights.
- `result_management`: archive directory (environment variable `AMMETER_RESULTS_DIR` overrides it), tags.

## Tests

```sh
pytest -m smoke                 # a few seconds: is the build alive?
pytest -m "sanity and unit"     # targeted checks of one area
pytest                          # full regression (about 60 s)
pytest --alluredir=allure-results   # with Allure results
```
Layers: `unit` (pure logic, fake clock), `component` (real sockets, OS-assigned ports), `integration` (framework and CLIs as subprocesses), `device` (archived acceptance runs per ammeter).

CI (`.github/workflows/ci.yml`) runs the smoke gate, then the regression matrix (Windows and Linux × Python 3.11 / 3.13, macOS × 3.13) and the report job. The report job runs the device acceptance tests, generates the Allure report with history, uploads the run artifacts, and publishes the report and run archive to the `gh-pages` branch.

## Project Structure

```text
main.py                      quick check: start emulators, one reading each (PRE-2)
run_tests.py                 CLI: run / scenarios / list / show / compare / plot / accuracy / archive
config/config.yaml           device contract, sampling plan, acceptance rules, faults, scenarios, accuracy, archive
Ammeters/                    emulators (existing infrastructure, minimally fixed) + wire client
src/
  core/models.py             one result schema for every device
  devices/                   Ammeter interface (read() -> float), registry from config
  emulation/manager.py       start / ready / stop the emulators
  emulation/faults.py        error simulation: fault-injecting TCP proxy
  sampling/                  sampling plan (count / duration / frequency) and deadline sampler
  analysis/                  statistics, timing quality, consistency, acceptance verdict, accuracy assessment
  storage/                   run archive (run ID, metadata, index, compare, merge)
  reporting/console.py       run report, summary table, list, comparison
  reporting/plots.py         charts: run overview, device comparison, trend (optional matplotlib)
  testing/test_framework.py  AmmeterTestFramework (the unified testing interface)
  testing/scenarios.py       configuration-driven test scenarios
tests/                       unit / component / integration / device + fixtures
sample_results/              a seeded session: archived runs and console output
.github/                     CI workflow and the GitHub Pages landing page
examples/run_tests.py        minimal API example (python -m examples.run_tests)
Exam/                        the exercise specification
```

## Ammeter Emulators

| Ammeter | Port | Command | Method | Inputs |
|---|---|---|---|---|
| Greenlee | 5000 | `MEASURE_GREENLEE -get_measurement` | Ohm's law, I = V / R | V 1–10 V, R 0.1–100 Ω |
| ENTES | 5001 | `MEASURE_ENTES -get_data` | Hall effect, I = B · K | B 0.01–0.1 T, K 500–2000 |
| CIRCUTOR | 5002 | `MEASURE_CIRCUTOR -get_measurement` | Rogowski integration, I = ∫V dt | 10 × V 0.1–1.0 V, dt 1–10 ms |

**Protocol:** one TCP connection per measurement. The client sends the command and half-closes its side. The server replies with the current as UTF-8 text (for example `57.468881`) and closes the connection. An unknown command gets `ERROR: unknown command`.
