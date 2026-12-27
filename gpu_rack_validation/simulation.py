"""Deterministic synthetic telemetry. No hardware is accessed or stressed."""

from concurrent.futures import ThreadPoolExecutor
from math import exp
from random import Random
from typing import Protocol

from .models import Node, Reading, Scenario

PHASES = ("idle", "stress", "concurrent", "margin", "recovery")


class TelemetryProvider(Protocol):
    """A provider returns ordered readings for one node in a scenario."""

    def collect(self, scenario: Scenario, node: Node, node_index: int) -> list[Reading]: ...


class SimulatedProvider:
    def collect(self, scenario: Scenario, node: Node, node_index: int) -> list[Reading]:
        readings = []
        count = scenario.samples_per_phase
        faults = {(fault.kind, fault.gpu) for fault in node.faults}
        for gpu in range(node.gpu_count):
            # A private random stream makes output independent of thread scheduling.
            random = Random(scenario.seed + node_index * 1009 + gpu * 37)
            errors = 0
            for tick in range(count * len(PHASES)):
                phase_index, step = divmod(tick, count)
                phase = PHASES[phase_index]
                margin = None
                if phase == "idle":
                    temperature, power, throughput = 39 + gpu * 0.3, 105, 0
                elif phase == "stress":
                    ramp = 1 - exp(-(step + 1) / max(1, count / 4))
                    temperature = 39 + gpu * 0.3 + 31 * ramp
                    power = 105 + 440 * ramp
                    throughput = scenario.policy.reference_throughput * (0.88 + 0.12 * ramp)
                elif phase == "concurrent":
                    temperature, power = 71 + gpu * 0.3, 555
                    throughput = scenario.policy.reference_throughput * 0.93
                elif phase == "margin":
                    temperature, power = 63 + gpu * 0.3, 420
                    throughput = scenario.policy.reference_throughput * 0.95
                    margin = 16 + random.uniform(-1, 1)
                else:
                    decay = exp(-(step + 1) / max(1, count / 3))
                    temperature = 39 + gpu * 0.3 + 31 * decay
                    power, throughput = 105 + 440 * decay, 0
                if ("thermal", gpu) in faults and phase != "idle":
                    temperature += 25 * decay if phase == "recovery" else 25
                if ("power", gpu) in faults and phase == "stress":
                    power += 210
                if ("throughput", gpu) in faults and phase == "stress":
                    throughput *= 0.65
                if ("concurrency", gpu) in faults and phase == "concurrent":
                    throughput *= 0.65
                if ("margin", gpu) in faults and phase == "margin":
                    margin = 5 + random.uniform(-0.5, 0.5)
                if ("memory_errors", gpu) in faults and phase == "stress":
                    errors += 2
                width = min(8, node.link_width) if ("link_width", gpu) in faults else node.link_width
                firmware = node.firmware + "-old" if ("firmware", gpu) in faults else node.firmware
                readings.append(Reading(
                    node.id, gpu, tick, phase,
                    round(temperature + random.uniform(-0.7, 0.7), 2),
                    round(power + random.uniform(-3, 3), 2),
                    round(throughput * random.uniform(0.99, 1.01), 2),
                    width, errors, firmware, round(margin, 2) if margin is not None else None,
                ))
        return sorted(readings, key=lambda reading: (reading.tick, reading.gpu))


def collect_rack(scenario: Scenario, provider: TelemetryProvider, workers: int) -> list[Reading]:
    if not 1 <= workers <= 32:
        raise ValueError("workers must be between 1 and 32")
    # map preserves inventory order even if nodes finish in a different order.
    with ThreadPoolExecutor(max_workers=min(workers, len(scenario.nodes))) as pool:
        batches = pool.map(lambda item: provider.collect(scenario, item[1], item[0]),
                           enumerate(scenario.nodes))
        return [reading for batch in batches for reading in batch]
