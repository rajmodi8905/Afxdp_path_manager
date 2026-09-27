#!/usr/bin/env python3
"""Validate the benchmark metadata carried in UDP destination port 48879."""

from __future__ import annotations

import argparse
import dataclasses
import json
import socket
import struct
import time
from bisect import bisect_left
from pathlib import Path
from typing import Iterable, Optional

BENCH_MAGIC = 0x414D4D41
BENCH_UDP_PORT = 48879
BENCH_STRUCT = struct.Struct("!IIHHQ")
UINT32_MODULUS = 1 << 32
UINT32_MASK = UINT32_MODULUS - 1


@dataclasses.dataclass(frozen=True)
class BenchHeader:
    magic: int
    sequence: int
    hop_count: int
    path_id: int
    tx_timestamp: int

    @classmethod
    def unpack(cls, payload: bytes) -> "BenchHeader":
        if len(payload) < BENCH_STRUCT.size:
            raise ValueError(
                f"benchmark payload is {len(payload)} bytes; need {BENCH_STRUCT.size}"
            )
        return cls(*BENCH_STRUCT.unpack_from(payload))


def pack_header(
    sequence: int,
    path_id: int,
    hop_count: int = 0,
    tx_timestamp: int = 0,
    magic: int = BENCH_MAGIC,
) -> bytes:
    return BENCH_STRUCT.pack(
        magic & UINT32_MASK,
        sequence & UINT32_MASK,
        hop_count & 0xFFFF,
        path_id & 0xFFFF,
        tx_timestamp & ((1 << 64) - 1),
    )


class SequenceTracker:
    """Track a wrapping uint32 sequence using compact extended-number ranges."""

    def __init__(self, first_sequence: Optional[int] = None) -> None:
        self._configured_first = first_sequence
        self.first_extended: Optional[int] = first_sequence
        self.highest_extended: Optional[int] = None
        self.ranges: list[tuple[int, int]] = []
        self.duplicates = 0
        self.out_of_order = 0

    def _unwrap(self, sequence: int) -> int:
        if self.highest_extended is None:
            return sequence
        base = self.highest_extended & ~UINT32_MASK
        candidates = (
            base + sequence,
            base + sequence - UINT32_MODULUS,
            base + sequence + UINT32_MODULUS,
        )
        return min(candidates, key=lambda value: abs(value - self.highest_extended))

    def observe(self, sequence: int) -> None:
        sequence &= UINT32_MASK
        extended = self._unwrap(sequence)
        if self.first_extended is None:
            self.first_extended = extended

        starts = [item[0] for item in self.ranges]
        index = bisect_left(starts, extended)
        if index > 0 and self.ranges[index - 1][0] <= extended <= self.ranges[index - 1][1]:
            self.duplicates += 1
            return
        if index < len(self.ranges) and self.ranges[index][0] == extended:
            self.duplicates += 1
            return

        if self.highest_extended is not None and extended < self.highest_extended:
            self.out_of_order += 1

        start = end = extended
        if index > 0 and self.ranges[index - 1][1] + 1 == extended:
            start = self.ranges[index - 1][0]
            index -= 1
            self.ranges.pop(index)
        if index < len(self.ranges) and self.ranges[index][0] - 1 == extended:
            end = self.ranges[index][1]
            self.ranges.pop(index)
        self.ranges.insert(index, (start, end))

        if self.highest_extended is None or extended > self.highest_extended:
            self.highest_extended = extended

    @property
    def missing(self) -> int:
        if self.first_extended is None or self.highest_extended is None:
            return 0
        start = self.first_extended
        end = self.highest_extended
        if end < start:
            return 0
        unique = sum(
            max(0, min(right, end) - max(left, start) + 1)
            for left, right in self.ranges
            if right >= start and left <= end
        )
        return end - start + 1 - unique


class PathValidator:
    def __init__(
        self, expected_path: int, expected_hops: int, first_sequence: Optional[int]
    ) -> None:
        self.expected_path = expected_path
        self.expected_hops = expected_hops
        self.sequence = SequenceTracker(first_sequence)
        self.packets_seen = 0
        self.valid_packets = 0
        self.wrong_magic = 0
        self.wrong_path_id = 0
        self.wrong_hop_count = 0
        self.malformed_packets = 0

    def observe_malformed(self) -> None:
        self.packets_seen += 1
        self.malformed_packets += 1

    def observe(self, header: BenchHeader) -> None:
        self.packets_seen += 1
        if header.magic != BENCH_MAGIC:
            self.wrong_magic += 1
            return

        self.sequence.observe(header.sequence)
        good = True
        if header.path_id != self.expected_path:
            self.wrong_path_id += 1
            good = False
        if header.hop_count != self.expected_hops:
            self.wrong_hop_count += 1
            good = False
        if good:
            self.valid_packets += 1

    def result(self) -> dict[str, object]:
        result: dict[str, object] = {
            "expected_path_id": self.expected_path,
            "expected_hop_count": self.expected_hops,
            "packets_seen": self.packets_seen,
            "valid_packets": self.valid_packets,
            "wrong_magic": self.wrong_magic,
            "wrong_path_id": self.wrong_path_id,
            "wrong_hop_count": self.wrong_hop_count,
            "duplicates": self.sequence.duplicates,
            "out_of_order_packets": self.sequence.out_of_order,
            "missing_sequence_numbers": self.sequence.missing,
            "malformed_packets": self.malformed_packets,
        }
        result["passed"] = self.valid_packets > 0 and all(
            result[key] == 0
            for key in (
                "wrong_magic",
                "wrong_path_id",
                "wrong_hop_count",
                "duplicates",
                "out_of_order_packets",
                "missing_sequence_numbers",
                "malformed_packets",
            )
        )
        return result


