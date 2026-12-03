# Ammeter Testing Framework: Solution Documentation

This document records what was built, what was fixed, and **why**: the conceptual, architectural and technical reasoning behind every decision. Each phase is a tagged, reviewable set of commits.

| Phase | Scope | Status |
|---|---|---|
| 1 | Make the system work (PRE-2), minimize dependencies (PRE-3), harden the emulator infrastructure | ✅ Done (tag `phase-1`) |
| 2 | Problem statement 1–4: unified API and reporting, sampling, analysis, result management; test suite; CI with Allure and a GitHub archive | ✅ Done |
| 3 | Bonus challenges: error simulation, configuration-driven scenarios, visualization, accuracy assessment | ✅ Done |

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

## Design at a Glance (DEL-4, brief)

The one-page version. The rest of this document gives the evidence and reasoning behind each point.

1. **The README is the device contract, and config is its single source.** Ports, commands and ranges live only in `config/config.yaml`. Contract drift between three places was why nothing worked originally.
2. **The existing emulators are fixed, not rewritten.** Formulas and the wire protocol are unchanged; 17 defects are fixed and each is logged with its root cause (§3.2).
3. **One interface for every device.** `Ammeter.read() -> float`. Device differences are data, not code, so a fourth device is a config entry. The skeleton's `run_test(ammeter_type) -> Dict` is kept.
4. **One result schema for every device.** Statistics, timing, consistency, range and named checks are rendered the same way in the console, JSON, the archive and Allure.
5. **Sampling on absolute deadlines.** Any two of count, duration and frequency define the third. A precise sleep defeats OS timer coalescing, and timing quality (achieved Hz, jitter) is measured in every run instead of assumed.
6. **Statistics that fit the data.** Sample std, Student-t CI and robust percentiles, because Greenlee's readings are strongly skewed. Undefined metrics are `None`, never a crash.
7. **Verdicts that explain themselves.** Configurable checks produce `passed` / `degraded` / `failed` / `aborted`, each with a reason.
8. **A plain-file archive.** JSON and CSV with an append-only index: zero dependencies, readable, publishable. Run IDs are time-sortable and globally unique.
9. **GitHub as the archive.** Allure gives the single-run view and history trends, the `gh-pages` data branch is the permanent archive, and each CI run keeps its artifacts.
10. **One runtime dependency (PyYAML).** Fewer installs, less supply-chain exposure (CON-2).
11. **Bonus challenges, all delivered (Phase 3).** Error simulation through a fault-injecting proxy, test scenarios defined in config (including negative tests), charts from a validated palette, and accuracy measured against a known reference with an explainable reliability ranking.
12. **Tests built in.** Injected clock, seeds and OS-assigned ports keep the suite deterministic. The smoke, sanity and regression layers run on Windows, Linux and macOS.

## Deliverables Checklist

