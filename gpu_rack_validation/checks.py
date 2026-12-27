"""Evaluate inventory, data completeness and device health against a policy."""

from collections import defaultdict
from statistics import median

from .models import CheckResult, Node, Reading, Scenario
from .simulation import PHASES


def evaluate(scenario: Scenario, readings: list[Reading]) -> list[CheckResult]:
    by_device: dict[tuple[str, int], list[Reading]] = defaultdict(list)
    known_nodes = {node.id: node for node in scenario.nodes}
    for reading in readings:
        if reading.node_id not in known_nodes or not 0 <= reading.gpu < known_nodes[reading.node_id].gpu_count:
            raise ValueError("telemetry contains an unknown node or GPU")
        by_device[reading.node_id, reading.gpu].append(reading)
    results = []
    policy = scenario.policy
    for node in scenario.nodes:
        def add(check, severity, summary, evidence, recommendation="", gpu=None):
            results.append(CheckResult(node.id, gpu, check, severity, summary, evidence,
                                       recommendation if severity != "pass" else ""))

        inventory_ok = node.gpu_count == policy.expected_gpus
        add("inventory", "pass" if inventory_ok else "fail", "GPU inventory count",
            {"observed": node.gpu_count, "expected": policy.expected_gpus},
            "Compare the installed GPU inventory with the rack build specification.")
        for gpu in range(node.gpu_count):
            samples = by_device[node.id, gpu]
            ticks = {sample.tick for sample in samples}
            expected = scenario.samples_per_phase * len(PHASES)
            complete = (len(samples) == expected and ticks == set(range(expected)) and
                        all(sample.phase == PHASES[sample.tick // scenario.samples_per_phase]
                            for sample in samples))
            add("sample coverage", "pass" if complete else "fail", "Telemetry sample coverage",
                {"observed": len(samples), "unique_ticks": len(ticks), "expected": expected},
                "Collect a complete, correctly ordered set of phase samples before evaluating this GPU.", gpu)
            if not complete:
                continue
            peak_temp = max(sample.temperature_c for sample in samples)
            peak_power = max(sample.power_w for sample in samples)
            width = min(sample.link_width for sample in samples)
            firmware = sorted({sample.firmware for sample in samples})
            errors = max(sample.corrected_errors for sample in samples)
            throughput = median(sample.throughput for sample in samples if sample.phase == "stress")
            ratio = throughput / policy.reference_throughput
            concurrent = median(sample.throughput for sample in samples if sample.phase == "concurrent")
            concurrent_ratio = concurrent / policy.reference_throughput
            margins = [sample.margin_pct for sample in samples
                       if sample.phase == "margin" and sample.margin_pct is not None]
            temperature_status = ("fail" if peak_temp >= policy.temperature_fail_c else
                                  "warn" if peak_temp >= policy.temperature_warn_c else "pass")
            power_status = ("fail" if peak_power >= policy.power_fail_w else
                            "warn" if peak_power >= policy.power_warn_w else "pass")
            add("temperature", temperature_status, "Peak device temperature",
                {"peak_c": peak_temp, "warn_c": policy.temperature_warn_c, "fail_c": policy.temperature_fail_c},
                "Inspect cooling and airflow, then repeat the workload.", gpu)
            add("power", power_status, "Peak device power",
                {"peak_w": peak_power, "warn_w": policy.power_warn_w, "fail_w": policy.power_fail_w},
                "Review the device power configuration and repeat the workload.", gpu)
            add("link width", "pass" if width >= policy.min_link_width else "fail", "Minimum PCIe link width",
                {"observed": width, "minimum": policy.min_link_width},
                "Inspect the PCIe connection and platform configuration.", gpu)
            add("firmware", "pass" if firmware == [policy.expected_firmware] else "fail", "Firmware version",
                {"observed": firmware, "expected": policy.expected_firmware},
                "Reconcile firmware with the approved platform version.", gpu)
            add("memory errors", "fail" if errors >= policy.corrected_errors_fail else
                "warn" if errors > 0 else "pass", "Corrected memory errors",
                {"peak_count": errors, "fail_count": policy.corrected_errors_fail},
                "Review memory diagnostics and repeat the workload.", gpu)
            add("throughput", "fail" if ratio <= policy.throughput_fail_ratio else
                "warn" if ratio <= policy.throughput_warn_ratio else "pass", "Median stress throughput",
                {"median": round(throughput, 2), "reference": policy.reference_throughput,
                 "ratio": round(ratio, 4), "warn_ratio": policy.throughput_warn_ratio,
                 "fail_ratio": policy.throughput_fail_ratio},
                "Inspect workload and device utilization, then repeat the workload.", gpu)
            add("concurrent throughput", "fail" if concurrent_ratio <= policy.concurrency_fail_ratio else
                "warn" if concurrent_ratio <= policy.concurrency_warn_ratio else "pass",
                "Median concurrent workload throughput",
                {"median": round(concurrent, 2), "ratio": round(concurrent_ratio, 4),
                 "warn_ratio": policy.concurrency_warn_ratio, "fail_ratio": policy.concurrency_fail_ratio},
                "Review resource contention during simultaneous workloads.", gpu)
            margin_complete = len(margins) == scenario.samples_per_phase
            minimum_margin = min(margins) if margins else None
            margin_status = ("fail" if not margin_complete or minimum_margin <= policy.margin_fail_pct else
                             "warn" if minimum_margin <= policy.margin_warn_pct else "pass")
            add("margin", margin_status, "Minimum simulated margin headroom",
                {"minimum_pct": minimum_margin, "samples": len(margins),
                 "warn_pct": policy.margin_warn_pct, "fail_pct": policy.margin_fail_pct},
                "Review margin measurements and platform limits before repeating the workload.", gpu)
    return results


def overall(results: list[CheckResult]) -> str:
    severities = {result.severity for result in results}
    return "fail" if "fail" in severities else "warn" if "warn" in severities else "pass"