def _parse_integer(value: object, field: str) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"{field} must be an integer or integer string")


def headers_from_jsonl(path: Path) -> Iterable[BenchHeader]:
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            try:
                if "header_hex" in record:
                    yield BenchHeader.unpack(bytes.fromhex(record["header_hex"]))
                else:
                    yield BenchHeader(
                        magic=_parse_integer(record["magic"], "magic"),
                        sequence=_parse_integer(record["sequence"], "sequence"),
                        hop_count=_parse_integer(record["hop_count"], "hop_count"),
                        path_id=_parse_integer(record["path_id"], "path_id"),
                        tx_timestamp=_parse_integer(
                            record.get("tx_timestamp", 0), "tx_timestamp"
                        ),
                    )
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{path}:{line_number}: {error}") from error


def benchmark_payload(frame: bytes) -> Optional[bytes]:
    if len(frame) < 14:
        return None
    ethertype = struct.unpack_from("!H", frame, 12)[0]
    offset = 14
    for _ in range(2):
        if ethertype not in (0x8100, 0x88A8):
            break
        if len(frame) < offset + 4:
            return None
        ethertype = struct.unpack_from("!H", frame, offset + 2)[0]
        offset += 4
    if ethertype != 0x0800 or len(frame) < offset + 20:
        return None

    version_ihl = frame[offset]
    if version_ihl >> 4 != 4:
        return None
    ip_header_length = (version_ihl & 0x0F) * 4
    if ip_header_length < 20 or len(frame) < offset + ip_header_length + 8:
        return None
    if frame[offset + 9] != socket.IPPROTO_UDP:
        return None
    fragment = struct.unpack_from("!H", frame, offset + 6)[0]
    if fragment & 0x1FFF:
        return None

    udp_offset = offset + ip_header_length
    destination_port = struct.unpack_from("!H", frame, udp_offset + 2)[0]
    if destination_port != BENCH_UDP_PORT:
        return None
    udp_length = struct.unpack_from("!H", frame, udp_offset + 4)[0]
    payload_end = min(len(frame), udp_offset + udp_length)
    return frame[udp_offset + 8 : payload_end]


def receive_live(
    interface: str, duration: float, max_packets: int, validator: PathValidator
) -> None:
    deadline = time.monotonic() + duration
    with socket.socket(
        socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003)
    ) as receiver:
        receiver.bind((interface, 0))
        while time.monotonic() < deadline:
            if max_packets and validator.packets_seen >= max_packets:
                break
            receiver.settimeout(min(0.25, max(0.001, deadline - time.monotonic())))
            try:
                frame = receiver.recv(65535)
            except TimeoutError:
                continue
            payload = benchmark_payload(frame)
            if payload is None:
                continue
            try:
                validator.observe(BenchHeader.unpack(payload))
            except ValueError:
                validator.observe_malformed()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--interface", help="live AF_PACKET receive interface")
    source.add_argument("--input-jsonl", type=Path, help="offline header fixture")
    parser.add_argument("--expected-path", type=lambda value: int(value, 0), required=True)
    parser.add_argument("--expected-hops", type=int, required=True)
    parser.add_argument("--first-sequence", type=lambda value: int(value, 0))
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--max-packets", type=int, default=0)
    parser.add_argument("--output", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not 0 <= args.expected_path <= 0xFFFF:
        raise SystemExit("--expected-path must fit uint16")
    if not 0 <= args.expected_hops <= 0xFFFF:
        raise SystemExit("--expected-hops must fit uint16")
    if args.first_sequence is not None and not 0 <= args.first_sequence <= UINT32_MASK:
        raise SystemExit("--first-sequence must fit uint32")
    if args.duration <= 0 or args.max_packets < 0:
        raise SystemExit("duration must be positive and max-packets non-negative")

    validator = PathValidator(
        args.expected_path, args.expected_hops, args.first_sequence
    )
    if args.input_jsonl:
        for header in headers_from_jsonl(args.input_jsonl):
            validator.observe(header)
    else:
        receive_live(args.interface, args.duration, args.max_packets, validator)

    result = validator.result()
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
