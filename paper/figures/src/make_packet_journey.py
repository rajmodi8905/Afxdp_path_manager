#!/usr/bin/env python3
"""Render the packet journey at its acmsmall print width.

Usage: python3 make_packet_journey.py OUTPUT.pdf
"""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("pdf")
from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch


INK = "#1d2433"
MUTED = "#4a5568"
ACCENT = "#17618e"
PALE_BLUE = "#eef5fa"

ROUTES = (
    (
        "A2O · native to ONVM · frame stays in slice A",
        (
            ("Port 0 RX", "NIC DMA to A", "RX descriptor"),
            ("Native NFs", "Frame holder", "Addr, len, route"),
            ("A2O ring", "IPC descriptor", "Addr, len, route"),
            ("ONVM NFs", "Pool A mbuf", "Set offset, len"),
            ("Port 1 TX", "Guard, reflect", "TX descriptor"),
        ),
        "Port 1 completion → Pool A",
    ),
    (
        "O2A · ONVM to native · frame stays in slice B",
        (
            ("Port 1 RX", "NIC DMA to B", "RX descriptor"),
            ("ONVM NFs", "Pool B mbuf", "Guard on export"),
            ("O2A ring", "IPC descriptor", "Addr, len, route"),
            ("Native NFs", "Frame holder", "Addr, len, route"),
            ("Port 0 TX", "MAC swap", "TX descriptor"),
        ),
        "Port 0 completion → Pool B",
    ),
)


def draw(output):
    width, height = 396, 220
    with plt.rc_context({"font.family": "DejaVu Sans", "pdf.fonttype": 42}):
        fig = plt.figure(figsize=(width / 72, height / 72))
        ax = fig.add_axes((0, 0, 1, 1), xlim=(0, width), ylim=(height, 0))
        ax.set_axis_off()

        def label(x, y, value, size=8, bold=False, align="center", color=INK):
            ax.text(x, y, value, ha=align, va="center", fontsize=size,
                    weight="bold" if bold else "normal", color=color)

        def card(x, y, w, h, fill="white", edge=MUTED):
            ax.add_patch(FancyBboxPatch(
                (x, y), w, h, boxstyle="round,pad=0,rounding_size=3",
                facecolor=fill, edgecolor=edge, linewidth=0.7,
            ))

        def arrow(x1, y1, x2, y2):
            ax.annotate("", (x2, y2), (x1, y1), arrowprops={
                "arrowstyle": "-|>", "mutation_scale": 8, "lw": 0.8,
                "color": MUTED, "shrinkA": 0, "shrinkB": 0,
            })

        label(198, 8, "Pinned external-buffer pools over one shared UMEM", 10, True)
        for x, pool, name in ((2, "A", "afxdp_frames_A"), (202, "B", "MProc_pktmbuf_pool")):
            card(x, 18, 192, 43, "#f4f6f8")
            label(x + 96, 28, f"Pool {pool} · {name}", 8.5, True)
            label(x + 37, 48, "Pinned mbuf")
            arrow(x + 67, 49, x + 121, 49)
            label(x + 94, 42, "buf_addr", 7.5, color=MUTED)
            label(x + 154, 48, f"Slice {pool} frame")

        columns = ((2, 59), (74, 72), (159, 72), (244, 65), (322, 72))
        for top, (heading, stages, completion) in zip((74, 150), ROUTES):
            label(2, top, heading, 9, True, "left")
            y = top + 9
            for i, ((x, w), (title, line1, line2)) in enumerate(zip(columns, stages)):
                fill, edge = (PALE_BLUE, ACCENT) if i == 2 else ("white", MUTED)
                card(x, y, w, 40, fill, edge)
                label(x + w / 2, y + 10, title, 8.5, True)
                label(x + w / 2, y + 22, line1, 7.6)
                label(x + w / 2, y + 33, line2, 7.6)
            for (x, w), (next_x, _) in zip(columns, columns[1:]):
                arrow(x + w + 1, y + 20, next_x - 1, y + 20)
            arrow(359, y + 40, 359, y + 47)
            label(393, y + 54, completion, 8, True, "right")

        fig.savefig(output, metadata={
            "Title": "XPM packet paths and pinned external-buffer pools",
            "CreationDate": None,
        })
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    draw(parser.parse_args().output)
