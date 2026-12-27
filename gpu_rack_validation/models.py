"""Typed records and input validation for rack validation runs."""

from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
import json
import re
from typing import Any


class ConfigError(ValueError):
    """An invalid scenario or policy configuration."""


@dataclass(frozen=True)
class Policy:
    expected_gpus: int
    expected_firmware: str
    min_link_width: int
    temperature_warn_c: float
    temperature_fail_c: float
    power_warn_w: float
    power_fail_w: float
    corrected_errors_fail: int
    throughput_warn_ratio: float
    throughput_fail_ratio: float
    reference_throughput: float
    concurrency_warn_ratio: float
    concurrency_fail_ratio: float
    margin_warn_pct: float
    margin_fail_pct: float


@dataclass(frozen=True)
class Fault:
    kind: str
    gpu: int


@dataclass(frozen=True)
class Node:
    id: str
    gpu_count: int
    firmware: str
    link_width: int
    faults: tuple[Fault, ...]


@dataclass(frozen=True)
class Scenario:
    rack_id: str
    seed: int
    samples_per_phase: int
    nodes: tuple[Node, ...]
    policy: Policy


@dataclass(frozen=True)
class Reading:
    node_id: str
    gpu: int
    tick: int
    phase: str
    temperature_c: float
    power_w: float
    throughput: float
    link_width: int
    corrected_errors: int
    firmware: str
    margin_pct: float | None


@dataclass(frozen=True)
class CheckResult:
    node_id: str
    gpu: int | None
    check: str
    severity: str
    summary: str
    evidence: dict[str, Any]
    recommendation: str


def _object(value: Any, label: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be an object")
    missing, extra = keys - value.keys(), value.keys() - keys
    if missing or extra:
        raise ConfigError(f"{label}: missing {sorted(missing)}, unknown {sorted(extra)}")
    return value


def _integer(value: Any, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"{label} must be an integer from {low} to {high}")
    return value


def _number(value: Any, label: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{label} must be a number from {low} to {high}")
    return float(value)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise ConfigError(f"{label} must be a nonempty string of at most 100 characters")
    return value


def _id(value: Any, label: str) -> str:
    value = _text(value, label)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ConfigError(f"{label} must contain only letters, digits, underscores or hyphens")
    return value


def parse_scenario(raw: Any) -> Scenario:
    root = _object(raw, "scenario", {"rack_id", "seed", "samples_per_phase", "nodes", "policy"})
    p = _object(root["policy"], "policy", set(Policy.__dataclass_fields__))
    policy = Policy(
        _integer(p["expected_gpus"], "expected_gpus", 1, 32),
        _text(p["expected_firmware"], "expected_firmware"),
        _integer(p["min_link_width"], "min_link_width", 1, 32),
        _number(p["temperature_warn_c"], "temperature_warn_c", 0, 150),
        _number(p["temperature_fail_c"], "temperature_fail_c", 0, 150),
        _number(p["power_warn_w"], "power_warn_w", 1, 2000),
        _number(p["power_fail_w"], "power_fail_w", 1, 2000),
        _integer(p["corrected_errors_fail"], "corrected_errors_fail", 1, 1000000),
        _number(p["throughput_warn_ratio"], "throughput_warn_ratio", 0.01, 2),
        _number(p["throughput_fail_ratio"], "throughput_fail_ratio", 0.01, 2),
        _number(p["reference_throughput"], "reference_throughput", 1, 1000000),
        _number(p["concurrency_warn_ratio"], "concurrency_warn_ratio", 0.01, 2),
        _number(p["concurrency_fail_ratio"], "concurrency_fail_ratio", 0.01, 2),
        _number(p["margin_warn_pct"], "margin_warn_pct", 0, 100),
        _number(p["margin_fail_pct"], "margin_fail_pct", 0, 100),
    )
    if not (policy.temperature_warn_c < policy.temperature_fail_c and
            policy.power_warn_w < policy.power_fail_w and
            policy.throughput_fail_ratio < policy.throughput_warn_ratio and
            policy.concurrency_fail_ratio < policy.concurrency_warn_ratio and
            policy.margin_fail_pct < policy.margin_warn_pct):
        raise ConfigError("warning and failure thresholds must be ordered correctly")
    if not isinstance(root["nodes"], list) or not 1 <= len(root["nodes"]) <= 128:
        raise ConfigError("nodes must contain 1 to 128 entries")
    nodes = []
    seen = set()
    kinds = {"thermal", "power", "link_width", "memory_errors", "throughput", "firmware",
             "concurrency", "margin"}
    for entry in root["nodes"]:
        n = _object(entry, "node", {"id", "gpu_count", "firmware", "link_width", "faults"})
        node_id = _id(n["id"], "node id")
        if node_id in seen:
            raise ConfigError(f"duplicate node id: {node_id}")
        seen.add(node_id)
        count = _integer(n["gpu_count"], "gpu_count", 0, 32)
        if not isinstance(n["faults"], list):
            raise ConfigError("faults must be an array")
        faults = []
        fault_keys = set()
        for item in n["faults"]:
            f = _object(item, "fault", {"kind", "gpu"})
            if not isinstance(f["kind"], str) or f["kind"] not in kinds:
                raise ConfigError(f"unknown fault kind: {f['kind']}")
            gpu = _integer(f["gpu"], "fault gpu", 0, max(0, count - 1))
            if count == 0 or (f["kind"], gpu) in fault_keys:
                raise ConfigError("fault must refer to an existing GPU and be unique")
            fault_keys.add((f["kind"], gpu))
            faults.append(Fault(f["kind"], gpu))
        nodes.append(Node(node_id, count, _text(n["firmware"], "firmware"),
                          _integer(n["link_width"], "link_width", 1, 32), tuple(faults)))
    samples = _integer(root["samples_per_phase"], "samples_per_phase", 2, 120)
    if sum(node.gpu_count for node in nodes) * samples * 5 > 250000:
        raise ConfigError("scenario exceeds the 250000 reading limit")
    return Scenario(_id(root["rack_id"], "rack_id"), _integer(root["seed"], "seed", 0, 2**32 - 1),
                    samples, tuple(nodes), policy)


def load_scenario(path: Path) -> Scenario:
    try:
        return parse_scenario(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON in {path}: {exc}") from exc


def record(value: Any) -> dict[str, Any]:
    return asdict(value)
