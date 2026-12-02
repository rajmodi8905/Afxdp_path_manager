#!/usr/bin/env python3
"""Send and receive low-rate benchmark EtherType frames for correctness."""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "bench/common"))
import path_validator as pv

ETH_HEADER_SIZE = 14
FCS_SIZE = 4


def parse_mac(value: str) -> bytes:
    octets = value.split(":")
    if len(octets) != 6:
        raise ValueError(f"invalid MAC address: {value}")
    try:
        result = bytes(int(octet, 16) for octet in octets)
    except ValueError as error:
        raise ValueError(f"invalid MAC address: {value}") from error
    if len(result) != 6:
        raise ValueError(f"invalid MAC address: {value}")
    return result


def interface_mac(interface: str) -> bytes:
    value = (
        Path("/sys/class/net") / interface / "address"
    ).read_text(encoding="utf-8").strip()
    return parse_mac(value)


def format_mac(value: bytes) -> str:
    return ":".join(f"{octet:02x}" for octet in value)


def build_frame(
    source_mac: bytes,
    destination_mac: bytes,
    frame_size: int,
    sequence: int,
    path_id: int,
    timestamp_ns: int,
) -> bytes:
    without_fcs = frame_size - FCS_SIZE
    header = (
        destination_mac
        + source_mac
        + pv.BENCH_ETHERTYPE.to_bytes(2, "big")
        + pv.pack_header(sequence, path_id, 0, timestamp_ns)
    )
    if len(header) > without_fcs:
        raise ValueError(
            f"frame size {frame_size} cannot hold benchmark header"
        )
    return header + bytes(without_fcs - len(header))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True,
                        help="transmit interface")
    parser.add_argument("--receive-interface",
                        help="receive interface (defaults to transmit interface)")
    parser.add_argument("--source-mac",
                        help="transmit source MAC (defaults to transmit interface MAC)")
    parser.add_argument("--peer-mac", required=True)
    parser.add_argument(
        "--expected-source-mac",
        help="expected final source MAC (defaults to --peer-mac)",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--rate-pps", type=float, default=1000.0)
    parser.add_argument("--frame-size", type=int, default=64)
    parser.add_argument("--path-id", type=lambda value: int(value, 0), default=1)
    parser.add_argument(
        "--send-path-id",
        type=lambda value: int(value, 0),
        help="wire path ID before a tested transition (defaults to --path-id)",
    )
    parser.add_argument("--expected-hops", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=3.0)
    args = parser.parse_args()

    if args.count <= 0 or args.rate_pps <= 0 or args.timeout <= 0:
        raise SystemExit("count, rate-pps, and timeout must be positive")
    if not 64 <= args.frame_size <= 1518:
        raise SystemExit("frame-size must be 64..1518 including FCS")
    if not 0 <= args.path_id <= 0xFFFF:
        raise SystemExit("path-id must fit uint16")
    send_path_id = args.path_id if args.send_path_id is None else args.send_path_id
    if not 0 <= send_path_id <= 0xFFFF:
        raise SystemExit("send-path-id must fit uint16")
    if not 0 <= args.expected_hops <= 0xFFFF:
        raise SystemExit("expected-hops must fit uint16")

    receive_interface = args.receive_interface or args.interface
    source_mac = (parse_mac(args.source_mac) if args.source_mac
                  else interface_mac(args.interface))
    receive_mac = interface_mac(receive_interface)
    peer_mac = parse_mac(args.peer_mac)
    expected_source_mac = (
        parse_mac(args.expected_source_mac)
        if args.expected_source_mac else peer_mac
    )
    validator = pv.PathValidator(
        args.path_id, expected_hops=args.expected_hops, first_sequence=0
    )
    latency_us: list[float] = []
    received_headers: list[dict[str, int]] = []
    receive_errors: list[str] = []
    sending_done = threading.Event()
    protocol = socket.htons(pv.BENCH_ETHERTYPE)

    def receive() -> None:
        deadline = time.monotonic() + args.count / args.rate_pps + args.timeout
        try:
            with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, protocol) as receiver:
                receiver.bind((receive_interface, 0))
                receiver.settimeout(0.1)
                while time.monotonic() < deadline:
                    if sending_done.is_set() and validator.valid_packets >= args.count:
                        break
                    try:
                        frame, address = receiver.recvfrom(65535)
                    except TimeoutError:
                        continue
                    if len(address) > 2 and address[2] == socket.PACKET_OUTGOING:
                        continue
                    if len(frame) < ETH_HEADER_SIZE:
                        continue
                    if (frame[0:6] != receive_mac or
                            frame[6:12] != expected_source_mac):
                        continue
                    payload = pv.benchmark_payload(frame)
                    if payload is None:
                        continue
                    try:
                        header = pv.BenchHeader.unpack(payload)
                    except ValueError:
                        validator.observe_malformed()
                        continue
                    observed_ns = time.monotonic_ns()
                    received_headers.append({
                        "sequence": header.sequence, "magic": header.magic,
                        "path_id": header.path_id, "hop_count": header.hop_count,
                        "tx_timestamp_ns": header.tx_timestamp,
                        "rx_timestamp_ns": observed_ns,
                    })
                    validator.observe(header)
                    if header.magic == pv.BENCH_MAGIC:
                        elapsed = time.monotonic_ns() - header.tx_timestamp
                        if elapsed >= 0:
                            latency_us.append(elapsed / 1000.0)
        except OSError as error:
            receive_errors.append(str(error))

    receiver_thread = threading.Thread(target=receive, name="xdp-probe-rx")
    receiver_thread.start()
    time.sleep(0.1)
    interval = 1.0 / args.rate_pps
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, protocol) as sender:
        sender.bind((args.interface, 0))
        # Socket setup must not consume the first pacing interval and cause
        # an unintended catch-up burst at the start of a correctness run.
        started = time.monotonic()
        for sequence in range(args.count):
            target = started + sequence * interval
            remaining = target - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            timestamp = time.monotonic_ns()
            sender.send(
                build_frame(
                    source_mac,
                    peer_mac,
                    args.frame_size,
                    sequence,
                    send_path_id,
                    timestamp,
                )
            )
    sending_done.set()
    receiver_thread.join()
    if receive_errors:
        raise SystemExit(f"receiver failed: {receive_errors[0]}")

    result = validator.result()
    result["expected_packets"] = args.count
    result["frame_size"] = args.frame_size
    result["interface"] = args.interface
    result["receive_interface"] = receive_interface
    result["source_mac"] = format_mac(source_mac)
    result["receive_mac"] = format_mac(receive_mac)
    result["expected_source_mac"] = format_mac(expected_source_mac)
    result["path_id"] = args.path_id
    result["send_path_id"] = send_path_id
    result["expected_hops"] = args.expected_hops
    result["passed"] = bool(
        result["passed"] and result["valid_packets"] == args.count
    )
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "validation.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.output / "latency-us.txt").write_text(
        "".join(f"{value:.6f}\n" for value in latency_us), encoding="utf-8"
    )
    (args.output / "received-headers.jsonl").write_text(
        "".join(json.dumps(header, sort_keys=True) + "\n"
                for header in received_headers), encoding="utf-8"
    )
    (args.output / "generator.json").write_text(
        json.dumps(
            {
                "generator": "raw-af-packet-correctness-probe",
                "interface": args.interface,
                "receive_interface": receive_interface,
                "source_mac": format_mac(source_mac),
                "receive_mac": format_mac(receive_mac),
                "peer_mac": args.peer_mac,
                "expected_source_mac": (
                    format_mac(expected_source_mac)
                ),
                "frame_size": args.frame_size,
                "packet_count": args.count,
                "rate_pps": args.rate_pps,
                "expected_hops": args.expected_hops,
                "send_path_id": send_path_id,
                "expected_path_id": args.path_id,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
