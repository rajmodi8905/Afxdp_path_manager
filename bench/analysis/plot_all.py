#!/usr/bin/env python3
"""Regenerate all six deterministic paper figures from saved result CSVs."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
from dataclasses import dataclass
from pathlib import Path

try:
    from .summarize import summarize_samples, write_summary
    from .validate import ValidatedResults, load_and_validate
except ImportError:
    from summarize import summarize_samples, write_summary
    from validate import ValidatedResults, load_and_validate


@dataclass(frozen=True)
class Figure:
    filename: str
    title: str
    variants: tuple[str, ...]
    metrics: tuple[str, ...]


FIGURES = (
    Figure(
        "figure-a.svg", "Figure A — XDP redirect vs DPDK L2fwd",
        ("xdp_redirect", "dpdk_l2fwd"), ("rx_gbps",),
    ),
    Figure(
        "figure-b.svg", "Figure B — Native combined manager vs FLASH vanilla",
        ("combined_manager_native_only", "flash_vanilla"),
        ("rx_gbps", "latency_p50_us", "latency_p99_us"),
    ),
    Figure(
        "figure-c.svg", "Figure C — ONVM compatibility vs original OpenNetVM",
        ("combined_manager_onvm_only", "upstream_open_netvm"),
        ("rx_gbps", "latency_p50_us", "latency_p99_us", "cycles_per_packet",
         "cache_misses_per_packet", "context_switches_per_million_packets"),
    ),
    Figure(
        "figure-d.svg", "Figure D — Combined manager vs KNI/NIC throughput",
        ("direct_internal_handoff", "kni_physical_recirculation"), ("rx_gbps",),
    ),
    Figure(
        "figure-e.svg", "Figure E — Combined manager vs KNI/NIC latency",
        ("direct_internal_handoff", "kni_physical_recirculation"),
        ("latency_p50_us", "latency_p99_us"),
    ),
    Figure(
        "figure-f.svg", "Figure F — Combined manager vs KNI/NIC efficiency",
        ("direct_internal_handoff", "kni_physical_recirculation"),
        ("cycles_per_packet", "cache_misses_per_packet",
         "context_switches_per_million_packets"),
    ),
)

LABELS = {
    "xdp_redirect": "XDP redirect",
    "dpdk_l2fwd": "DPDK L2fwd",
    "combined_manager_native_only": "Combined native",
    "flash_vanilla": "FLASH vanilla",
    "combined_manager_onvm_only": "Combined ONVM",
    "upstream_open_netvm": "Original OpenNetVM",
    "direct_internal_handoff": "Direct handoff",
    "kni_physical_recirculation": "KNI/NIC recirculation",
}
METRIC_LABELS = {
    "rx_gbps": "Throughput (Gb/s)",
    "latency_p50_us": "Latency p50 (us)",
    "latency_p99_us": "Latency p99 (us)",
    "cycles_per_packet": "CPU cycles/packet",
    "cache_misses_per_packet": "Cache misses/packet",
    "context_switches_per_million_packets": "Context switches/Mpacket",
}
COLORS = ("#0068a8", "#d1495b", "#2a9d68", "#8e5bb7")


def number(value: float) -> str:
    return format(value, ".6g")


def svg_text(x: float, y: float, value: str, **attributes: str) -> str:
    attrs = " ".join(f'{key.replace("_", "-")}="{html.escape(val)}"'
                     for key, val in attributes.items())
    return f'<text x="{x:.2f}" y="{y:.2f}" {attrs}>{html.escape(value)}</text>'


def render_figure(figure: Figure, rows: list[dict[str, object]],
                  min_repetitions: int = 5) -> str:
    lookup = {
        (str(row["variant"]), int(row["frame_size"]), str(row["metric"])): row
        for row in rows
    }
    sizes = sorted({
        int(row["frame_size"]) for row in rows
        if row["variant"] in figure.variants and row["metric"] in figure.metrics
    })
    if not sizes:
        raise ValueError(f"{figure.title}: no matching points")
    missing = [
        f"{variant}/{size}/{metric}"
        for metric in figure.metrics for variant in figure.variants for size in sizes
        if (variant, size, metric) not in lookup
    ]
    if missing:
        raise ValueError(f"{figure.title}: incomplete points: {', '.join(missing)}")

    width = 1100
    panel_height = 280
    height = 90 + panel_height * len(figure.metrics) + 70
    left, right, top = 105.0, 35.0, 75.0
    plot_width = width - left - right
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<g font-family="sans-serif" fill="#17202a">',
        svg_text(width / 2, 34, figure.title, text_anchor="middle", font_size="20",
                 font_weight="bold"),
    ]
    for metric_index, metric in enumerate(figure.metrics):
        panel_top = top + metric_index * panel_height
        panel_bottom = panel_top + 205
        maxima = [
            float(lookup[(variant, size, metric)]["maximum"])
            for variant in figure.variants for size in sizes
        ]
        y_max = max(maxima)
        if y_max == 0:
            y_max = 1.0
        y_max *= 1.08

        def x_pos(index: int) -> float:
            return left + (plot_width / 2 if len(sizes) == 1
                           else index * plot_width / (len(sizes) - 1))

        def y_pos(value: float) -> float:
            return panel_bottom - value / y_max * (panel_bottom - panel_top)

        for tick in range(5):
            value = y_max * tick / 4
            y = y_pos(value)
            parts.append(f'<line x1="{left:.2f}" y1="{y:.2f}" x2="{width-right:.2f}" '
                         'y2="{:.2f}" stroke="#d7dce0" stroke-width="1"/>'.format(y))
            parts.append(svg_text(left - 10, y + 4, number(value), text_anchor="end",
                                  font_size="11"))
        parts.append(f'<line x1="{left:.2f}" y1="{panel_top:.2f}" x2="{left:.2f}" '
                     f'y2="{panel_bottom:.2f}" stroke="#273746"/>')
        parts.append(f'<line x1="{left:.2f}" y1="{panel_bottom:.2f}" x2="{width-right:.2f}" '
                     f'y2="{panel_bottom:.2f}" stroke="#273746"/>')
        parts.append(svg_text(18, (panel_top + panel_bottom) / 2,
                              METRIC_LABELS[metric], font_size="13",
                              transform=f"rotate(-90 18 {(panel_top + panel_bottom) / 2:.2f})",
                              text_anchor="middle"))
        for index, size in enumerate(sizes):
            x = x_pos(index)
            parts.append(svg_text(x, panel_bottom + 20, str(size), text_anchor="middle",
                                  font_size="11"))
        parts.append(svg_text(width / 2, panel_bottom + 42, "Ethernet frame size (bytes)",
                              text_anchor="middle", font_size="12"))

        for variant_index, variant in enumerate(figure.variants):
            color = COLORS[variant_index]
            offset = (variant_index - (len(figure.variants) - 1) / 2) * 9
            coordinates: list[tuple[float, float]] = []
            for size_index, size in enumerate(sizes):
                row = lookup[(variant, size, metric)]
                x = x_pos(size_index) + offset
                y_min = y_pos(float(row["minimum"]))
                y_q1 = y_pos(float(row["q1"]))
                y_median = y_pos(float(row["median"]))
                y_q3 = y_pos(float(row["q3"]))
                y_maximum = y_pos(float(row["maximum"]))
                parts.extend([
                    f'<line x1="{x:.2f}" y1="{y_maximum:.2f}" x2="{x:.2f}" '
                    f'y2="{y_min:.2f}" stroke="{color}" stroke-width="1.5"/>',
                    f'<line x1="{x-4:.2f}" y1="{y_maximum:.2f}" x2="{x+4:.2f}" '
                    f'y2="{y_maximum:.2f}" stroke="{color}"/>',
                    f'<line x1="{x-4:.2f}" y1="{y_min:.2f}" x2="{x+4:.2f}" '
                    f'y2="{y_min:.2f}" stroke="{color}"/>',
                    f'<line x1="{x:.2f}" y1="{y_q3:.2f}" x2="{x:.2f}" '
                    f'y2="{y_q1:.2f}" stroke="{color}" stroke-width="5"/>',
                ])
                coordinates.append((x, y_median))
            if len(coordinates) > 1:
                points = " ".join(f"{x:.2f},{y:.2f}" for x, y in coordinates)
                parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" '
                             'stroke-width="2"/>')
            for x, y in coordinates:
                parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="{color}"/>')
        legend_y = panel_top - 16
        for variant_index, variant in enumerate(figure.variants):
            legend_x = left + variant_index * 260
            color = COLORS[variant_index]
            parts.append(f'<line x1="{legend_x:.2f}" y1="{legend_y:.2f}" '
                         f'x2="{legend_x+24:.2f}" y2="{legend_y:.2f}" '
                         f'stroke="{color}" stroke-width="3"/>')
            parts.append(svg_text(legend_x + 31, legend_y + 4, LABELS[variant], font_size="12"))
    parts.extend([
        svg_text(width / 2, height - 18,
                 "Point: median; thick bar: IQR; whisker: min–max; "
                 f"minimum {min_repetitions} repetitions",
                 text_anchor="middle", font_size="11"),
        "</g>", "</svg>", "",
    ])
    return "\n".join(parts)


def generate(inputs: list[Path], output: Path, min_repetitions: int = 5) -> list[Path]:
    validated: ValidatedResults = load_and_validate(inputs, min_repetitions)
    rows = summarize_samples(validated.samples)
    # Validate and render every panel before touching the destination. Missing
    # comparisons can therefore never leave a partially updated figure set.
    rendered = {
        figure.filename: render_figure(figure, rows, min_repetitions)
        for figure in FIGURES
    }
    output.mkdir(parents=True, exist_ok=True)
    write_summary(output / "analysis-summary.csv", rows)
    generated: list[Path] = []
    for figure in FIGURES:
        destination = output / figure.filename
        destination.write_text(rendered[figure.filename], encoding="utf-8")
        generated.append(destination)
    figure_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in generated
    }
    manifest = {
        "build_mode": validated.build_mode,
        "figures": figure_hashes,
        "minimum_repetitions": min_repetitions,
        "source_sha256": validated.source_sha256,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return generated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-repetitions", type=int, default=5)
    args = parser.parse_args()
    generated = generate(args.input, args.output, args.min_repetitions)
    for path in generated:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
