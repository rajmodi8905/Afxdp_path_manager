#!/usr/bin/env python3
"""Send bounded non-benchmark Ethernet traffic to warm the four-NF chain."""

from __future__ import annotations

import argparse
import json
import socket
import time
from pathlib import Path

FCS_SIZE = 4
NON_BENCHMARK_ETHERTYPE = 0x88B6


def parse_mac(value: str) -> bytes:
    parts = value.split(":")
    if len(parts) != 6:
        raise ValueError(f"invalid MAC address: {value}")
    try:
        result = bytes(int(part, 16) for part in parts)
    except ValueError as error:
        raise ValueError(f"invalid MAC address: {value}") from error
    if len(result) != 6:
        raise ValueError(f"invalid MAC address: {value}")
    return result


def build_frame(
    source_mac: bytes,
    destination_mac: bytes,
    frame_size: int,
    sequence: int,
) -> bytes:
    without_fcs = frame_size - FCS_SIZE
    header = (
        destination_mac
        + source_mac
        + NON_BENCHMARK_ETHERTYPE.to_bytes(2, "big")
        + sequence.to_bytes(4, "big")
    )
    if len(header) > without_fcs:
        raise ValueError(f"frame size {frame_size} is too small")
    return header + bytes(without_fcs - len(header))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--source-mac", required=True)
    parser.add_argument("--peer-mac", required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--rate-pps", type=float, required=True)
    parser.add_argument("--frame-size", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.duration <= 0 or args.rate_pps <= 0:
        raise SystemExit("duration and rate-pps must be positive")
    if not 64 <= args.frame_size <= 1518:
        raise SystemExit("frame-size must be 64..1518 including FCS")
    source_mac = parse_mac(args.source_mac)
    peer_mac = parse_mac(args.peer_mac)
    packet_count = max(1, round(args.duration * args.rate_pps))
    interval = 1.0 / args.rate_pps
    protocol = socket.htons(NON_BENCHMARK_ETHERTYPE)

    started = time.monotonic()
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, protocol) as sender:
        sender.bind((args.interface, 0))
        for sequence in range(packet_count):
            target = started + sequence * interval
            remaining = target - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            sender.send(
                build_frame(
                    source_mac,
                    peer_mac,
                    args.frame_size,
                    sequence & 0xFFFFFFFF,
                )
            )

    payload = {
        "generator": "raw-af-packet-nonbenchmark-warmup",
        "interface": args.interface,
        "source_mac": args.source_mac.lower(),
        "peer_mac": args.peer_mac.lower(),
        "frame_size": args.frame_size,
        "duration_seconds": args.duration,
        "rate_pps": args.rate_pps,
        "packet_count": packet_count,
        "ether_type": f"0x{NON_BENCHMARK_ETHERTYPE:04x}",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
