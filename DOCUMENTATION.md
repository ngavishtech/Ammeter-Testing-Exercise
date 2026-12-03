# Ammeter Testing Framework: Solution Documentation

This document records what was built, what was fixed, and **why**: the conceptual, architectural and technical reasoning behind every decision. It grows with each phase.

| Phase | Scope | Status |
|---|---|---|
| 1 | Make the system work (PRE-2), minimize dependencies (PRE-3), harden the emulator infrastructure | ✅ Done |
| 2 | Test strategy and automated tests | 🔜 Next |
| 3+ | Sampling, analysis, result management, accuracy, visualization | 🔜 Planned |

**Conventions.** Requirement IDs refer to `Exam/ammeter-test-specification.md`:
- `PRE-1..3`: Before You Start.
- `API-1..2`: Unified API.
- `SAM-1..4`: Sampling.
- `ANA-1..4`: Analysis (plus bonus items `ANA-B1..B2`).
- `RES-1..3`: Result Management.
- `ACC-1..4`: Accuracy.
- `EVA-1..5`: Evaluation criteria.
- `BON-1..3`: Bonus challenges.
- `DEL-1..4`: Deliverables.
- `CON-1..4`: Technical constraints.

Status marks: ✅ done · 🟡 partial · 🔜 planned.

---

