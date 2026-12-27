# GPU Rack Validation

An offline Python framework for evaluating GPU server health across simulated rack workloads. It collects deterministic telemetry, applies a configurable validation policy, and produces evidence with an HTML report.

The project models the workflow of a data center test automation engineer. It uses synthetic data only. It does not access GPUs, manage servers, or implement NVIDIA hardware interfaces. Thresholds and units are illustrative and are not vendor specifications.

## Quick start

Requirements are Python 3.11 or newer. No third party packages are needed.

From this directory, run a healthy rack scenario.

~~~sh
python3 -m gpu_rack_validation run --scenario scenarios/healthy.json --output runs/healthy
~~~

Run a scenario with injected faults.

~~~sh
python3 -m gpu_rack_validation run --scenario scenarios/degraded.json --output runs/degraded --workers 4
~~~

Open `runs/degraded/report.html` in a browser. On macOS, use `open runs/degraded/report.html`. A failed validation returns exit code 1 by design. Invalid input or an I/O error returns 2. A passing or warning-only run returns 0.

Regenerate the HTML from saved artifacts.

~~~sh
python3 -m gpu_rack_validation report --input runs/degraded
~~~

An optional editable install exposes the `gpu-rack-validate` command.

~~~sh
python3 -m pip install -e .
gpu-rack-validate run --scenario scenarios/healthy.json
~~~

Existing output directories must be empty unless `--overwrite` is supplied. That option replaces the known run artifacts in the selected directory.

## What it validates

| Phase | Simulated behavior | Evidence |
| --- | --- | --- |
| Idle | Baseline temperature and power | Device readings and inventory |
| Stress | Rising load and throughput | Peak temperature and power, median throughput |
| Concurrent | Simultaneous workload contention | Median throughput relative to the reference |
| Margin | Reduced operating headroom | Minimum simulated margin percentage |
| Recovery | Temperature and power return toward idle | Full time series in the report and JSONL |

Each device is checked for sample coverage, temperature, power, PCIe link width, firmware consistency, corrected memory errors, stress throughput, concurrent throughput, and margin. Inventory is checked per node. A failure takes precedence over a warning when computing the overall status.

The degraded scenario includes thermal and power excursions, a reduced PCIe link width, memory errors, a firmware mismatch, reduced throughput, low margin, and a missing GPU. Findings include the observed evidence and a suggested next investigation step.

## Outputs

| File | Contents |
| --- | --- |
| `run.json` | Scenario, policy, execution metadata, status, and all check results |
| `telemetry.jsonl` | One device reading per line, including workload phase and sample index |
| `checks.csv` | Flat check results for spreadsheet analysis |
| `report.html` | Self-contained report with a temperature chart, node overview, findings, and passed checks |

The same scenario and seed produce the same telemetry regardless of worker count. The run timestamp and worker metadata can differ. Reports can be opened without an internet connection.

## Architecture

~~~mermaid
flowchart LR
    A[Scenario and policy] --> B[Concurrent collector]
    B --> C[Simulated provider]
    C --> D[Device readings]
    D --> E[Policy checks]
    E --> F[Run artifacts]
    D --> F
    F --> G[HTML report]
~~~

The collector uses a bounded thread pool across nodes and preserves inventory order in its output. The provider interface separates telemetry collection from policy evaluation. Checks operate on recorded readings and emit structured evidence. The report is generated from the same saved data used for the CSV and JSON outputs.

## Customize a scenario

Copy either JSON file in `scenarios/`. Set the rack ID, seed, samples per phase, node inventory, and policy thresholds. Node IDs must be unique. A node may contain zero GPUs to model a missing inventory. Faults refer to a zero-based GPU index on that node.

Supported fault kinds are `thermal`, `power`, `link_width`, `memory_errors`, `throughput`, `firmware`, `concurrency`, and `margin`. For example, a node with `"faults": [{"kind": "thermal", "gpu": 0}]` models an overheating GPU during active phases.

Policy values are validated before collection. Warning and failure thresholds must be ordered correctly. Scenario size is capped at 250,000 readings to keep local runs bounded. The reference throughput uses arbitrary simulated units.

## Extending the framework

The `TelemetryProvider` protocol in `simulation.py` defines the collection boundary. A future provider could translate approved lab measurements into `Reading` records. It should preserve the five phase names, sample indices, device identifiers, and units expected by the checks. The current CLI deliberately selects only the simulated provider.

For a new check, add its evaluation in `checks.py`, include observed evidence and a useful recommendation, and add any configurable thresholds to the policy parser and scenario files. The report and CSV automatically include new check results.

## Project discussion

This project demonstrates Python data models, concurrent collection, reproducible workload simulation, policy validation, evidence based fault classification, and report generation. A useful walkthrough is to compare the healthy and degraded reports, follow one failed device back to its telemetry, then change a policy threshold and generate a new run.

The simulator does not establish real GPU performance, validate firmware compatibility, or replace vendor diagnostics. Real measurements and hardware specific acceptance criteria would be needed for lab use.