| Deliverable | Where | Status |
|---|---|---|
| DEL-1 Complete Python implementation | `src/`, `Ammeters/`, `main.py`, `run_tests.py` | ✅ core (Phases 1–2) and every bonus challenge (Phase 3) |
| DEL-2 README with usage instructions | `README.md` | ✅ |
| DEL-3 Sample test results | `sample_results/` (seeded session, list, compare); live [archive](https://ngavishtech.github.io/Ammeter-Testing-Exercise/) and [Allure report](https://ngavishtech.github.io/Ammeter-Testing-Exercise/allure/) | ✅ |
| DEL-4 Brief documentation explaining design decisions | This section (brief) + §2.3 decision record (full) | ✅ |
| PRE-3 Libraries installed, listed in the final documentation | §4, README | ✅ |
| CON-1 Each fix explained | §3.2 fix log | ✅ |

---

## Contents
1. [Understanding the Problem](#1-understanding-the-problem)
2. [Architecture Concept](#2-architecture-concept)
3. [Phase 1: Making the System Work (PRE-2)](#3-phase-1-making-the-system-work-pre-2)
4. [Dependencies (PRE-3)](#4-dependencies-pre-3)
5. [Phase 2: The Problem Statement, Item by Item](#5-phase-2-the-problem-statement-item-by-item)
6. [Phase 3: Bonus Challenges](#6-phase-3-bonus-challenges)
7. [Test Strategy and Suite](#7-test-strategy-and-suite)
8. [What the System Produces: Output Examples](#8-what-the-system-produces-output-examples)
9. [Requirement Coverage Status](#9-requirement-coverage-status)
10. [Known Limitations and Next Steps](#10-known-limitations-and-next-steps)
11. [Operating Guide: Configuration, CI and Charts](#11-operating-guide-configuration-ci-and-charts)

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

Theoretical means are derived from the input distributions: E[V/R] = E[V]·E[1/R] = 5.5 · ln(1000)/99.9; E[B·K] = E[B]·E[K]; E[ΣV·dt] = 10 · E[V] · E[dt]. They are verified automatically: a test checks that each theoretical mean lies within the 99.9 % confidence interval of 20,000 readings.

### 1.3 What this means for testing
These observations shape every later design decision:

1. **The interface is a contract, and the contract must be single-sourced.** A device is defined by host, port, command and response format. The original code had three conflicting versions of that contract: the README, `main.py` and the CIRCUTOR emulator. That conflict was the main reason nothing worked. The README is treated as the authoritative contract, and `config/config.yaml` is the single place the code reads it from.
2. **A device's "truth" is a distribution, not a value.** Each reading is an independent random draw, so tests cannot assert exact values. They assert **ranges** (every reading within the device's physical bounds) and **distribution properties** (sample mean consistent with the theoretical mean). Reproducibility comes from seeding.
3. **The three meters do not measure a common quantity.** Their readings come from independent random inputs in ranges that differ by about 2,000×. Comparing them is meaningful only through **scale-free metrics** (for example, coefficient of variation) and **conformance to each device's own model**. Real *accuracy*, meaning closeness to a true value, requires a known reference. That is the planned accuracy phase (ACC-2).
4. **Distribution shapes differ.** Greenlee's V/R is strongly right-skewed (median ≈ 0.10 A against a mean ≈ 0.37 A, coefficient of variation > 200 %). Mean and standard deviation alone describe it poorly, so robust statistics (median, IQR, percentiles) are always reported alongside them.
5. **Timing is a quality attribute of the test system itself.** Each reading costs one TCP round trip (≈ 0.3–1 ms on loopback), which sets the upper bound for sampling frequency (SAM-3/4). Phase 1 found and removed a hidden 15 ms per-reading penalty (B14).
6. **CIRCUTOR's unit is a simplification.** A real Rogowski coil outputs v = M·dI/dt, so I = (1/M)∫v dt. The emulator omits the 1/M scale, so its output is strictly V·s. It is kept unchanged (CON-1) and documented here.

---

## 2. Architecture Concept

### 2.1 Guiding principles

| Principle | What it means here | Why |
|---|---|---|
| **Contract-first, single source of truth** | Ports, commands, ranges and plans live only in `config/config.yaml`. | The original failure was contract drift. One source removes that class of bug, and adding a device becomes a config change (EVA-2, BON-3). |
| **Minimal, documented change to existing infrastructure** | Emulator formulas and the wire protocol are unchanged. Only defects were fixed, each one logged in §3.2. | CON-1. Reviewers can verify each change against the original commit. |
| **Fail loudly, never silently** | Typed exceptions, explicit `ERROR` replies, named acceptance checks, distinct exit codes. | In a test system, a silent failure is worse than a crash because it produces false confidence. The original code failed silently in three ways. |
| **Measure, don't assume** | Every slot records scheduled time, actual start and latency. Timing quality is part of every report. | "Ensure precise timing" (SAM-4) is only credible when it is measured and reported. |
| **Testability by design** | Injected clock, seedable RNG, OS-assigned ports, readiness and stop hooks. | Deterministic, parallel-safe tests without fixed sleeps. Built into the design rather than retrofitted. |
| **Standard library first** | Runtime needs only PyYAML. | CON-2: fewer install problems across platforms and less supply-chain exposure. |
| **Cross-platform by default** | `127.0.0.1`, `pathlib`, UTF-8-safe output, OS-specific socket options, LF line endings, CI on 3 OSes. | CON-3. Two Phase 1 defects (B3, B14) were Windows-only. |
| **Layers with one direction of dependency** | devices → sampling → analysis → storage → reporting, joined by the façade. | Each layer is replaceable and testable alone. Only `devices` knows about sockets, so real hardware needs no change elsewhere. |

### 2.2 Component view

```mermaid
flowchart TB
  CLI["run_tests.py / main.py<br>CLI, exit codes"] --> FW
  CFG[("config/config.yaml")] --> FW
  FW["AmmeterTestFramework<br>(façade: run_test / run / run_all)"]
  FW --> REG["devices: registry + Ammeter.read()"]
  FW --> EM["emulation: EmulatorManager"]
  FW --> SMP["sampling: SamplingPlan + deadline Sampler"]
  SMP --> REG
  REG <-->|TCP| EMU["Ammeters/ emulators<br>(existing infrastructure)"]
  EM --> EMU
  FW --> AN["analysis: statistics, timing,<br>consistency, acceptance verdict"]
  FW --> ST["storage: ResultStore<br>run ID, metadata, index, compare, merge"]
  FW --> RP["reporting: console / JSON"]
  ST --> GH["CI: Allure report + gh-pages archive"]
```

| Layer | Module | Responsibility | Requirements |
|---|---|---|---|
| Models | `src/core/models.py` | One result schema for every device | API-2 |
| Devices | `src/devices/` | `Ammeter.read() -> float`; registry and validation from config; retry policy | API-1, EVA-3 |
| Emulation | `src/emulation/manager.py` | Start, readiness, stop; OS-assigned ports | PRE-2, EVA-3 |
| Sampling | `src/sampling/` | Count / duration / frequency resolution; deadline scheduling; per-slot timing | SAM-1..4 |
| Analysis | `src/analysis/` | Statistics, timing quality, consistency, verdict | ANA-1..4, ANA-B2 |
| Storage | `src/storage/` | Run ID, metadata, index, retrieval, comparison, archive merge | RES-1..3 |
| Reporting | `src/reporting/console.py` | Run report, cross-device table, list, comparison | API-2, EVA-4 |
| Façade | `src/testing/test_framework.py` | The unified testing interface | API-1, API-2 |
| CLI | `run_tests.py`, `main.py` | Human and CI entry points | EVA-4, BON-3 |
| CI | `.github/workflows/ci.yml` | Gates, OS matrix, Allure, publication | CON-3, RES-3 |

### 2.3 Decision record

| ID | Decision | Alternatives considered | Why this one |
|---|---|---|---|
| D1 | **The README is the contract.** Fix the CIRCUTOR emulator's command and align ports to 5000–5002. | Make the client send `-current`; keep `main.py`'s ports | The README is the published interface. Since commands live in config, the other interpretation is a one-line config change. |
| D2 | **Keep the wire protocol; add an `ERROR` reply and a client half-close.** | Newline-framed protocol; JSON messages | Backward compatible. The half-close is standard TCP and gives an unambiguous end of request. |
| D3 | **Per-instance `random.Random(seed)`** | Global RNG; seed only in tests | Independent, reproducible sequences. The global RNG re-seeded from a 15.6 ms clock produced 9 unique values out of 5,000. |
| D4 | **Blocking connect + send/receive timeout; optional `connect_timeout`** | Timeout on the whole connection | A connect timeout adds ≈ 15 ms per reading on Windows and would cap sampling near 60 Hz. Measured: 0.32 ms median without it. |
| D5 | **`logging` instead of `print`; results to stdout, logs to stderr** | Keep prints | Thread-safe, levelled and pipeable. A `print` of `Ω` crashed a server thread (B3). |
| D6 | **Config-driven registry**; unknown names fail before anything starts | Hard-coded tuples | One contract, early and clear errors. |
| D7 | **Readiness event instead of `sleep(5)`** | Fixed sleep; probing the port | Fast, deterministic, and it reports why a start failed. |
| D8 | **Distinct exit codes** (0 / 1 / 2 / 3) | Always 0 | CI and scripts can tell test failures from configuration and infrastructure failures. |
| D9 | **OS-specific socket options** | Same option everywhere | `SO_REUSEADDR` on POSIX for quick restarts; on Windows it would allow port hijacking, so `SO_EXCLUSIVEADDRUSE` is used instead. |
| D10 | **PyYAML only at runtime** | numpy, scipy, pandas, seaborn, matplotlib | Nothing used them; the standard library covers the rest (§4). |
| D11 | **`.gitattributes` with LF normalization** | Each developer's `core.autocrlf` | Identical diffs on every OS. |
| D12 | **Keep the skeleton's façade** `AmmeterTestFramework.run_test(ammeter_type) -> Dict` | New API from scratch | The skeleton states the intended interface. Honoring it keeps the solution recognizable; `run()` / `run_all()` add typed results. |
| D13 | **The sampling triad is resolved in one place** (any two parameters define the third) | Pick one parameter as primary | The spec asks for all three. One resolver means sampler, reports and archive always describe the same plan, and conflicts fail before sampling starts. |
| D14 | **Absolute deadlines on `perf_counter` + recorded jitter** | Sleep a period after each read | Relative sleeping drifts by the request latency on every slot. Absolute deadlines don't, and recording jitter proves it. |
| D15 | **Overrun policy `skip` by default** (record missed slots) | Always catch up (burst) | A burst of back-to-back reads distorts the effective rate and hides the problem. Recording missed slots is honest reporting. `catch_up` remains available. |
| D16 | **Retry connection errors only, never protocol errors** | Retry everything; never retry | Connection errors can be transient. A garbage reply is deterministic, and retrying would only hide it. |
| D17 | **Sample std (n-1), Student-t CI, linear-interpolation percentiles, robust metrics** | Population std; normal CI; mean/std only | Readings are a sample of the device's behavior. t-intervals are right for small n. Robust metrics are required by the skewed Greenlee distribution. |
| D18 | **Verdict = named, configurable checks** (passed / degraded / failed / aborted) | Boolean pass/fail; hard-coded thresholds | Every verdict explains itself. Thresholds differ between a lab and a noisy CI runner, so they live in config. "Degraded" separates "within tolerance" from "perfect". |
| D19 | **Archive as plain JSON/CSV with an append-only index** | SQLite; pandas/parquet | Zero dependencies, human-readable, diff-able and publishable as static files on GitHub Pages. The `ResultStore` interface allows a SQLite backend later. |
| D20 | **Run ID = UTC timestamp + device + uuid8** | Counter; plain UUID | Sortable by time, readable at a glance, unique across machines and parallel CI jobs. |
| D21 | **GitHub archive = `gh-pages` branch** (Allure report + `data/` archive + landing page) + **per-run Actions artifact** | External database or dashboard service | Free, versioned (every publication is a commit on the data branch) and viewable without tooling. Allure gives the single-run view and pass/fail and duration trends. The archive gives measurement trends, attached to Allure and shown on the landing page. |
| D22 | **Device acceptance runs are pytest tests** | Separate reporting script | One mechanism yields Allure results, history, attachments and CI gating for both the framework's own tests and the device runs. |
| D23 | **Python 3.11+ supported** | Claim 3.9+ | 3.9 and 3.10 are end-of-life. Only versions that CI actually tests are claimed. |
| D24 | **Test isolation from the CI archive + tag-filtered publishing** | Trust every test to pass its own directory | Found in the first CI run: `AMMETER_RESULTS_DIR` (set for device runs) overrode the integration tests' temporary archive, so their runs were published. Two independent safeguards now prevent it. |
| D25 | **Test failures become GitHub annotations** (conftest hook, no plugin) | Read raw logs | The failing test, file, line and message appear on the run and pull request, and through the public API. |
| D26 | **Precise sleep (chunked sleep + final spin) in the real clock** | Plain `time.sleep`; full busy-wait | Plain sleep oversleeps by tens of ms on macOS (timer coalescing). A full busy-wait burns a CPU core. 1 ms chunks keep every OS timer short, so it can't be delayed much, at 3–5 % CPU while waiting. |
| D27 | **CI hygiene gate: no action may run on a deprecated Node.js runtime** | Fix warnings when noticed | GitHub only warns about deprecated runtimes (`upload-artifact@v5` still ran on node20). A smoke-gate script reads each action's `action.yml` and fails CI, so runs stay warning-free. |
| D28 | **Error simulation as a fault-injecting TCP proxy** with named, seeded profiles that count what they inject | Faulty emulator subclasses; mocking the client | Faults travel the real network path through every layer, the emulators stay untouched (CON-1), the proxy works in front of real hardware, and injected counts make the framework's handling provable. |
| D29 | **Test scenarios as config, with expected verdicts** | Test cases in code; CLI recipes in docs | A reviewer reads the test definitions without reading code; adding a test is a config change; `expect` makes negative tests first-class; device tests and the published acceptance run are generated from the same definitions. |
| D30 | **Charts as small multiples with entity colors from a validated palette; matplotlib as an optional extra** | seaborn/plotly; charts always on; dual-axis panels | One mature library, already the standard; static PNGs work in Allure, the archive and Pages; optional, so the core stays one dependency (CON-2). Validated colors and the no-dual-axis rule keep the charts honest and readable. |
| D31 | **Versioned Allure reports (`/reports/<build>/`, newest 20) + `/allure/` as latest; build number in asset URLs** | Overwrite one report; rely on browser cache expiry | Found in review: Allure gives results new IDs on every generation, so links into a regenerated report returned 404, and cached chart images showed the previous publication. Versioned reports keep every link valid; versioned asset URLs make each publication visible immediately. |
| D32 | **Accuracy = reference bench (errors in % of a known current) + real runs; reliability = weighted score with materiality floors** | Compare raw readings across devices; rank by real-run CV; plain min-max scoring | The devices share no truth and their ranges don't overlap, so only a known reference gives accuracy, and only % errors compare across devices. Emulator CV is signal spread, not instrument noise. Floors keep the ranking stable against immaterial differences. |
| D33 | **macOS tested on one Python version (3.13)** | Full 3 × 2 matrix | GitHub queues macOS runners under load; a job waited over 5 minutes for a runner and had to be cancelled. One macOS job halves that exposure while every OS and every supported Python version is still tested. |

---

## 3. Phase 1: Making the System Work (PRE-2)

### 3.1 Why the original `main.py` did not work
`main.py` started the emulators, but the request lines were commented out. Uncommented, they sent **short commands** (`b'MEASURE_GREENLEE'`) while each server compares against the **full command** by exact match. On a mismatch the server closed the connection **without replying**, so all three calls printed `No data received.` Even with the full commands, three more defects stood in the way:
- CIRCUTOR rejected its documented command.
- Greenlee's server thread crashed on Windows the first time it printed `Ω` to a non-UTF-8 console.
- The client printed values instead of returning them.

### 3.2 Fix log
Each row was reproduced before the fix and is now covered by an automated regression test (§7). Severity: 🔴 blocker · 🟠 major · 🟡 minor.

| # | Sev | File | Problem | Root cause | Fix |
|---|---|---|---|---|---|
| B1 | 🔴 | `main.py` | Requests sent short commands, so nothing came back | Commands didn't match the exact-match check | Full commands, read from config |
| B2 | 🔴 | `Circutor_Ammeter.py` | Documented command rejected | Emulator expected an extra ` -current` suffix | Aligned with the README (D1) |
| B3 | 🔴 | `Greenlee_Ammeter.py` | Server thread died with `UnicodeEncodeError` | `print` of `Ω` to a cp1252 stdout killed the daemon thread silently | ASCII log text via `logging`; entry points reconfigure stdout/stderr to UTF-8 |
| B4 | 🟠 | `main.py` | Ports 5001–5003 contradicted the README's 5000–5002 | Drift | Ports from config |
| B5 | 🟠 | `client.py` | Returned `None`; no timeout; single `recv` | Demo code | Returns `float`; reads to EOF; timeout; typed errors |
| B6 | 🟠 | `main.py` | `time.sleep(5)` as startup synchronization | Race-prone; hid failures | `wait_until_ready()` (D7) |
| B7 | 🟠 | `base_ammeter.py` | Correlated, non-reproducible readings | Global RNG re-seeded per instance | Per-instance `random.Random(seed)` (D3) |
| B8 | 🟠 | `base_ammeter.py` | Unknown command gave a silent close | No else branch | `ERROR: unknown command` reply |
| B9 | 🟠 | `base_ammeter.py` | An idle client blocked the server indefinitely | No timeout | Per-connection timeout |
| B10 | 🟡 | `base_ammeter.py` | Command split across TCP segments was rejected | Single `recv` | Reads until complete; trailing newline accepted |
| B11 | 🟡 | `base_ammeter.py` | No shutdown; bind errors invisible | Infinite daemon loop | `stop()`, `startup_error`, socket options (D9) |
| B12 | 🟡 | `base_ammeter.py` | Bound to `'localhost'` | Name resolution, IPv6 | `127.0.0.1`, configurable |
| B13 | 🟡 | emulators | Interleaved `print` output | No logging | `logging` with thread names |
| B14 | 🟠 | `client.py` | ≈ 15 ms per reading on Windows | Connect timeout uses `select()` on the timer tick | Blocking connect + I/O timeout (D4) |
| B15 | 🟡 | `client.py` | A prefix of a valid command waited 2 s | Server can't know more bytes aren't coming | Client half-close (D2) |
| B16 | 🟡 | `base_ammeter.py` *(found by the Phase 2 tests)* | An oversized request (> 4 KB) got "connection reset" instead of `ERROR` | Closing a socket with unread input makes TCP send RST | Half-close and bounded drain before closing |
| B17 | 🟠 | `src/sampling/clock.py` *(found by CI on macOS)* | Slot starts 40–70 ms late on macOS runners; at 50 Hz slots were missed | macOS coalesces timers: a 90 ms `time.sleep` returned tens of ms late, and the slack grows with the requested duration | Precise sleep: 1 ms chunks + 1 ms final busy-wait. CI on macOS: 5 ms chunks still slipped ~10 ms (median), hence 1 ms. Locally: overshoot 0.39 ms → 0.002 ms at 3–5 % CPU while waiting (D26) |
| B18 | 🟡 | `client.py` *(found by error simulation)* | Error messages could contain non-ASCII characters from a garbled reply and crash a caller printing them on a non-UTF-8 console | Replies were quoted with `repr()`, which keeps non-ASCII text | Device replies are quoted with `ascii()` in every error message |
| F1 | 🔴 | `test_framework.py` | `NameError: Dict` | Missing import | Import added |
| F2 | 🔴 | environment | `ModuleNotFoundError: yaml` | Nothing installed | venv + trimmed requirements |
| F3 | 🟠 | packages | No `__init__.py` files | Implicit namespace packages | Added |
| F4 | 🟠 | `examples/run_tests.py` | `run_test()` without its argument | Bug | Rewritten as a working API example |
| F5 | 🟠 | `logger.py` | Logs went nowhere | No handler | File + console handlers |
| F6 | 🟠 | `config.yaml` | Everything `NULL` | Skeleton | Complete, validated configuration |
| F7 | 🟡 | `config.py` | Working-directory path; no errors | – | Project-root fallback, UTF-8, `ConfigError` |
| F8 | 🟡 | 3 files | Hebrew comments | – | English (CON-4) |
| F9 | 🟡 | repository | Not versioned | – | Git, `.gitignore`, `.gitattributes` |
| R1 | 🟡 | `README.md` | Wrong file names and locations; no usage | Out of date | Rewritten |

---

## 4. Dependencies (PRE-3)

| Package | Original `requirements.txt` | Used? | Now | Reason |
|---|---|---|---|---|
| PyYAML | ✓ | Yes | **Runtime** | The configuration is YAML; the standard library has no parser. |
| numpy | ✓ | No | Removed | `statistics` covers every metric exactly at these sample sizes. |
| scipy | ✓ | No | Removed | Heavy; formal hypothesis tests are not needed for Phase 2. |
| pandas | ✓ | No | Removed | `csv` / `json` cover the archive. |
| seaborn | ✓ | No | Removed | Styling layer that pulls in pandas. |
| matplotlib | ✓ | No | **Optional extra** (`requirements-viz.txt`) | Charts (§6.3). The framework runs without it. |
| pytest, pytest-timeout, allure-pytest | – | – | **Development only** (`requirements-dev.txt`) | Test runner, hang protection, Allure results. |

**Result: runtime 6 packages → 1** (CON-2).

**Libraries installed:**

| Library | Version | Scope |
|---|---|---|
| PyYAML | 6.0.4 | runtime |
| matplotlib | 3.11.2 (+ numpy, pillow, contourpy, cycler, fonttools, kiwisolver, pyparsing, python-dateutil as dependencies) | optional extra (`requirements-viz.txt`) |
| pytest | 8.4.2 | development |
| pytest-timeout | 2.4.0 | development |
| allure-pytest | 2.16.2 (+ allure-python-commons, attrs, pluggy, iniconfig, packaging, colorama, Pygments as dependencies) | development |

Environment: Python 3.12.4, Windows 11, isolated venv. Supported: Python 3.11+ (CI: 3.11 and 3.13 on Windows and Linux, 3.13 on macOS). The Allure command-line tool (Java) runs only in CI.

---

## 5. Phase 2: The Problem Statement, Item by Item

### 5.1 Unified measurement API (API-1)
**What:** every device is used through one interface, `Ammeter.read() -> float`. The device contract (`AmmeterSpec`: name, host, port, command, unit, expected range, method) comes from `config/config.yaml` and is validated when loaded. Typical errors are a missing port or command, an invalid port, an inverted range or a duplicate port.

**How it supports the three types:** `SocketAmmeter` implements the emulators' TCP protocol for all three devices. The difference between Greenlee, ENTES and CIRCUTOR is *data* (port, command, range), not code. Adding a fourth device with the same protocol is a YAML entry, and a test proves it. A different transport (serial port, Modbus, a real meter's SDK) is a new `Ammeter` subclass registered in `build_ammeters()`. Nothing above the device layer changes.

**Why:** the evaluation weighs flexibility and extensibility (EVA-2, EVA-5). Putting per-device knowledge in data instead of classes is the most flexible option that stays simple. The retry policy (D16) lives here because only this layer knows what a "transient" failure is.

### 5.2 Consistent result reporting (API-2)
**What:** every run, for every device, produces the same `RunResult`:

| Part | Content |
|---|---|
| `run_id`, `ammeter`, `status` | identity and verdict (`passed` / `degraded` / `failed` / `aborted`) |
| `summary.statistics` | count, mean, median, std, min, max, range, CV, SEM, 95 % CI, p05/p25/p75/p95, IQR, outliers |
| `summary.timing` | slots, ok, connection/protocol errors, missed, success rate, planned vs achieved Hz, latency and jitter (mean/p95/max) |
| `summary.consistency` | drift, half-to-half change, control-chart violations |
| `summary.range` | expected range, out-of-range count and positions |
| `checks` | named acceptance checks with pass/fail and a readable explanation |
| `samples` | every slot (schedule, start, latency, value, status, error) |
| `metadata` | spec, plan, timestamps, environment, git commit, CI context, seed, tags, config snapshot and hash |

The same structure is rendered as a console report, a cross-device summary table, JSON (`--json`), archive files and Allure attachments. Numbers use 6 significant digits because the devices differ by about 2,000× in magnitude.

### 5.3 Measurement sampling (SAM-1..4)
**Configurable parameters (SAM-1..3):** the three parameters are linked (count = duration × frequency), so they are resolved together:

| Given | Derived | Rule |
|---|---|---|
| count + frequency | duration = count / f | |
| duration + frequency | count = ⌊duration · f⌋ | a partial slot is not sampled |
| count + duration | f = count / duration | |
| all three | – | must agree within ±1 sample, otherwise `SamplingConfigError` |
| fewer than two, or invalid values | – | `SamplingConfigError` with the reason |

The frequency ceiling is 1000 Hz, because one TCP round trip per reading bounds the real rate. CLI options `-n` / `-d` / `-f` replace the whole set, so they never conflict with the values in config. Give two of them; one alone is a usage error (exit 2) with a hint.

**Precise timing (SAM-4):**
- **Absolute deadlines:** slot *i* is scheduled at `t0 + i/f` on `time.perf_counter()` (monotonic, high resolution). Request latency never accumulates into drift (D14). A test runs 1,000 slots with 30 ms requests and checks the last slot starts exactly on time.
- **Precise sleep:** `time.sleep` may return late because operating systems coalesce timers. CI showed 40–70 ms on macOS runners. The clock waits in short chunks and busy-waits only the final millisecond (B17, D26).
- **Overrun:** a slot a full interval late is recorded as `missed` (policy `skip`, D15); a slot that is only partly late is read and its lateness appears as jitter.
- **Measured, not assumed:** each slot stores scheduled time, actual start and latency. Reports show achieved frequency, frequency error and jitter p95. Typical local result: 10 Hz planned, 9.999 Hz achieved, jitter p95 ≈ 0.6 ms.
- **Robust collection:** a failed reading is recorded with its status and the run continues. Ctrl+C returns partial results marked `aborted`.
- **Testable:** the clock is injected. Unit tests use a fake clock (deterministic, zero real time); component tests check the real clock against a live emulator.

### 5.4 Result analysis (ANA-1..4, ANA-B2)
**Required metrics (ANA-1..4):** mean, median, standard deviation, minimum and maximum, computed with the standard library `statistics` module.

**Additional metrics and why:**

| Metric | Why |
|---|---|
| CV (std / mean) | Scale-free spread, the only fair way to compare devices 2,000× apart |
| SEM and Student-t 95 % CI | How precisely the mean is known from *n* readings |
| p05 / p25 / p75 / p95, IQR, Tukey outliers | Robust description of skewed data (Greenlee) |
| Timing metrics | Data-collection quality is part of the result (SAM-4) |
| Consistency (bonus ANA-B2): least-squares drift, half-to-half change, Shewhart ±3σ violations | Is the device stable over the run? |

**Conventions:**
- Sample std (n-1).
- Percentiles by linear interpolation, verified against `statistics.quantiles(method="inclusive")`.
- Failed or missed samples are excluded from value statistics but counted in timing.
- Undefined metrics (n = 0 or 1, zero mean) are `None`, never an exception.

**How to read the numbers on emulator data:**
- The emulators produce *independent random draws*. Drift and half-to-half values over 20 readings therefore reflect noise, not real trends; they become meaningful on real signals or with large *n*.
- The Student-t CI assumes roughly normal data. For Greenlee's skewed V/R at n = 20 it can even reach below zero (sample: [−0.006, 0.49] A). Median and IQR describe that device better.
- Bootstrap intervals are a planned refinement in the accuracy phase.

### 5.5 Run verdict
`testing.acceptance` in config defines the checks:
- minimum success rate (default 95 %);
- minimum valid samples (2, needed for std and CI);
- all readings within the device's expected range;
- optional maximum frequency error and maximum jitter p95.

Each check reports pass/fail with an explanation, for example `100.0% of 20 slots OK (min 95%); 0 connection, 0 protocol, 0 missed`. The verdict is `failed` if any check fails, `degraded` if all pass but some slots failed, `aborted` on Ctrl+C, and `passed` otherwise (D18).

### 5.6 Result management (RES-1..3)
- **Unique identification (RES-1):** `20261203T074650315Z_entes_b36b4a2f` = UTC timestamp to the millisecond + device + 8 random hex digits (D20).
- **Metadata (RES-2):** `metadata.json` per run. It deliberately excludes host and user names.
- **Easy retrieval and comparison (RES-3):**
  - `index.jsonl` holds one line of key metrics per run.
  - `list` filters by device, status and limit; `show` displays one run, optionally with every sample.
  - `history` returns one device's runs in time order, for trends.
  - `compare` puts runs side by side with the % change against a baseline.
  - The same functions are available in Python (`ResultStore`) and on the command line.
- **Archive layout:** `runs/<run_id>/{metadata.json, summary.json, samples.csv}` + `index.jsonl`. Writes are atomic (temp file + rename), corrupt index lines are skipped, and saving the same run twice is refused.
- **Merging archives:** `merge_from()` / `run_tests.py archive --into DIR` copies only new runs, optionally only those with a given tag. CI publishes with `--tag acceptance`, so only device acceptance runs reach the GitHub archive, never runs created by the framework's own tests.
- **Archive location precedence:** explicit `results_dir` argument (or CLI `--results-dir`) > environment variable `AMMETER_RESULTS_DIR` > `result_management.results_dir` in config. Tests that are not device runs remove the environment variables, so they always use their own temporary archive (D24).

### 5.7 GitHub archive, Allure report and trends
```mermaid
flowchart LR
  P[push / nightly / manual] --> S[smoke gate]
  S --> M["regression matrix<br>3 OS x Python 3.11 / 3.13"]
  S --> R["report job"]
  R --> T["pytest incl. device runs<br>--alluredir"]
  GP[("gh-pages<br>data/ + allure/history")] -->|restore history and archive| T
  T --> A["Allure report<br>(with history)"]
  T --> ART["Actions artifact per run<br>results + allure-results + report"]
  A --> PUB["publish to gh-pages:<br>/allure  /data  /index.html"]
  T -->|merge new runs| PUB
```

| Need | Where |
|---|---|
| **Permanent report links** | `/reports/<build>/`: every CI build keeps its own Allure report (newest 20). Allure assigns new result IDs each time a report is generated, so links into a regenerated `/allure/` would break; versioned reports keep deep links and Allure history entries working (D31) |
| **Single view of a run** | Allure report `/allure/`: every test with steps and attachments; device runs show their report, summary, samples CSV, metadata and each check as a step |
| **Trends** | Allure's own widgets (pass/fail history, durations), kept across runs by restoring `history/` from the previous publication. **Measurement trends** (mean, std, CV, success over the last 20 runs) are attached to each device test and shown on the landing page |
| **Per-run artifact** | The Actions artifact `test-run-<N>` (results, raw Allure results, report), kept 30 days |
| **Permanent archive** | `gh-pages/data/`: every published run, cumulative. Each publication is a commit, so the branch history is itself versioned |
| **Landing page** | `/index.html`: latest run per device and per-device trend tables read from `data/index.jsonl`, with links to each run's files |

**Caching:** GitHub Pages caches files for about 10 minutes. The landing page requests the charts, the archive index and the report list with the build number in the URL (`?v=<build>`), so a new publication is never hidden behind a cached image.

**One-time setup:** in the GitHub repository, open **Settings → Pages → Build and deployment → Deploy from a branch**, then select `gh-pages` and `/ (root)`. The branch is created by the first CI run on `main`.

---

## 6. Phase 3: Bonus Challenges

### 6.1 Error simulation (BON-1)
**What:** a **fault-injecting TCP proxy** (`src/emulation/faults.py`) sits between the framework and a device and decides, per request, whether to forward it or inject a fault:

```mermaid
flowchart LR
  FW[Framework] -->|TCP| FP["FaultProxy<br>profile + seed"]
  FP -->|"forward (most requests)"| EMU["Emulator or real device"]
  FP -.->|"inject: timeout, reset, drop, ERROR,<br>garbage, NaN, spike, delay, outage"| FW
```

| Fault | What the proxy does | What the framework must record |
|---|---|---|
| `delay_ms` (+ jitter) | waits before replying | higher latency; jitter or missed slots if close to the interval |
| `timeout` | keeps the connection silent | `connection_error` (client timeout) |
| `reset` | aborts the connection (TCP RST) | `connection_error`; recovered by a retry if enabled |
| `outage` | resets every request in a window | a block of `connection_error` slots |
| `drop` | closes without a reply | `protocol_error` (empty response) |
| `error` | replies `ERROR: simulated fault` | `protocol_error` (rejected) |
| `garbage` / `nan` | replies non-numeric bytes / `nan` | `protocol_error` (non-numeric / non-finite) |
| `spike` | multiplies the real reading | valid reading, flagged out of range or as an outlier |

**Why a proxy rather than faulty emulators or mocks:**
- **Real network path:** faults travel the real path (real timeouts, resets and corrupted bytes), so the transport, retry, sampler, analysis and verdict layers are all exercised end to end.
- **No emulator change:** the existing emulators stay untouched (CON-1).
- **Works against real hardware:** the same proxy can sit in front of a real meter.
- **Verifiable:** the proxy counts every fault it injects, so tests can prove the framework classified each one correctly.

**Configuration-driven:** `error_simulation` in `config.yaml` defines named, validated profiles (`flaky_network`, `corrupted_data`, `spikes`, `outage`, `slow_device`) and which ammeter gets which (`apply`, or `all`). Enable it in config, or per run: `python run_tests.py run -a entes --faults corrupted_data`. Faults are seeded, so a failing scenario can be replayed exactly. Each run records the profile, its settings and the injected counts in `metadata.error_simulation`, the report adds a `Faults` line, and the run is tagged `faults:<profile>`.

**Proof (device-layer tests, visible in Allure under "Error simulation"):** for every profile, the number of `connection_error` slots equals the injected timeouts + resets + outages, the number of `protocol_error` slots equals the drops + errors + garbage + NaN replies, and out-of-range readings equal the injected spikes. Each profile also gets the expected verdict. A further test shows one retry absorbing most resets. These runs are tagged `error-simulation`, not `acceptance`, so they never enter the published measurement archive.

**What it found:**
- **B18 (a real robustness defect):** a garbled reply produced an error message containing non-ASCII replacement characters. Printing that error on a non-UTF-8 console would crash a caller, the same class of failure as B3. Device replies are now quoted with `ascii()` in every error message.
- **A limitation of range checks:** for Greenlee (range 0.01–100 A), ×50 spikes on typical readings (≈ 0.2 A) stay *inside* the range, so the range check cannot catch them. They show up as outliers and a jump in CV instead. This is why the verdict combines several checks and the report always shows the robust statistics.

Example (`run -a entes --faults corrupted_data -n 40 -f 20 --seed 3`):
```text
=== entes | 20261203T085126465Z_entes_cd4473ca | FAILED ===
Collection  32/40 ok (80.0%), 0 connection / 8 protocol errors, 0 missed
Faults      profile 'corrupted_data' injected: drop 3, error 4, nan 1 (32 requests untouched)
  [FAIL] success_rate: 80.0% of 40 slots OK (min 95%); 0 connection, 8 protocol, 0 missed
```

### 6.2 Configuration-driven testing (BON-3)
**Before Phase 3**, config already drove the devices, sampling plan, acceptance rules, faults and archive, but a *test* was still assembled from CLI flags. **Now a test is a config artifact:** `scenarios` in `config.yaml` define complete, reviewable test cases with no code.

| Key | Meaning |
|---|---|
| `description` | what the scenario proves |
| `ammeters` | `[all]` or a list of devices |
| `sampling` | any two of count / duration / frequency (replaces the base plan) |
| `acceptance`, `client` | merged over the base configuration (e.g. stricter timing, no retries) |
| `faults` | an `error_simulation` profile applied to the scenario's devices |
| `tags` | stored with every run (plus `scenario:<name>`) |
| `expect` | the verdicts that count as success; `[failed]` makes a **negative test** |
| `ci` | whether CI runs it as a device test |

**Scenarios shipped:**

| Scenario | Proves | Expect |
|---|---|---|
| `smoke` | every device is alive (5 readings each) | passed / degraded |
| `acceptance` | standard run per device, published to the archive | passed / degraded |
| `precision_timing` | 50 Hz with frequency error ≤ 5 % and jitter p95 ≤ 25 ms | passed / degraded |
| `soak` | 60 s stability run (manual / lab, `ci: false`) | passed / degraded |
| `resilience_network` | with one retry, transient network faults are absorbed | passed / degraded |
| `resilience_corrupted_data` | corrupted replies are detected | **failed** |
| `resilience_spikes` | spikes fail the range check on narrow-range devices | **failed** |
| `resilience_outage` | an outage window is detected | **failed** |

**Running them:**
- `python run_tests.py scenarios` lists them.
- `python run_tests.py run --scenario NAME` runs one. Exit code 0 means every run ended with an expected verdict, so a negative scenario exits 0 when the framework *correctly fails* the run.
- Explicit CLI options apply on top of the scenario. `--faults` *replaces* the scenario's fault assignment, a precedence bug that the CLI tests caught.

**Single source of truth:**
- The Allure device tests are **generated from config:** one test per scenario with `ci: true`, so adding a scenario adds a test.
- The published acceptance runs read their plan, rules and tags from the `acceptance` scenario. Config is the only definition of what "acceptance" means.

**Why `expect`:** a test framework must also prove that it *detects* bad devices. Without negative tests, a framework that passed everything would look perfect. `resilience_network` also showed the framework's honesty: the proxy injected 3 resets, one retry absorbed all of them, and the run reports 30/30 OK while the `Faults` line shows what happened underneath.

### 6.3 Visualization (ANA-B1, BON-2)
**What:** three charts (`src/reporting/plots.py`), all built as small multiples, never two y-scales on one axis.

| Chart | Panels | Where it appears |
|---|---|---|
| **Run overview** | readings over time (mean, ±3σ control limits, out-of-range readings ✕, failed or missed slots ▼; the line breaks at gaps instead of interpolating) · distribution (log-spaced bins when readings span decades, mean and median marked) · collection timing (request latency, start jitter) | written to `runs/<id>/plots/run_overview.png` with every archived run; attached to each Allure acceptance run; linked from the landing page |
| **Device comparison** | readings ÷ each device's own median (log scale, because the devices differ ~2,000× in magnitude) · spread (CV %) | Allure cross-device summary; `run_tests.py plot RUN_ID RUN_ID ...` |
| **Measurement trend** | run mean ± 1 std across archived runs (failed runs ✕) · CV per run | each Allure acceptance run (vs. the published archive); one per device on the landing page; `run_tests.py plot --trend NAME` |

**Design rules and why:**
- **Color follows the device, never its position:** greenlee, entes and circutor always take categorical slots 1–3. Those are the slots validated for all-pairs use. The palette was **checked with a validator, not by eye**: lightness band, chroma, colorblind separation (worst pair ΔE 12.6 ≥ 8) and normal-vision separation (≥ 15) all pass. Two hues fall below 3:1 contrast on white, so device names are always printed as axis labels, and every chart has a table view (`samples.csv`, `summary.json`).
- **Status colors are reserved:** used only for out-of-range readings and failed slots, always with a distinct marker shape and a legend label. Status-serious orange was dropped because it sat too close to ENTES's series orange.
- **No dual axes:** quantities with different units go in separate panels. Timing uses neutral inks told apart by line style, so blue never means both "greenlee" and "latency".
- **Readable numbers:** plain tick labels on log axes (0.1, 1, 10), integer counts, direct labels above the bars rather than on them.
- **Checked by looking:** every chart type was rendered and inspected for collisions. That review produced four fixes: labels overlapping bars, scientific tick labels, a line drawn through failed slots, and colliding range labels.

**Optional and safe:**
- **Optional dependency:** matplotlib is an optional extra (`requirements-viz.txt`). Without it the framework logs one warning and runs normally.
- **Never loses data:** a chart error is logged and never loses a measured run.
- **CI-friendly:** headless `Agg` backend; the font is resolved once from what's installed, so Linux runners print no font warnings.
- **Fast:** about 0.6 s one-time import, then about 0.3 s per run chart. The pipeline tests leave charts off to stay fast; charts have their own tests.

### 6.4 Accuracy assessment (ACC-1..4)
**The problem first:** the three emulators share no true current. Their readings are independent random draws, and their ranges do not even overlap (CIRCUTOR ≤ 0.1 A, ENTES ≥ 5 A). Comparing raw readings across devices would be meaningless. Accuracy (closeness to a *known true value*) needs a reference, and comparing devices needs errors **as a percentage of that reference**. The assessment (`src/analysis/accuracy.py`, `python run_tests.py accuracy`) therefore has four parts:

| Part | Requirement | Method | Source |
|---|---|---|---|
| Precision | ACC-4 | CV, relative 95 % CI half-width, SEM per device | fresh real runs |
| Model conformance | ACC-1 | run mean vs the device's theoretical mean (§1.2): bias % and z = (mean − model) / SEM, consistent if \|z\| ≤ 1.96 | fresh real runs |
| Reference bench | ACC-2 | each device measures known currents at 10 / 50 / 90 % of its range through a seeded error model: `reading = I_ref·(1 + gain) + offset + noise`. Per device: bias %, noise SD %, RMSE %, worst error, % within tolerance (±2 %), and a least-squares fit that recovers gain and offset | simulated calibration bench |
| Agreement between devices | ACC-1 | Bland–Altman on reading ÷ reference (mean difference, 95 % limits of agreement) for every pair | reference bench |
| Most reliable method | ACC-3 | weighted score out of 100: accuracy = \|bench bias\|, precision = bench noise, availability = failed slots, timing = jitter p95. Weights are configurable, and the per-criterion penalty is shown | bench + real runs |

**What a run shows** (`sample_results/accuracy_output.txt`, configured error models: Greenlee +0.5 % gain with 1.5 % noise; ENTES −2.5 % gain; CIRCUTOR a 0.5 mA offset):
- **The bench recovers what was injected:** ENTES gain −2.5 % → fitted −2.5 %; CIRCUTOR offset 0.0005 → fitted 0.00055.
- **ENTES** is very precise (0.5 % noise), but its gain error puts only ~12 % of readings inside the ±2 % class. That is a systematic error a calibration factor would fix.
- **CIRCUTOR's** small fixed offset costs 4.6 % at the bottom of its range but 0.55 % at the top. Offset errors dominate low readings.
- **Ranking:** Greenlee 76, ENTES 60, CIRCUTOR 36. Greenlee ranks first because its errors are random and centered; ENTES and CIRCUTOR carry systematic error.
- **Why real-run CV doesn't decide the ranking:** on the emulators, CV measures the spread of the *emulated signal* (the inputs are random by design), not instrument noise. That's why Greenlee can show a 219 % CV and still rank first. The report states this explicitly.

**Why it is built this way:**
- **Simulated by necessity:** the bench is a simulated calibration rig because the emulators offer no shared truth. Its tests prove the *method*: injected gain and offset are recovered (exactly without noise, within tolerance with noise), and the ranking follows the configured errors. On real hardware the same functions take readings against a calibrated current source.
- **Materiality floors:** plain min-max normalization turned a 0.2 ms jitter difference into the full timing penalty, so two runs ranked the same devices 76/59/25 and then 66/54/36. A floor per criterion (accuracy 0.5 %, precision 0.5 %, availability 1 %, timing 5 ms) makes immaterial differences cost proportionally little. Two fresh runs now score identically.
- **Charts:** `accuracy.png` shows error per level with the tolerance band, plus the reliability ranking. `bland_altman.png` has one panel per pair. Limit labels sit *outside* the plot area, so they can never cover a data point (found in the visual review).

---

## 7. Test Strategy and Suite

### 7.1 Two kinds of testing
1. **Device testing:** the product. Acceptance runs of the ammeters (sample, analyze, verdict, archive).
2. **Framework verification:** a pytest suite proving the framework itself is correct. A test system is only as trustworthy as its own tests.

### 7.2 Layers and markers

| Layer (marker) | What it exercises | Technique | Tests |
|---|---|---|---|
| `unit` | Pure logic: specs, plan resolution, sampler, clock, statistics, verdict, archive, reports, emulator formulas, fault profiles, scenarios, charts, accuracy math, CI hygiene | Fake clock, fake ammeter, temp directories | 182 |
| `component` | Real sockets: protocol, Phase 1 regressions, unified API, real-clock timing, fault proxy | Emulators on OS-assigned ports (parallel-safe) | 42 |
| `integration` | Framework end to end; `main.py` and `run_tests.py` as subprocesses | Isolated configs (port 0, temp archive) | 29 |
| `device` | Archived acceptance runs per ammeter + cross-device summary; error-simulation runs per fault profile; one test per config scenario; accuracy assessment | Allure attachments, archive trends, injected-vs-observed checks | 17 |
| **total** | | | **270** (≈ 60 s locally; the matrix jobs skip `device`) |

| Suite | Purpose | Contents | Runtime | When |
|---|---|---|---|---|
| **Smoke** (`-m smoke`) | Is the build alive and wired? Broad and shallow. | Config loads; every device answers through the unified API; one run per device returns the full schema; `main.py` works (including on a cp1252 console); core statistics; archive round trip; transparent fault proxy, valid scenarios, run chart renders, noise-free bench recovery | 29 tests, ≈ 1 s of test time (≈ 3 s with startup) | Every push and PR; gates everything else |
| **Sanity** (`-m sanity`, combine with an area marker) | Does the changed area work correctly? Narrow and deep. | Plan conflicts, drift-free scheduling, failure recording, verdict rules, run-ID uniqueness, comparison, CLI run/list/show/compare, unreachable device, every fault type and profile, negative scenarios, chart markers, accuracy method and ranking | 40 tests | After a change to a specific area |
| **Regression** (all) | Did anything that used to work break, on any platform? | Everything, including every Phase 1 fix and the statistical fidelity of each emulator | 270 tests | CI on every push (Windows, Linux × Python 3.11 / 3.13; macOS × 3.13), nightly |

### 7.3 Determinism and flakiness policy
- **Seeds:** used for value assertions (B7 made this possible).
- **Statistical checks:** large *n* and a 99.9 % confidence interval, instead of exact values.
- **Fake clock:** used for scheduling logic. Real-clock timing tests use limits that environment variables can loosen for shared CI runners (`TIMING_MAX_FREQ_ERROR`, `TIMING_MAX_JITTER_P95_MS`).
- **Ports and archives:** OS-assigned ports and temporary archives, so tests never collide.
- **Timeouts:** a global `pytest-timeout`, so a hung socket fails the test instead of blocking CI.
- **Archive isolation:** only device runs may write to the CI archive; every other test uses a temporary one (D24).
- **Diagnosable CI:** on GitHub Actions each failure is emitted as an annotation with file, line and message (D25).

### 7.4 Coverage by requirement
| Requirement | Main tests |
|---|---|
| PRE-2 | `test_cli.py::test_main_returns_a_reading_from_every_ammeter`, `test_protocol.py` |
| API-1 | `test_unified_api.py`, `test_specs_and_registry.py` (including the config-only fourth device) |
| API-2 | `test_framework.py` (same schema for every device), `test_console_report.py`, `test_acceptance.py` |
| SAM-1..3 | `test_sampling_plan.py` |
| SAM-4 | `test_sampler.py` (deadlines, drift, overrun, failures, abort), `test_sampling_timing.py` |
| ANA-1..4, ANA-B2 | `test_statistics.py` |
| RES-1..3 | `test_result_store.py`, `test_cli.py` (list / show / compare / archive) |
| CON-1 (fixes) | `test_protocol.py`, `test_emulator_logic.py`, cp1252 subprocess test |
| CON-3 | CI matrix: Windows, Linux, macOS |

---

## 8. What the System Produces: Output Examples

### 8.1 `main.py`: one reading per ammeter (Phase 1)
`python main.py -n 5 --seed 2026 -v`: the verbose log shows each formula's random inputs. Timestamps are trimmed below.
```text
DEBUG [greenlee] Ohm's law: V=2.0721 V, R=50.3013 Ohm -> I=V/R=0.041193 A
DEBUG [entes] Hall effect: B=0.0197 T, K=1196.08 -> I=B*K=23.622525 A
DEBUG [circutor] Rogowski integration: 10 samples, dt=0.00420 s, V=[0.261, 0.125, 0.426, 0.966, 0.691, 0.269, 0.660, 0.420, 0.101, 0.918] -> I=sum(V*dt)=0.020295 A
Ammeter     Port  Command                                #     Current [A]
--------------------------------------------------------------------------
greenlee    5000  MEASURE_GREENLEE -get_measurement      1        0.041193
entes       5001  MEASURE_ENTES -get_data                1       23.622525
circutor    5002  MEASURE_CIRCUTOR -get_measurement      1        0.020295
...
```
How to read each device:
- **Greenlee:** mostly tens to hundreds of mA (R is usually large), with rare large spikes when R is near 0.1 Ω.
- **ENTES:** the largest values (5–200 A), concentrated mid-range because two random inputs multiply.
- **CIRCUTOR:** the smallest values (≈ 0.007–0.08), with the spread driven mainly by the single random `dt`.

### 8.2 `run_tests.py run`: a test session (Phase 2)
From `sample_results/console_output.txt` (`--seed 2026`):
```text
=== entes | 20261203T074650315Z_entes_b36b4a2f | PASSED ===
Plan        20 readings @ 10 Hz (2 s), overrun policy: skip
Collection  20/20 ok (100.0%), 0 connection / 0 protocol errors, 0 missed
Timing      achieved 9.9988 Hz | jitter p95 0.594 ms | latency mean 1.12 ms
Statistics  mean 68.3279 | median 55.8711 | std 46.1913 | min 11.0382 | max 168.352 [A]
Precision   CV 67.6% | 95% CI [46.71, 89.9459] | p05 18.5004 | p95 160.45 | IQR 49.2444 | outliers 1
Consistency drift 85.0% | half-to-half 38.7% | out of control 0
  [PASS] success_rate: 100.0% of 20 slots OK (min 95%); 0 connection, 0 protocol, 0 missed
  [PASS] min_valid_samples: 20 valid readings (min 2)
  [PASS] values_in_expected_range: 0 reading(s) outside [5.0, 200.0]
Archived    sample_results/runs/20261203T074650315Z_entes_b36b4a2f

Ammeter    Status    OK       Mean         Median       Std          Min          Max          CV       Hz       Jit p95
greenlee   passed    20/20    0.242502     0.102011     0.530858     0.0244402    2.40984      218.9%   9.999    0.664
entes      passed    20/20    68.3279      55.8711      46.1913      11.0382      168.352      67.6%    9.999    0.594
circutor   passed    20/20    0.0292024    0.026739     0.0170618    0.00698549   0.0674118    58.4%    9.999    0.699
```
The table shows the analysis at work: Greenlee's mean is more than twice its median and its CV is about 219 %, which is the skew predicted in §1.3. ENTES's mean of 68.3 A is close to its theoretical 68.75 A.

### 8.3 The archive
```text
sample_results/runs/20261203T074650315Z_entes_b36b4a2f/samples.csv
index,scheduled_s,started_s,latency_ms,value,status,error
0,0.0,2.8999056667089462e-06,0.654200091958046,23.622525022510267,ok,
1,0.1,0.10022879997268319,1.0160000529140234,11.038154411829453,ok,
```
`summary.json` → `"status": "passed"`, `checks[]`, and `summary.statistics` / `timing` / `consistency` / `range` (§5.2). `metadata.json` → `run_id, ammeter, framework_version, started_at_utc, finished_at_utc, elapsed_s, spec, plan, acceptance, emulated, seed, tags, environment {os, os_release, machine, python, git_commit}, config_hash, config`.

### 8.4 Comparison
`sample_results/compare_output.txt`: two ENTES runs, the first as baseline:
```text
Run ID                                    Status    Mean         dMean     Std          dStd      CV       Success   Hz
20261203T074650315Z_entes_b36b4a2f        passed    68.3279      0.0%      46.1913      0.0%      67.6%    100.0%    9.999
20261203T074654366Z_entes_f217ac90        passed    65.1586      -4.6%     38.1449      -17.4%    58.5%    100.0%    9.999
```

### 8.5 Error handling
```text
run_tests: Inconsistent sampling: 100 measurements != 1.0 s x 10.0 Hz (= 10). Provide only two of the three, or make them agree.   (exit 2)
run_tests: Unknown ammeter(s): fluke (configured: greenlee, entes, circutor)                                                         (exit 2)
EntesAmmeter: Cannot listen on 127.0.0.1:5001 - [WinError 10048] ...                                                                (exit 3)
[FAIL] success_rate: 0.0% of 3 slots OK (min 95%); 3 connection, 0 protocol, 0 missed                                             (exit 1)
```

---

## 9. Requirement Coverage Status

| Req | Item | Status | Where |
|---|---|---|---|
| PRE-1 | Read the README | ✅ | README corrected (R1) |
| PRE-2 | `main.py` works and returns data | ✅ | §3 |
| PRE-3 | Document installed libraries | ✅ | §4, README |
| API-1 | Unified interface for 3 ammeter types | ✅ | §5.1 |
| API-2 | Consistent result reporting | ✅ | §5.2 |
| SAM-1..3 | Count / duration / frequency | ✅ | §5.3 |
| SAM-4 | Precise timing and data collection | ✅ | §5.3 |
| ANA-1..4 | Mean, median, std, min/max | ✅ | §5.4 |
| ANA-B1 | Visualization (bonus) | ✅ | §6.3 |
| ANA-B2 | Performance consistency (bonus) | ✅ | §5.4 consistency + timing metrics |
| RES-1..3 | Run ID, metadata, retrieval and comparison | ✅ | §5.6, §5.7 |
| ACC-1..4 | Accuracy assessment (bonus) | ✅ | §6.4: precision, model conformance, reference bench, Bland–Altman, reliability ranking |
| EVA-1..5 | Quality, flexibility, error handling, reporting, extensibility | ✅ | §2, §5, §6, §7 |
| BON-1 | Error simulation | ✅ | §6.1 |
| BON-2 | Advanced visualization | ✅ | §6.3: control charts, log-scale distributions, scale-free device comparison, archive trends; in Allure, the archive and Pages |
| BON-3 | Configuration-driven testing | ✅ | §6.2: config drives devices, plan, acceptance, faults, archive and named test scenarios with expected verdicts |
| DEL-1 | Python implementation | ✅ | |
| DEL-2 | README with usage | ✅ | |
| DEL-3 | Sample test results | ✅ | `sample_results/` + published archive |
| DEL-4 | Design-decision documentation | ✅ | This document |
| CON-1..4 | Constraints | ✅ | §3.2, §4, CI matrix, code style |

---

## 10. Known Limitations and Next Steps

**Known limitations (by design, documented):**
- **Single-threaded emulator:** it serves one client at a time; an idle client delays others by up to `connection_timeout_seconds`.
- **Refused connections on Windows:** a connection to a closed port takes about 2 s to fail (the OS retries). Set `client.connect_timeout_seconds` to bound it.
- **Timing ceiling:** the frequency limit (1000 Hz) is a guard. The practical ceiling is set by one TCP round trip per reading.
- **Normality assumption:** Student-t CIs assume roughly normal data (see the note in §5.4).
- **CIRCUTOR units:** the output omits the Rogowski scale factor (§1.3).

**Next steps (beyond the exercise):**
- **Accuracy on real hardware:** replace the simulated bench with readings against a calibrated current source; the same functions apply.
- **Bootstrap confidence intervals:** for skewed devices (Greenlee), where the Student-t interval is a poor fit.
- **Parallel tests:** run the suite with `pytest-xdist`. Ports are OS-assigned, so tests are already parallel-safe.

---

## 11. Operating Guide: Configuration, CI and Charts

### 11.1 Running with configuration
**Layers, from base to most specific.** Each layer is merged over the one before it, and everything is validated before any device starts. A configuration error exits with code 2.

| Layer | How | Scope |
|---|---|---|
| 1. Base configuration | `config/config.yaml` | every run |
| 2. Alternative file | `--config lab.yaml` (any copy of the base file) | one invocation |
| 3. Scenario | `--scenario NAME`: its `sampling`, `acceptance`, `client` and `faults` merge over the base | one invocation |
| 4. Explicit CLI options | `-a`, `-n/-d/-f` (give two), `--seed`, `--faults`, `--tag` | one invocation |
| Archive location | `--results-dir` > env `AMMETER_RESULTS_DIR` > `result_management.results_dir` | – |

**Recipes:**

| Goal | In `config.yaml` | Or per run |
|---|---|---|
| Reproducible readings | `emulators.seed: 42` | `--seed 42` |
| Another sampling plan | `testing.sampling`: any two of count, duration, frequency | `-n 50 -f 25` · `-d 10 -f 5` |
| Stricter verdict | `testing.acceptance.max_frequency_error_pct: 5`, `max_jitter_p95_ms: 25`, `min_success_rate` | `--scenario precision_timing` |
| A fourth device (same protocol) | new entry under `ammeters` (host, port, command, unit, expected_range) | `-a <name>` |
| Real devices instead of emulators | `emulators.autostart: false`; real `host`/`port`; set `client.connect_timeout_seconds` | – |
| Permanent fault injection | `error_simulation.enabled: true`, `apply: {entes: flaky_network}` (or `all`) | `--faults corrupted_data` |
| A new test | new entry under `scenarios` (with `expect: [failed]` for a negative test) | `--scenario NAME` |
| Accuracy bench and ranking | `accuracy.reference.devices` (gain, offset, noise), `reliability_weights`, `materiality_floors` | `accuracy -n 20 -f 10` |
| Labels on runs | `result_management.tags: [nightly]` | `--tag nightly` |
| Charts on or off | `analysis.visualization.enabled` | – |
| Archive elsewhere | `result_management.results_dir` | `--results-dir DIR` or env `AMMETER_RESULTS_DIR` |

**Example: a lab profile as its own file** (verified). Copy the base file and change five values:
```yaml
testing:
  sampling: {measurements_count: 8, sampling_frequency_hz: 10}
  acceptance: {max_jitter_p95_ms: 25}
emulators: {seed: 5}
error_simulation: {enabled: true, apply: {circutor: spikes}}
```
`AMMETER_RESULTS_DIR=/tmp/lab python run_tests.py run --config lab.yaml` → Greenlee and ENTES `passed`; CIRCUTOR `failed`, because the injected ×50 spikes left its narrow 0.001–0.1 A range; exit code 1; the archive is written to `/tmp/lab`.

### 11.2 How CI works
`.github/workflows/ci.yml` runs on every push to `main`, on pull requests, nightly at 03:00 UTC and on demand. A newer push cancels an older run of the same branch. `PYTHONUTF8=1` is set, and real-clock timing limits are loosened for shared runners (`TIMING_MAX_FREQ_ERROR=0.10`, `TIMING_MAX_JITTER_P95_MS=50`).

```mermaid
flowchart LR
  T["push / PR / nightly / manual"] --> S["Smoke gate<br>ubuntu, Python 3.12<br>workflow hygiene + pytest -m smoke"]
  S --> R["Regression matrix (5 jobs)<br>Windows, Linux x 3.11 / 3.13; macOS x 3.13<br>pytest -m 'not device'"]
  S --> P["Report job (ubuntu)<br>full suite incl. device runs"]
  P --> AL["Allure report + history"]
  P --> AR["Artifact test-run-N (30 days)"]
  P --> GP["gh-pages: /allure /reports/N /data /plots /index.html"]
```

| Job | What it does | Why |
|---|---|---|
| **Smoke gate** | Checks that no action runs on a deprecated Node.js runtime (D27), then runs `pytest -m smoke` | Fast and cheap; nothing else starts if the build is broken |
| **Regression** | Everything except device runs, on 3 operating systems (5 jobs, `fail-fast: false`) | Cross-platform proof (CON-3). B3, B14 and B17 were OS-specific |
| **Report** | Device acceptance runs, error-simulation runs, scenarios and accuracy, then publishing | Device runs publish results, so they run once, on one OS |

**The report job, step by step:**
1. **Restore** the published archive and Allure history from the `gh-pages` branch.
2. **Run the full suite** with `--alluredir`. `AMMETER_RESULTS_DIR` collects this build's runs; `AMMETER_ARCHIVE_DIR` points to the published archive, so each device test can attach a trend chart. The step continues on failure, so a failing build still publishes its report.
3. **Write a run summary** (latest runs and the report link) to the Actions page.
4. **Generate the Allure report** (Allure 2.30.0 on Java 17) with history and build information.
5. **Upload** the artifact `test-run-N`: results, raw Allure results and the report.
6. **Assemble the site:** merge only `acceptance`-tagged runs into `data/` (D24), draw per-device trend charts, keep this build's report at `/reports/N/` (newest 20) and as `/allure/`, and stamp the build number into the landing page's asset URLs (D31).
7. **Publish** to `gh-pages` (not for pull requests), then **fail the job** if any test failed.

Test failures are also emitted as GitHub annotations with file, line and message (D25).

### 11.3 Visualization layers
| Layer | What | Where |
|---|---|---|
| **Data** | Every chart has a table behind it: `samples.csv`, `summary.json`, `index.jsonl`, `accuracy.json` | archive, Pages |
| **Chart builders** | `*_figure()` builds a figure; `plot_*()` saves a PNG. matplotlib is imported lazily with the headless `Agg` backend; `available()` reports whether it is installed | `src/reporting/plots.py` |
| **Design rules** | Fixed device colors (`device_color`), reserved status colors, plain log-axis ticks, no dual axes, palette checked with a validator | `plots.py` constants |
| **Producers** | The framework (one chart per archived run), the CLI (`plot`, `plot --trend`, `accuracy`), device tests (Allure attachments), CI (trend charts for Pages) | `test_framework.py`, `run_tests.py`, `tests/device/`, `ci.yml` |
| **Viewers** | Local files, the Allure report, the Pages landing page | – |

| Chart | Panels | Produced by |
|---|---|---|
| Run overview | readings over time with ±3σ limits and failed slots · distribution · latency and jitter | every archived run (`runs/<id>/plots/run_overview.png`); `plot RUN_ID` |
| Device comparison | readings ÷ own median (log scale) · CV | `plot RUN_ID RUN_ID ...`; Allure cross-device summary |
| Measurement trend | run mean ± std over archived runs · CV per run | `plot --trend NAME`; each Allure acceptance test; Pages |
| Accuracy | error per reference level with the tolerance band · reliability ranking | `accuracy`; Allure accuracy test |
| Bland–Altman | one panel per device pair: mean difference and 95 % limits of agreement | `accuracy`; Allure accuracy test |

**Failure policy:** without matplotlib, the framework logs one warning and runs normally; `plot` exits 2 with an install hint. A chart error is logged and never loses a measured run.
