#!/usr/bin/env python3
"""Render the packet journey at its acmsmall print width.

Usage: python3 make_packet_journey.py OUTPUT.pdf
"""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("pdf")
from matplotlib import pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle, Wedge


INK = "#1d2433"
EDGE = "#546274"
FLOW = "#63447c"
DMA = "#236247"
PACKET = "#dceee2"
METADATA = "#e9e0f2"
UNUSED = "#f3f5f7"
DASHED = (0, (3, 2))


def draw(output):
    width, height = 396, 333
    with plt.rc_context({"font.family": "DejaVu Sans", "pdf.fonttype": 42}):
        fig = plt.figure(figsize=(width / 72, height / 72))
        ax = fig.add_axes((0, 0, 1, 1), xlim=(0, width), ylim=(height, 0))
        ax.set_axis_off()

        def label(x, y, value, size=8, bold=False, align="center", color=INK):
            ax.text(x, y, value, ha=align, va="center", fontsize=size,
                    weight="bold" if bold else "normal", color=color)

        def line(x1, y1, x2, y2, color=EDGE, weight=0.7):
            ax.plot((x1, x2), (y1, y2), color=color, linewidth=weight)

        def arrow(x1, y1, x2, y2, color=FLOW, style=DASHED, connection="arc3"):
            ax.add_patch(FancyArrowPatch(
                (x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=7,
                linewidth=1, linestyle=style, color=color, shrinkA=0, shrinkB=0,
                connectionstyle=connection,
            ))

        def mbuf(x, y, active):
            fill = METADATA if active else UNUSED
            ax.add_patch(FancyBboxPatch(
                (x - 14, y - 8), 28, 16, boxstyle="round,pad=0,rounding_size=2",
                facecolor=fill, edgecolor=FLOW if active else EDGE, linewidth=0.7,
            ))
            line(x - 14, y - 2, x + 14, y - 2)
            line(x - 4, y - 2, x - 4, y + 8)
            line(x + 6, y - 2, x + 6, y + 8)

        def holder(x, y):
            ax.add_patch(Rectangle((x - 16, y - 6), 32, 12, facecolor=METADATA,
                                   edgecolor=FLOW, linewidth=0.8))
            line(x - 3, y - 6, x - 3, y + 6, FLOW)
            line(x + 5, y - 6, x + 5, y + 6, FLOW)

        def ring(x, y, name, radius=13):
            # One filled slot represents the descriptor being followed.
            for slot in range(8):
                start = 45 * slot
                ax.add_patch(Wedge(
                    (x, y), radius, start, start + 45, width=4,
                    facecolor=FLOW if slot == 5 else UNUSED,
                    edgecolor=EDGE, linewidth=0.55,
                ))
            label(x, y + 0.2, name, 7.5, True)

        def packet(x, y, identity):
            ax.add_patch(FancyBboxPatch(
                (x - 9, y - 6), 18, 12, boxstyle="round,pad=0,rounding_size=2",
                facecolor=PACKET, edgecolor=DMA, linewidth=0.8,
            ))
            label(x, y, identity, 8.5, True, color=DMA)

        def nic(x, y, port):
            ax.add_patch(FancyBboxPatch(
                (x - 13, y - 8), 26, 16, boxstyle="round,pad=0,rounding_size=2",
                facecolor=UNUSED, edgecolor=EDGE, linewidth=0.8,
            ))
            for pin in (-8, -4, 0, 4, 8):
                line(x + pin, y + 8, x + pin, y + 11)
            label(x, y, "NIC", 7.8, True)
            label(x, y + 18, f"Port {port}", 7.8)

        label(198, 9, "Pinned mbuf headers and their external buffers", 10.5, True)
        label(106, 26, "Pool A · afxdp_frames_A", 9, True)
        label(290, 26, "Pool B · MProc_pktmbuf_pool", 9, True)
        for slot in range(8):
            x = 14 + slot * 46
            center = x + 23
            identity = {1: "a", 6: "b"}.get(slot)
            mbuf(center, 44, bool(identity))
            arrow(center, 53, center, 69, EDGE, "solid")
            ax.add_patch(Rectangle((x, 71), 46, 19, facecolor="white",
                                   edgecolor=EDGE, linewidth=0.7))
            if identity:
                label(center + 4, 60, "buf_addr", 7.5, align="left", color=EDGE)
                packet(center, 80.5, identity)
        line(198, 71, 198, 90, EDGE, 1.4)
        label(106, 101, "Slice A · port 0 home", 8.2)
        label(198, 101, "Shared UMEM", 8.2, True)
        label(290, 101, "Slice B · port 1 home", 8.2)

        def route(top, crossing, first, last, identity, pool):
            rx, source, ipc, target, tx = 62, 126, 198, 270, 334
            y = top + 43
            line(2, top, 394, top, "#cdd4dc")
            native_first = crossing == "A2O"
            direction = "Native AF_XDP → OpenNetVM" if native_first else "OpenNetVM → Native AF_XDP"
            label(4, top + 9, f"{crossing}  {direction}", 9.5, True, "left")
            label(391, top + 9, f"Frame {identity} · slice {pool}", 8.5, True, "right", DMA)

            # The endpoint frame tokens refer to the highlighted slot above.
            # DMA arrows stop at the frame, outside the descriptor path.
            nic(19, y, first)
            nic(377, y, last)
            packet(19, y - 22, identity)
            packet(377, y - 22, identity)
            arrow(19, y - 8, 19, y - 16, DMA, "solid")
            arrow(377, y - 16, 377, y - 8, DMA, "solid")

            ring(rx, y, "RX")
            ring(ipc, y, "IPC")
            ring(tx, y, "TX")
            holder(source if native_first else target, y)
            mbuf(target if native_first else source, y, True)
            for x1, x2 in ((33, rx - 14), (rx + 14, source - 17),
                           (source + 17, ipc - 14), (ipc + 14, target - 17),
                           (target + 17, tx - 14), (tx + 14, 363)):
                arrow(x1, y, x2, y)

            label(source if native_first else target, y + 17, "Native holder", 8.5, True)
            onvm = target if native_first else source
            label(onvm, y + 17, "ONVM mbuf", 8.5, True)
            operation = "offset, len" if native_first else "guarded"
            label(onvm, y + 28, f"Pool {pool} · {operation}", 7.6)
            label(ipc, y + 17, f"{crossing} ring", 8.5, True)
            label(ipc, y + 28, "addr, len, route", 7.6)
            if native_first:
                label(306, y - 8, "guard", 7.4, color=FLOW)

            # The completion follows transmission on the egress port.
            cq_y = y + 41
            arrow(391, y + 8, tx + 12, cq_y,
                  connection="angle,angleA=90,angleB=180,rad=3")
            label(370, y + 32, "TX done", 7.4, color=FLOW)
            ring(tx, cq_y, "CQ", radius=11)
            arrow(tx - 12, cq_y, 290, cq_y)
            label(286, cq_y, f"Return frame {identity} to Pool {pool}", 8, True, "right")

        route(112, "A2O", 0, 1, "a", "A")
        route(212, "O2A", 1, 0, "b", "B")
        line(2, 314, 394, 314, "#cdd4dc")
        arrow(29, 324, 56, 324, DMA, "solid")
        label(62, 324, "Packet bytes (NIC DMA)", align="left")
        arrow(195, 324, 222, 324)
        label(228, 324, "Descriptor / address flow", align="left")

        fig.savefig(output, metadata={
            "Title": "XPM packet paths and pinned external-buffer pools",
            "CreationDate": None,
        })
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    draw(parser.parse_args().output)