## Contents
1. [Understanding the Problem](#1-understanding-the-problem)
2. [Architecture Concept](#2-architecture-concept)
3. [Phase 1: Making the System Work (PRE-2)](#3-phase-1--making-the-system-work-pre-2)
4. [Dependencies (PRE-3)](#4-dependencies-pre-3)
5. [What the System Produces: Output Examples](#5-what-the-system-produces--output-examples)
6. [Requirement Coverage Status](#6-requirement-coverage-status)
7. [Known Limitations and Next Steps](#7-known-limitations-and-next-steps)

---

## 1. Understanding the Problem

### 1.1 The measurement chain
The spec's setup diagram describes a real lab bench: a power supply feeds an embedded board, an ammeter measures the board's current, and a computer (the *analysis station*) collects and evaluates the readings.

```mermaid
flowchart LR
  PS[Power supply] --> EB[Embedded board]
  EB -->|current| AM["Ammeter<br>(emulated here)"]
  AM <-->|"TCP request/response"| PC["Analysis station<br>(our code)"]
```

In this exercise only the right-hand side is real software. The ammeters are **emulators** that generate readings, and our code is the analysis station. Our responsibility is therefore the **data path from the device to a verdict**: talking to the device reliably, collecting readings with correct timing, analyzing them, and reporting and storing the results. The emulators are the *system under test*. Our framework is the *test system*, and it must be more reliable than what it tests.

### 1.2 The three devices
Each emulator models a different physical sensing principle. Every reading is computed from freshly randomized inputs:

| Device | Port | Command | Principle | Formula | Inputs (uniform random) | Output range | Theoretical mean |
|---|---|---|---|---|---|---|---|
| Greenlee | 5000 | `MEASURE_GREENLEE -get_measurement` | Ohm's law | I = V / R | V ∈ [1, 10] V, R ∈ [0.1, 100] Ω | 0.01 – 100 A | ≈ 0.380 A |
| ENTES | 5001 | `MEASURE_ENTES -get_data` | Hall effect | I = B · K | B ∈ [0.01, 0.1] T, K ∈ [500, 2000] | 5 – 200 A | 68.75 A |
| CIRCUTOR | 5002 | `MEASURE_CIRCUTOR -get_measurement` | Rogowski integration | I = Σ Vᵢ · dt (10 samples) | Vᵢ ∈ [0.1, 1] V, dt ∈ [1, 10] ms | 0.001 – 0.1 A | ≈ 0.0303 A |

Theoretical means are derived from the input distributions: E[V/R] = E[V]·E[1/R] = 5.5 · ln(1000)/99.9; E[B·K] = E[B]·E[K]; E[ΣV·dt] = 10 · E[V] · E[dt]. Measured over 50,000 readings each: 0.3725 A, 69.09 A and 0.0303 A, all consistent with the theory.

### 1.3 What this means for testing
These observations shape every later design decision:

1. **The interface is a contract, and the contract must be single-sourced.** A device is defined by host, port, command and response format. The original code had three conflicting versions of that contract: the README, `main.py` and the CIRCUTOR emulator. That conflict was the main reason nothing worked. The README is treated as the authoritative contract, and `config/config.yaml` is the single place the code reads it from.
2. **A device's "truth" is a distribution, not a value.** Each reading is an independent random draw, so tests cannot assert exact values. They assert **ranges** (every reading within the device's physical bounds) and **distribution properties** (sample mean consistent with the theoretical mean, within a confidence interval). Reproducibility comes from seeding, which the original code did not support correctly (§3.2, B7).
3. **The three meters do not measure a common quantity.** Their readings come from independent random inputs in ranges that differ by about 2,000×. Comparing them is meaningful only through **scale-free precision metrics** (for example, coefficient of variation) and through **conformance to each device's own model**. Real *accuracy*, meaning closeness to a true value, requires a known reference. That is planned as a reference-injection mode in the accuracy phase (ACC-2).
4. **Distribution shapes differ.** Greenlee's V/R is strongly right-skewed (median ≈ 0.10 A against a mean ≈ 0.37 A, coefficient of variation > 200 %). Mean and standard deviation alone describe it poorly, so robust statistics (median, IQR, percentiles) are reported alongside them.
5. **Timing is a quality attribute of the test system itself.** Each reading costs one TCP round trip. The measured cost (≈ 0.3 ms on loopback) sets the upper bound for sampling frequency (SAM-3/4). Phase 1 found and removed a hidden 15 ms per-reading penalty (§3.2, B14).
6. **CIRCUTOR's unit is a simplification.** A real Rogowski coil outputs v = M·dI/dt, so I = (1/M)∫v dt. The emulator omits the 1/M scale, so its output is strictly V·s. It is kept unchanged (CON-1: use the existing infrastructure) and documented here.

---

## 2. Architecture Concept

### 2.1 Guiding principles

| Principle | What it means here | Why |
|---|---|---|
| **Contract-first, single source of truth** | Ports, commands and hosts live only in `config/config.yaml`. Code never hard-codes them. | The original failure was contract drift between three places. One source removes that class of bug, and adding a device becomes a config change (EVA-2, BON-3). |
| **Minimal, documented change to existing infrastructure** | Emulator formulas and the wire protocol are unchanged. Only defects were fixed, each one listed in §3.2. | CON-1 asks us to use the existing infrastructure and explain every fix. Reviewers can verify each change against the original commit. |
| **Fail loudly, never silently** | Typed exceptions, explicit `ERROR` replies, bind failures surfaced, non-zero exit codes. | The original code failed silently in three ways (closed connections, dead daemon threads, `None` results). In a test system, a silent failure is worse than a crash because it produces false confidence. |
| **Testability by design** | Seedable RNG, port `0` (OS-assigned port), `wait_until_ready()` and `stop()` lifecycle hooks. | Lets automated tests run deterministically, in parallel and without fixed sleeps. Built into the design rather than retrofitted. |
| **Standard library first** | Only PyYAML is a third-party dependency. | CON-2. Fewer dependencies mean fewer install problems across platforms and less supply-chain exposure. |
| **Cross-platform by default** | `127.0.0.1`, `pathlib`, UTF-8-safe output, OS-specific socket options, LF line endings. | CON-3. Two of the defects found (B3, B14) were Windows-specific and invisible on Linux. |
| **Separate the device side from the analysis side** | `Ammeters/` = device emulation + wire client. `src/` = framework (config, logging, later sampling and analysis). | The framework must work unchanged against real hardware. Only the transport layer knows about sockets. |

### 2.2 Component view: current state (Phase 1)

```mermaid
flowchart TB
  CFG[("config/config.yaml<br>device contract, timeouts, seed")] --> MAIN
  MAIN["main.py<br>CLI, registry name→class,<br>lifecycle, result table, exit codes"]
  MAIN -->|start + wait_until_ready / stop| EMU
  MAIN -->|request_current_from_ammeter| CL["Ammeters/client.py<br>returns float, typed errors"]
  CL <-->|TCP: command → value / ERROR| EMU
  subgraph EMU["Emulators (Ammeters/)"]
    BASE["base_ammeter.py<br>server, timeouts, error reply,<br>readiness, stop, per-instance RNG"]
    G[Greenlee] --> BASE
    E[ENTES] --> BASE
    C[CIRCUTOR] --> BASE
  end
  MAIN --> LOGS["logging → stderr"]
  MAIN --> OUT["result table → stdout"]
```

### 2.3 Component view: target (later phases)
The framework grows behind the façade already present in the skeleton, `AmmeterTestFramework.run_test(ammeter_type) -> Dict`. Each phase adds a layer without changing the ones below it:

| Component | Responsibility | Requirements | Status |
|---|---|---|---|
| Config loader + validation | Load, validate, apply defaults and CLI overrides | BON-3, EVA-3 | 🟡 loading + basic validation done |
| Device registry + client | One interface for every meter; typed errors | API-1 | 🟡 client done; registry in `main.py` |
| Emulator lifecycle | Start, readiness, stop, startup errors | PRE-2, EVA-3 | ✅ |
| Sampler | Count / duration / frequency, deadline-based timing, jitter metrics | SAM-1..4 | 🔜 |
| Analyzer | Mean, median, std, min, max, plus robust and consistency metrics | ANA-1..4, ANA-B2 | 🔜 |
| Result store | Unique run ID, metadata, retrieval and comparison | RES-1..3 | 🔜 |
| Reporter / visualizer | Consistent console and JSON output; plots | API-2, EVA-4, ANA-B1, BON-2 | 🔜 |
| Fault injector | Error simulation | BON-1 | 🔜 |
| Accuracy assessor | Precision, model conformance, reference comparison | ACC-1..4 | 🔜 |

### 2.4 Decision record

| ID | Decision | Alternatives considered | Why this one |
|---|---|---|---|
| D1 | **The README is the contract.** Fix the CIRCUTOR emulator's command (drop the stray ` -current`) and align ports to 5000–5002. | Make the client send `-current`; keep `main.py`'s ports | The README is the published interface and what the spec tells us to read first. Fixing code to match documentation is the safer default than the reverse. Since commands now live in config, the other interpretation is still a one-line config change. |
| D2 | **Keep the wire protocol; add an `ERROR` reply and a client half-close.** | Newline-framed protocol; JSON messages | Backward compatible with the original emulators and any existing client. The half-close is standard TCP and gives an unambiguous end of request without changing the message format. |
| D3 | **Per-instance `random.Random(seed)`** instead of `random.seed(time.time())` on the global generator | Keep the global RNG; seed only in tests | The global RNG was shared by all three emulators. Re-seeding from a 15.6 ms Windows clock made instances repeat each other's sequences (9 unique values out of 5,000 when an instance was created per reading). Per-instance generators are independent and reproducible when seeded. |
| D4 | **Blocking connect + send/receive timeout by default; optional `connect_timeout`** | Timeout on the whole connection (the obvious approach) | Measured on Windows: a connect timeout adds about 15 ms per reading (Python implements it with `select()`, which wakes on the OS timer tick). That caps sampling near 60 Hz. The blocking connect takes 0.32 ms (median). Trade-off: a refused connection takes about 2 s on Windows (the OS retries), and `connect_timeout` is available for remote devices. |
| D5 | **`logging` instead of `print`; results to stdout, logs to stderr** | Keep prints | Prints from three threads interleaved mid-line in the original output. One `print` with `Ω` crashed a server thread (B3). Logging adds thread names, levels and timestamps, and separating streams makes the output pipeable. |
| D6 | **Config-driven `main.py` with a small name → class registry** | Hard-coded tuples in `main.py` | Removes contract duplication (principle 1). Unknown device names fail as configuration errors before anything starts. |
| D7 | **Readiness event (`wait_until_ready`) instead of `time.sleep(5)`** | Fixed sleep; probing the port | Deterministic and fast (startup now takes milliseconds, not 5 s). It also reports *why* a server did not start (for example, port in use) instead of failing later. |
| D8 | **Distinct exit codes** (0 ok, 1 reading failed, 2 config, 3 startup) | Always 0 | CI and scripts can tell a test failure from an infrastructure failure without parsing logs. |
| D9 | **OS-specific socket options:** `SO_REUSEADDR` on POSIX, `SO_EXCLUSIVEADDRUSE` on Windows | Same option everywhere | On POSIX, `SO_REUSEADDR` allows an immediate restart (the restart issue hinted at in the original comment). On Windows the same option would allow another process to take over the port, which is a correctness and security problem. |
| D10 | **Only PyYAML at runtime** | Keep numpy, scipy, pandas, seaborn, matplotlib | See §4. Nothing used them, and the standard library covers the rest. Visualization (matplotlib) returns as an *optional* dependency when that bonus is implemented. |
| D11 | **`.gitattributes` with LF normalization** | Rely on each developer's `core.autocrlf` | Identical line endings on every OS keep diffs clean and supports CON-3. |

---

## 3. Phase 1: Making the System Work (PRE-2)

### 3.1 Why the original `main.py` did not work
`main.py` started the emulators, but the request lines were commented out. Uncommented, they sent **short commands** (`b'MEASURE_GREENLEE'`) while each server compares against the **full command** (`b'MEASURE_GREENLEE -get_measurement'`) by exact match. On a mismatch the server closed the connection **without replying**, so all three calls printed `No data received.` Even with the full commands, three more defects stood between the code and a working system:
- CIRCUTOR rejected its documented command.
- Greenlee's server thread crashed on Windows the first time it printed `Ω` to a non-UTF-8 console.
- The client printed values instead of returning them.

### 3.2 Fix log
Each row was reproduced before the fix and verified after it (§3.3). Severity: 🔴 blocker · 🟠 major · 🟡 minor.

| # | Sev | File | Problem | Root cause | Fix |
|---|---|---|---|---|---|
| B1 | 🔴 | `main.py` | Requests sent short commands, so nothing came back | Commands didn't match the emulators' exact-match check | Full commands, read from config |
| B2 | 🔴 | `Ammeters/Circutor_Ammeter.py` | Documented command rejected | Emulator expected an extra ` -current` suffix | Command aligned with the README (D1) |
| B3 | 🔴 | `Ammeters/Greenlee_Ammeter.py` | Server thread died with `UnicodeEncodeError` | `print` of `Ω` to a cp1252 stdout (Windows pipe, IDE, CI). The exception killed the daemon thread silently. | ASCII log text ("Ohm") via `logging`; `main.py` also reconfigures stdout/stderr to UTF-8 with `errors="replace"` |
| B4 | 🟠 | `main.py` | Ports 5001–5003 contradicted the README's 5000–5002 | Drift | Ports from config, matching the README |
| B5 | 🟠 | `Ammeters/client.py` | Returned `None`; no timeout; single `recv` | Written as a demo | Returns `float`; reads until EOF; timeout; typed errors for connection failures and for empty, `ERROR`, non-numeric or non-finite replies |
| B6 | 🟠 | `main.py` | `time.sleep(5)` as startup synchronization | Race-prone; hid startup failures | `wait_until_ready()` readiness event (D7) |
| B7 | 🟠 | `Ammeters/base_ammeter.py` | Correlated, non-reproducible readings | Global RNG re-seeded with low-resolution `time.time()` per instance | Per-instance `random.Random(seed)` (D3). `generate_random_float` accepts an optional generator and stays backward compatible. |
| B8 | 🟠 | `Ammeters/base_ammeter.py` | Unknown command gave a silent close | No else branch | Replies `ERROR: unknown command` and logs a warning |
| B9 | 🟠 | `Ammeters/base_ammeter.py` | An idle client blocked the server indefinitely | Blocking `recv` with no timeout | Per-connection timeout (`connection_timeout_seconds`, default 2 s) |
| B10 | 🟡 | `Ammeters/base_ammeter.py` | Command split across TCP segments was rejected | Single `recv`; TCP has no message boundaries | Reads until the command matches, cannot match, or the client half-closes; trailing whitespace/newline accepted |
| B11 | 🟡 | `Ammeters/base_ammeter.py` | No shutdown; bind errors invisible; restart issues | Infinite loop in a daemon thread | `stop()`, `startup_error`, OS-specific socket options (D9) |
| B12 | 🟡 | `Ammeters/base_ammeter.py` | Bound to `'localhost'` | Name resolution may be slow or pick IPv6 | Default host `127.0.0.1`, configurable |
| B13 | 🟡 | All emulators | Interleaved `print` output from three threads | No logging | `logging` with thread names (D5) |
| B14 | 🟠 | `Ammeters/client.py` *(found during Phase 1)* | First hardened client took about 15 ms per reading on Windows | A connect timeout makes Python use `select()`, which is quantized to the 15.6 ms timer tick | Blocking connect + I/O timeout; optional `connect_timeout` (D4) |
| B15 | 🟡 | `Ammeters/client.py` *(found during Phase 1)* | A command that is a prefix of a valid one (`MEASURE_ENTES`) waited 2 s for a timeout | The server cannot tell whether more bytes are coming | Client half-closes after sending, so the server rejects it immediately (D2) |
| F1 | 🔴 | `src/testing/test_framework.py` | `NameError: Dict` at import | Missing import | `from typing import Dict` |
| F2 | 🔴 | environment | `ModuleNotFoundError: yaml` | No dependency was installed | venv + trimmed `requirements.txt` (§4) |
| F3 | 🟠 | `Ammeters/`, `src/` | No `__init__.py` files | Implicit namespace packages | Added `__init__.py` to `Ammeters`, `src`, `src/testing`, `src/utils` |
| F4 | 🟠 | `examples/run_tests.py` | `run_test()` called without `ammeter_type` | Bug in the example | Argument passed. The README still marks the example as legacy. Run it with `python -m examples.run_tests`. |
| F5 | 🟠 | `src/utils/logger.py` | Logs went nowhere | Log file path computed, but no handler attached and no level set | File handler (UTF-8) + console handler, guarded against duplicates; path relative to the project root; `__test__ = False` so pytest doesn't collect it |
| F6 | 🟠 | `config/config.yaml` | Ammeters commented out; everything `NULL` | Unfinished skeleton | Device contract, emulator and client settings filled in. Sampling and analysis are left for their phases. |
| F7 | 🟡 | `src/utils/config.py` | Path relative to the working directory; no encoding; no error handling | – | Falls back to the project root; UTF-8; `ConfigError` for missing, invalid or empty files |
| F8 | 🟡 | `config.py`, `logger.py`, `run_tests.py` | Comments in Hebrew | – | Translated to English (CON-4) |
| F9 | 🟡 | repository | Not under version control | – | Git repository, `.gitignore`, `.gitattributes` (D11). The original code is the first commit, so every fix is a reviewable diff. |
| R1 | 🟡 | `README.md` | Wrong file locations and names (`main.py` location, `AmmeterTester.py`, `run_test.py`); no setup or usage instructions | Out of date | Rewritten: structure, setup, usage, exit codes, libraries, protocol |

### 3.3 Verification
Run on Windows 11 with Python 3.12.4 in a fresh venv. Scenarios are grouped by type:

| Area | Check | Result |
|---|---|---|
| Happy path | `python main.py` returns a value from all three meters | ✅ exit 0 |
| Happy path | `python main.py` from a different working directory | ✅ |
| Reproducibility | Two runs with `--seed 42` | ✅ identical readings |
| B3 regression | `PYTHONIOENCODING=cp1252`, output piped | ✅ no crash (failed before the fix) |
| Protocol | Wrong command (`MEASURE_ENTES`) | ✅ `AmmeterProtocolError: ... rejected command` immediately; server stays up |
| Protocol | Command split across two TCP sends; trailing newline | ✅ both accepted |
| Protocol | Reply is `abc`, `nan`, or empty | ✅ `AmmeterProtocolError` for each |
| Robustness | Second client while the first is idle | ✅ served after 2 s (the server-side bound) instead of never |
| Robustness | Nobody listening | ✅ `AmmeterConnectionError` (≈ 2 s on Windows; bounded by `connect_timeout` when set) |
| Lifecycle | Port already in use | ✅ `EntesAmmeter: Cannot listen on 127.0.0.1:5001`, exit 3 |
| Lifecycle | `stop()`, then restart on the same port | ✅ |
| Config | Missing file / broken YAML / unknown ammeter type | ✅ clear message, exit 2 |
| RNG | New instance per reading, unseeded | ✅ 5,000 unique values out of 5,000 (was 9) |
| Timing | Latency over 300 requests | ✅ median 0.32 ms, p95 ≈ 0.6 ms (was ≈ 15 ms with the connect timeout) |

These checks become automated regression tests in Phase 2.

---

## 4. Dependencies (PRE-3)

### 4.1 Before and after

| Package | Original `requirements.txt` | Used by the code? | Now | Reason |
|---|---|---|---|---|
| PyYAML | ✓ | Yes (`config.py`) | **Kept** | The configuration is YAML, and the standard library has no YAML parser. |
| numpy | ✓ | No | Removed | The standard library `statistics` module covers mean, median, stdev and quantiles. May come back as a *dev-only* test oracle. |
| scipy | ✓ | No | Removed | Heavy. Needed only for formal hypothesis tests, which can be implemented with the standard library or added later as an optional extra. |
| pandas | ✓ | No | Removed | `csv`, `json` and `sqlite3` from the standard library cover storage and retrieval. |
| seaborn | ✓ | No | Removed | Styling layer over matplotlib that also pulls in pandas. |
| matplotlib | ✓ | No | Removed for now | Returns as an **optional** dependency with the visualization bonus (ANA-B1 / BON-2). The core framework will not require it. |

Result: **6 packages → 1.** This follows CON-2 ("minimize external library dependencies").

### 4.2 Libraries installed
| Library | Version | Installed with |
|---|---|---|
| PyYAML | 6.0.4 | `pip install -r requirements.txt` |

Environment: Python 3.12.4, Windows 11, isolated venv (`.venv/`, git-ignored). Minimum supported Python is 3.9.

```sh
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

---

## 5. What the System Produces: Output Examples

### 5.1 How one reading is produced

```mermaid
sequenceDiagram
  participant M as main.py
  participant C as client.py
  participant S as Emulator (base_ammeter)
  participant D as Device logic (e.g. Greenlee)
  M->>C: request_current_from_ammeter(5000, "MEASURE_GREENLEE -get_measurement")
  C->>S: TCP connect, send command, half-close
  S->>S: read until the command is complete, compare with the contract
  S->>D: measure_current()
  D-->>S: V=2.0721 V, R=50.3013 Ohm → I=0.041193 A
  S-->>C: "0.04119305..." then close
  C-->>M: 0.041193 (float), or a typed exception
```

### 5.2 Default run
`python main.py`: logs on stderr, table on stdout.
```text
2026-12-03 09:01:25,456 INFO    [greenlee] Ammeters.GreenleeAmmeter: GreenleeAmmeter is running on 127.0.0.1:5000
2026-12-03 09:01:25,456 INFO    [entes] Ammeters.EntesAmmeter: EntesAmmeter is running on 127.0.0.1:5001
2026-12-03 09:01:25,457 INFO    [circutor] Ammeters.CircutorAmmeter: CircutorAmmeter is running on 127.0.0.1:5002
Ammeter     Port  Command                                #     Current [A]
--------------------------------------------------------------------------
greenlee    5000  MEASURE_GREENLEE -get_measurement      1        0.218540
entes       5001  MEASURE_ENTES -get_data                1       57.468881
circutor    5002  MEASURE_CIRCUTOR -get_measurement      1        0.015089
```

### 5.3 Per emulator: what goes in and what comes out
`python main.py -n 5 --seed 2026 -v`. The verbose log shows each formula's random inputs, and the result table shows what the client received. Timestamps and logger names are trimmed below.

**Greenlee: Ohm's law, I = V / R**
```text
DEBUG [greenlee] Ohm's law: V=2.0721 V, R=50.3013 Ohm -> I=V/R=0.041193 A
DEBUG [greenlee] Ohm's law: V=5.6064 V, R=86.0141 Ohm -> I=V/R=0.065180 A
DEBUG [greenlee] Ohm's law: V=1.9237 V, R=22.4061 Ohm -> I=V/R=0.085857 A
DEBUG [greenlee] Ohm's law: V=6.4093 V, R=55.7002 Ohm -> I=V/R=0.115067 A
DEBUG [greenlee] Ohm's law: V=8.0504 V, R=54.8264 Ohm -> I=V/R=0.146834 A
```
Reading it: most readings are small (tens to hundreds of mA) because R is usually large. A small R (close to 0.1 Ω) occasionally produces a large spike, up to 100 A in theory. That is the source of the strong skew described in §1.3.

**ENTES: Hall effect, I = B · K**
```text
DEBUG [entes] Hall effect: B=0.0197 T, K=1196.08 -> I=B*K=23.622525 A
DEBUG [entes] Hall effect: B=0.0112 T, K=983.72 -> I=B*K=11.038154 A
DEBUG [entes] Hall effect: B=0.0465 T, K=1856.52 -> I=B*K=86.416834 A
DEBUG [entes] Hall effect: B=0.0265 T, K=770.10 -> I=B*K=20.418857 A
DEBUG [entes] Hall effect: B=0.0636 T, K=915.02 -> I=B*K=58.177403 A
```
Reading it: the largest values of the three meters (5–200 A) with a moderate spread. Two independent inputs multiply, so the distribution is concentrated around the middle of the range rather than flat.

**CIRCUTOR: Rogowski integration, I = Σ Vᵢ · dt**
```text
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00420 s, V=[0.261, 0.125, 0.426, 0.966, 0.691, 0.269, 0.660, 0.420, 0.101, 0.918] -> I=sum(V*dt)=0.020295 A
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00651 s, V=[0.598, 0.838, 0.967, 0.113, 0.371, 0.624, 0.365, 0.967, 0.306, 0.474] -> I=sum(V*dt)=0.036602 A
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00551 s, V=[0.914, 0.521, 0.181, 0.779, 0.470, 0.405, 0.674, 0.415, 0.997, 0.600] -> I=sum(V*dt)=0.032828 A
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00435 s, V=[0.349, 0.115, 0.749, 0.716, 0.577, 0.363, 0.418, 0.824, 0.266, 0.814] -> I=sum(V*dt)=0.022570 A
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00567 s, V=[0.692, 0.751, 0.154, 0.751, 0.541, 0.937, 0.288, 0.934, 0.332, 0.449] -> I=sum(V*dt)=0.033034 A
```
Reading it: the smallest values (≈ 0.007–0.08 in practice). Summing 10 voltages averages out much of their randomness, so the spread is driven mainly by the single random `dt` per reading.

**The resulting table (stdout):**
```text
Ammeter     Port  Command                                #     Current [A]
--------------------------------------------------------------------------
greenlee    5000  MEASURE_GREENLEE -get_measurement      1        0.041193
greenlee    5000  MEASURE_GREENLEE -get_measurement      2        0.065180
greenlee    5000  MEASURE_GREENLEE -get_measurement      3        0.085857
greenlee    5000  MEASURE_GREENLEE -get_measurement      4        0.115067
greenlee    5000  MEASURE_GREENLEE -get_measurement      5        0.146834
entes       5001  MEASURE_ENTES -get_data                1       23.622525
entes       5001  MEASURE_ENTES -get_data                2       11.038154
entes       5001  MEASURE_ENTES -get_data                3       86.416834
entes       5001  MEASURE_ENTES -get_data                4       20.418857
entes       5001  MEASURE_ENTES -get_data                5       58.177403
circutor    5002  MEASURE_CIRCUTOR -get_measurement      1        0.020295
circutor    5002  MEASURE_CIRCUTOR -get_measurement      2        0.036602
circutor    5002  MEASURE_CIRCUTOR -get_measurement      3        0.032828
circutor    5002  MEASURE_CIRCUTOR -get_measurement      4        0.022570
circutor    5002  MEASURE_CIRCUTOR -get_measurement      5        0.033034
```
Running the same command again produces the identical table (seeded). Without `--seed`, every run differs.

### 5.4 Error output examples
The system now explains failures instead of hiding them:

```text
# Port already in use (exit code 3)
ERROR   [entes] Ammeters.EntesAmmeter: Cannot listen on 127.0.0.1:5001 - [WinError 10048] Only one usage of each socket address (protocol/network address/port) is normally permitted
ERROR   [MainThread] main: Emulator startup failed: [WinError 10048] Only one usage of each socket address ...

# Configuration errors (exit code 2)
ERROR   [MainThread] main: Configuration error: Config file not found: ...\nope.yaml
ERROR   [MainThread] main: Configuration error: No emulator implementation for ammeter(s): fluke (known: greenlee, entes, circutor)

# Wrong command (the original main.py's short command), from the client API
WARNING Ammeters.GreenleeAmmeter: Unknown command b'MEASURE_GREENLEE' from ('127.0.0.1', 19312)
AmmeterProtocolError: 127.0.0.1:19311 rejected command b'MEASURE_GREENLEE': ERROR: unknown command
```

---

## 6. Requirement Coverage Status

| Req | Item | Status | Where |
|---|---|---|---|
| PRE-1 | Read the README | ✅ | README inaccuracies fixed (R1) |
| PRE-2 | `main.py` works and returns data | ✅ | §3; `collect_measurements()` returns `{ammeter: [float, ...]}` |
| PRE-3 | Document installed libraries | ✅ | §4.2, README |
| CON-1 | Use existing infrastructure; explain fixes | ✅ | §3.2 fix log; formulas and protocol unchanged |
| CON-2 | Minimize dependencies | ✅ | §4 (6 → 1) |
| CON-3 | Cross-platform | 🟡 | Design measures in place (D4, D5, D9, D11); verified on Windows. CI matrix in Phase 2. |
| CON-4 | Clear, readable code | 🟡 | English comments, typed signatures, docstrings; linting in Phase 2 |
| EVA-3 | Error handling | 🟡 | Transport and lifecycle done; sampling-level handling in later phases |
| BON-3 | Configuration-driven | 🟡 | Device contract and timeouts config-driven; sampling and analysis to follow |
| API, SAM, ANA, RES, ACC, BON-1/2 | Framework features | 🔜 | Phases 3+ |
| DEL-1..4 | Deliverables | 🟡 | README + this document started; sample results with the framework |

---

## 7. Known Limitations and Next Steps

**Known limitations (by design, documented):**
- The emulator serves one client at a time, and an idle client delays others by up to `connection_timeout_seconds`. That is acceptable for a single analysis station. A threaded server (`socketserver.ThreadingTCPServer`) is the upgrade path if parallel clients are needed.
- On Windows, a connection to a port nobody listens on takes about 2 s to fail (the OS retries). Set `connect_timeout` to bound it.
- CIRCUTOR's output omits the Rogowski scale factor (§1.3, point 6).
- Readings are independent random draws, so time-series analysis will show noise, not signal dynamics.

**Next: Phase 2, tests.** A pytest suite (unit → component on OS-assigned ports → end-to-end), with `smoke` / `sanity` / `regression` markers. Every fix in §3.2 gets a regression test, and statistical checks of each device against the theoretical values in §1.2.
