"""Self-contained HTML reports and portable run artifacts."""

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import csv
import io
import json
import tempfile

from .checks import overall
from .models import CheckResult, Reading, Scenario
from .simulation import PHASES

SCHEMA_VERSION = 1


def _write(path: Path, content: str) -> None:
    """Replace a single artifact atomically within its destination directory."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                     dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_run(directory: Path, scenario: Scenario, readings: list[Reading],
             checks: list[CheckResult], workers: int, overwrite: bool = False) -> dict:
    if directory.exists() and any(directory.iterdir()) and not overwrite:
        raise ValueError(f"{directory} is not empty; choose another output or use --overwrite")
    directory.mkdir(parents=True, exist_ok=True)
    counts = Counter(check.severity for check in checks)
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": "simulated",
        "workers": workers,
        "scenario": asdict(scenario),
        "summary": {"status": overall(checks), "checks": len(checks),
                    **{level: counts[level] for level in ("pass", "warn", "fail")}},
        "checks": [asdict(check) for check in checks],
    }
    _write(directory / "run.json", json.dumps(metadata, indent=2, allow_nan=False) + "\n")
    _write(directory / "telemetry.jsonl", "".join(
        json.dumps(asdict(reading), allow_nan=False) + "\n" for reading in readings))
    csv_buffer = io.StringIO(newline="")
    writer = csv.writer(csv_buffer)
    writer.writerow(["node", "gpu", "check", "severity", "summary", "evidence", "recommendation"])
    for check in checks:
        writer.writerow([check.node_id, "" if check.gpu is None else check.gpu, check.check,
                         check.severity, check.summary, json.dumps(check.evidence, sort_keys=True),
                         check.recommendation])
    _write(directory / "checks.csv", csv_buffer.getvalue())
    _write(directory / "report.html", render_report(metadata, readings))
    return metadata


def read_run(directory: Path) -> tuple[dict, list[Reading]]:
    metadata = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported run schema")
    with (directory / "telemetry.jsonl").open(encoding="utf-8") as stream:
        readings = [Reading(**json.loads(line)) for line in stream if line.strip()]
    return metadata, readings


def write_report(path: Path, metadata: dict, readings: list[Reading]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, render_report(metadata, readings))


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _badge(status: str) -> str:
    status = status if status in ("pass", "warn", "fail") else "unknown"
    return f'<span class="badge {status}">{status.upper()}</span>'


def _status(checks: list[dict]) -> str:
    levels = {check["severity"] for check in checks}
    return "fail" if "fail" in levels else "warn" if "warn" in levels else "pass"


def _chart(readings: list[Reading], samples: int) -> str:
    if not readings:
        return '<p class="muted">No telemetry available.</p>'
    by_tick: dict[int, float] = {}
    for reading in readings:
        by_tick[reading.tick] = max(by_tick.get(reading.tick, float("-inf")), reading.temperature_c)
    values = sorted(by_tick.items())
    low = min(30.0, min(value for _, value in values) - 5)
    high = max(100.0, max(value for _, value in values) + 5)
    left, right, top, bottom = 44, 688, 16, 136
    total = max(samples * len(PHASES) - 1, 1)
    x = lambda tick: left + (right - left) * tick / total
    y = lambda value: top + (bottom - top) * (high - value) / (high - low)
    points = " ".join(f"{x(tick):.1f},{y(value):.1f}" for tick, value in values)
    bands = []
    colors = ("#eef4f9", "#fff2df", "#fce9da", "#eee9fb", "#e7f5ef")
    for index, (phase, color) in enumerate(zip(PHASES, colors)):
        start = max(left, x(index * samples))
        end = min(right, x((index + 1) * samples))
        bands.append(f'<rect x="{start:.1f}" y="{top}" width="{end-start:.1f}" '
                     f'height="{bottom-top}" fill="{color}"/>'
                     f'<text x="{(start+end)/2:.1f}" y="158" text-anchor="middle">{phase.title()}</text>')
    grid = []
    for index in range(4):
        value = low + (high - low) * index / 3
        yy = y(value)
        grid.append(f'<line x1="{left}" x2="{right}" y1="{yy:.1f}" y2="{yy:.1f}" '
                    f'stroke="#cbd5df" stroke-dasharray="3 4"/>'
                    f'<text x="37" y="{yy+4:.1f}" text-anchor="end">{value:.0f}°</text>')
    return (f'<svg class="chart" viewBox="0 0 704 172" role="img" '
            f'aria-label="Highest GPU temperature by sample across all workload phases">'
            f'{"".join(bands)}{"".join(grid)}'
            f'<polyline points="{points}" fill="none" stroke="#176a80" stroke-width="2.8" '
            f'stroke-linejoin="round" stroke-linecap="round"/></svg>')


def _check_row(check: dict) -> str:
    device = "Node" if check["gpu"] is None else f'GPU {check["gpu"]}'
    evidence = " · ".join(f"{key}={json.dumps(value, ensure_ascii=False)}"
                          for key, value in check["evidence"].items())
    recommendation = (f'<p class="recommendation">{_e(check["recommendation"])}</p>'
                      if check["recommendation"] else "")
    return (f'<tr><td>{_badge(check["severity"])}</td><td>{_e(device)}</td>'
            f'<td><strong>{_e(check["check"])}</strong><br><span class="muted">{_e(check["summary"])}</span></td>'
            f'<td><code>{_e(evidence)}</code>{recommendation}</td></tr>')


def render_report(metadata: dict, readings: list[Reading]) -> str:
    scenario, summary = metadata["scenario"], metadata["summary"]
    checks = metadata["checks"]
    checks_by_node: dict[str, list[dict]] = defaultdict(list)
    readings_by_node: dict[str, list[Reading]] = defaultdict(list)
    for check in checks:
        checks_by_node[check["node_id"]].append(check)
    for reading in readings:
        readings_by_node[reading.node_id].append(reading)
    rows, details = [], []
    for node in scenario["nodes"]:
        node_id = node["id"]
        node_checks = checks_by_node[node_id]
        counts = Counter(check["severity"] for check in node_checks)
        samples = readings_by_node[node_id]
        peak = f'{max(r.temperature_c for r in samples):.1f} °C' if samples else "No data"
        rows.append(f'<tr><td><a href="#node-{_e(node_id)}">{_e(node_id)}</a></td>'
                    f'<td>{node["gpu_count"]}</td><td>{_badge(_status(node_checks))}</td>'
                    f'<td>{_e(peak)}</td><td>{counts["warn"]} / {counts["fail"]}</td></tr>')
        flagged = [check for check in node_checks if check["severity"] != "pass"]
        passed = [check for check in node_checks if check["severity"] == "pass"]
        table = lambda entries: ('<div class="table-wrap"><table><thead><tr><th>Status</th>'
                                 '<th>Device</th><th>Check</th><th>Evidence</th></tr></thead><tbody>'
                                 + "".join(_check_row(check) for check in entries) + '</tbody></table></div>')
        findings = table(flagged) if flagged else '<p class="muted">No warnings or failures.</p>'
        details.append(f'<section id="node-{_e(node_id)}"><h2>{_e(node_id)} '
                       f'{_badge(_status(node_checks))}</h2><h3>Findings</h3>{findings}'
                       f'<details><summary>Passed checks ({len(passed)})</summary>'
                       f'{table(passed)}</details></section>')
    cards = [
        ("Nodes", len(scenario["nodes"])),
        ("GPUs", sum(node["gpu_count"] for node in scenario["nodes"])),
        ("Warnings", summary["warn"]),
        ("Failures", summary["fail"]),
    ]
    card_html = "".join(f'<div class="card"><span>{_e(label)}</span><b>{value}</b></div>'
                        for label, value in cards)
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>GPU rack validation · {_e(scenario["rack_id"])}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f7fa;color:#172b3a;font:15px/1.5 system-ui,sans-serif}}
main{{max-width:1120px;margin:auto;padding:28px 20px 64px}}header{{background:#17384a;color:white;padding:30px 0}}
header .inner{{max-width:1120px;margin:auto;padding:0 20px}}h1,h2,h3,p{{margin:0 0 12px}}h1{{font-size:clamp(26px,5vw,42px);line-height:1.2}}
h2{{font-size:22px}}h3{{font-size:16px}}.eyebrow{{font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:#b9dce7}}
.muted,small{{color:#526777}}.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}}
.card,section{{background:white;border:1px solid #d8e2ea;border-radius:12px}}.card{{padding:16px}}.card span{{color:#526777;display:block}}
.card b{{font-size:30px}}section{{padding:20px;margin-bottom:18px;scroll-margin-top:12px}}.badge{{display:inline-block;padding:3px 9px;border-radius:20px;font-size:11px;font-weight:750;letter-spacing:.04em;vertical-align:middle}}
.pass{{background:#d9f2e3;color:#185b35}}.warn{{background:#fff0ca;color:#754700}}.fail{{background:#ffe0df;color:#8c2420}}.unknown{{background:#e6ebef;color:#415466}}
.chart{{display:block;width:100%;max-height:260px}}svg text{{font:12px system-ui,sans-serif;fill:#526777}}
.table-wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;text-align:left}}th,td{{padding:10px 8px;border-bottom:1px solid #e1e8ee;vertical-align:top}}
th{{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:#526777}}a{{color:#12657a}}code{{font-size:12px;overflow-wrap:anywhere}}
.recommendation{{margin:6px 0 0;color:#526777}}details{{margin-top:14px}}summary{{cursor:pointer;font-weight:600}}footer{{color:#526777;font-size:13px}}
@media(max-width:600px){{.cards{{grid-template-columns:repeat(2,1fr)}}section{{padding:14px}}main{{padding:16px 10px}}}}
</style></head><body><header><div class="inner"><p class="eyebrow">GPU rack validation · Simulated telemetry</p>
<h1>{_e(scenario["rack_id"])} {_badge(summary["status"])}</h1>
<p>{_e(metadata["created_at"])} · {summary["checks"]} checks · {metadata["workers"]} workers</p></div></header>
<main><div class="cards">{card_html}</div>
<section><h2>Peak temperature by sample</h2><p class="muted">Highest device temperature across the rack during each phase.</p>
{_chart(readings, scenario["samples_per_phase"])}</section>
<section><h2>Node overview</h2><div class="table-wrap"><table><thead><tr><th>Node</th><th>GPUs</th>
<th>Status</th><th>Peak temperature</th><th>Warn / fail</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>
{"".join(details)}<footer>Generated from synthetic telemetry. Thresholds are example policy values, not NVIDIA hardware specifications.</footer>
</main></body></html>'''
