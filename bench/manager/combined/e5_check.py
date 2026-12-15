#!/usr/bin/env python3
"""E5 correctness probe and audit: upstream ONVM NFs in the combined chain.

E5 replaces the two stock ONVM forwarders of the combined (o2a) chain with
two unmodified upstream openNetVM examples (examples/upstream/README.md):

  service 1  payload_scan -i -s SIGNATURE   drops every frame whose UDP
                                            payload, read as a C string,
                                            contains SIGNATURE
  service 2  aes_encrypt                    AES-256-CTR over the whole UDP
                                            payload, fixed key and IV

Both NFs only act on IPv4 (TCP/)UDP, so E5 cannot use the benchmark
EtherType frames (include/bench_packet.h): payload_scan would drop them all
and aes_encrypt would forward them untouched. This probe sends IPv4/UDP
frames instead. The frame identity lives in headers neither NF touches
(UDP source port = per-run nonce, UDP destination port and IPv4 ID = the
sequence number, IPv4 source = flow), so every received frame is attributed
even if its payload is wrong. The destination 0.0.0.1 is a martian that the
Linux stack drops on input, so a frame that falls through XDP or reaches the
generator's kernel is never routed onward.

check_e5_frames() is the per-run correctness function: it rebuilds every
expected frame from the manifest and requires that exactly the frames of
non-signature flows arrive, once each, with headers unchanged apart from the
manager's MAC reflection and with the payload equal to the plaintext XORed
with the upstream AES-256-CTR keystream. The AES here is an independent
pure-Python implementation, checked against FIPS-197, SP 800-38A and the
vendored aes.c by tests/test_e5_real_nfs.py.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import socket
import struct
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ETH_P_IP = 0x0800
ETH_HEADER = 14
IPV4_HEADER = 20
UDP_HEADER = 8
L4_PAYLOAD_OFFSET = ETH_HEADER + IPV4_HEADER + UDP_HEADER  # payload_scan/aes_encrypt
FCS_SIZE = 4
DESTINATION_IP = bytes((0, 0, 0, 1))
SOURCE_NET = (198, 18, 0)  # RFC 2544 benchmarking range; flow f is .(f + 1)
MAX_FLOWS = 254
MAX_COUNT = 1 << 31
# Filler alphabet: a signature with a character outside it can only occur
# where the builder places it.
FILLER_ALPHABET = b"0123456789abcdef."
DEFAULT_SIGNATURE = "E5-BLOCK"
DEFAULT_FLOWS = 8
DEFAULT_BLOCKED_FLOWS = (2, 5)

# examples/upstream/aes_encrypt/aesencrypt.c: key[0] and iv[0].
UPSTREAM_AES_KEY = bytes.fromhex(
    "603deb1015ca71be2b73aef0857d7781"
    "1f352c073b6108d72d9810a30914dff4")
UPSTREAM_AES_IV = bytes(range(16))

OVERRIDE_LINE = re.compile(
    r"ONVM service (\d+) NF binary override: (\S+)")
READY_LINE = re.compile(r"ONVM NF READY: instance=\d+ service=(\d+)")


# --------------------------------------------------------------------------
# AES-256 forward cipher and CTR keystream (independent of the vendored C).

def _xtime(value: int) -> int:
    value <<= 1
    return (value ^ 0x11B) if value & 0x100 else value


def _gmul(a: int, b: int) -> int:
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = _xtime(a)
        b >>= 1
    return result


def _make_sbox() -> list[int]:
    inverse = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if _gmul(a, b) == 1:
                inverse[a] = b
                break
    sbox = []
    for a in range(256):
        b = inverse[a]
        s = b
        for shift in range(1, 5):
            s ^= ((b << shift) | (b >> (8 - shift))) & 0xFF
        sbox.append(s ^ 0x63)
    return sbox


_SBOX = _make_sbox()


def _expand_key_256(key: bytes) -> list[bytes]:
    if len(key) != 32:
        raise ValueError("AES-256 needs a 32-byte key")
    words = [key[i:i + 4] for i in range(0, 32, 4)]
    rcon = 1
    for i in range(8, 60):
        temp = words[i - 1]
        if i % 8 == 0:
            temp = bytes(_SBOX[x] for x in temp[1:] + temp[:1])
            temp = bytes((temp[0] ^ rcon,)) + temp[1:]
            rcon = _xtime(rcon)
        elif i % 8 == 4:
            temp = bytes(_SBOX[x] for x in temp)
        words.append(bytes(x ^ y for x, y in zip(words[i - 8], temp)))
    return [b"".join(words[r * 4:r * 4 + 4]) for r in range(15)]


def aes256_encrypt_block(key: bytes, block: bytes) -> bytes:
    """FIPS-197 AES-256 encryption of one 16-byte block."""
    if len(block) != 16:
        raise ValueError("AES block must be 16 bytes")
    round_keys = _expand_key_256(key)
    state = [x ^ y for x, y in zip(block, round_keys[0])]
    for round_index in range(1, 15):
        state = [_SBOX[x] for x in state]
        # state[r + 4c]; row r rotates left by r columns.
        state = [state[(r + 4 * ((c + r) % 4))]
                 for c in range(4) for r in range(4)]
        if round_index != 14:
            mixed = []
            for c in range(4):
                a0, a1, a2, a3 = state[4 * c:4 * c + 4]
                mixed += [
                    _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3,
                    a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3,
                    a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3),
                    _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2),
                ]
            state = mixed
        state = [x ^ y for x, y in zip(state, round_keys[round_index])]
    return bytes(state)


def aes256_ctr_keystream(key: bytes, iv: bytes, length: int) -> bytes:
    """Keystream of aes_encrypt_ctr(): 128-bit big-endian counter from iv."""
    counter = int.from_bytes(iv, "big")
    blocks = []
    for index in range((length + 15) // 16):
        value = (counter + index) % (1 << 128)
        blocks.append(aes256_encrypt_block(key, value.to_bytes(16, "big")))
    return b"".join(blocks)[:length]


# --------------------------------------------------------------------------
# Frames.

def parse_mac(value: str) -> bytes:
    octets = value.split(":")
    if len(octets) != 6:
        raise ValueError(f"invalid MAC address: {value}")
    try:
        result = bytes(int(octet, 16) for octet in octets)
    except ValueError as error:
        raise ValueError(f"invalid MAC address: {value}") from error
    return result


def format_mac(value: bytes) -> str:
    return ":".join(f"{octet:02x}" for octet in value)


def ipv4_checksum(header: bytes) -> int:
    total = sum(struct.unpack(f"!{len(header) // 2}H", header))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def payload_length(frame_size: int) -> int:
    return frame_size - FCS_SIZE - L4_PAYLOAD_OFFSET


def validate_signature(signature: str, frame_size: int) -> bytes:
    raw = signature.encode("ascii")
    # payload_scan copies -s with malloc(strlen) + strcpy (one byte over);
    # glibc's 24-byte minimum usable chunk absorbs that for <= 23 bytes.
    if not 1 <= len(raw) <= 23:
        raise ValueError("signature must be 1..23 ASCII characters")
    if any(byte <= 0x20 or byte >= 0x7F for byte in raw):
        raise ValueError("signature must be printable ASCII without spaces")
    if all(byte in FILLER_ALPHABET for byte in raw):
        raise ValueError("signature needs a character outside the filler alphabet")
    if len(raw) > payload_length(frame_size) - 1:
        raise ValueError("signature does not fit the UDP payload of this frame size")
    return raw


def make_manifest(*, frame_size: int, count: int, flows: int,
                  blocked_flows: Iterable[int], signature: str,
                  run_nonce: int, source_mac: str, peer_mac: str,
                  receive_mac: str, expected_source_mac: str) -> dict[str, Any]:
    """Validated description of one E5 run; the probe writes it as JSON."""
    blocked = sorted(set(blocked_flows))
    if not 64 <= frame_size <= 1518:
        raise ValueError("frame-size must be 64..1518 including FCS")
    if not 1 <= count <= MAX_COUNT:
        raise ValueError("count must be 1..2^31")
    if not 1 <= flows <= MAX_FLOWS:
        raise ValueError(f"flows must be 1..{MAX_FLOWS}")
    if any(not 0 <= flow < flows for flow in blocked):
        raise ValueError("blocked flows must be flow indexes below --flows")
    if not 1024 <= run_nonce <= 0xFFFF:
        raise ValueError("run nonce must be a UDP port 1024..65535")
    validate_signature(signature, frame_size)
    for mac in (source_mac, peer_mac, receive_mac, expected_source_mac):
        parse_mac(mac)
    return {
        "schema": "e5-upstream-nfs/1",
        "frame_size": frame_size,
        "count": count,
        "flows": flows,
        "blocked_flows": blocked,
        "signature": signature,
        "run_nonce": run_nonce,
        "source_mac": source_mac,
        "peer_mac": peer_mac,
        "receive_mac": receive_mac,
        "expected_source_mac": expected_source_mac,
        "destination_ip": socket.inet_ntoa(DESTINATION_IP),
        "aes_key": UPSTREAM_AES_KEY.hex(),
        "aes_iv": UPSTREAM_AES_IV.hex(),
        "chain": [
            {"service": 1, "nf": "payload_scan", "args": f"-i -s {signature}"},
            {"service": 2, "nf": "aes_encrypt", "args": "-d 3"},
        ],
    }


def flow_of(sequence: int, flows: int) -> int:
    return sequence % flows


def plaintext_payload(manifest: dict[str, Any], sequence: int) -> bytes:
    """Printable, NUL-terminated UDP payload; carries the signature iff the
    frame's flow is blocked, at a sequence-dependent offset."""
    length = payload_length(manifest["frame_size"])
    body_length = length - 1
    token = f"{sequence:08x}.".encode("ascii")
    body = bytearray((token * (body_length // len(token) + 1))[:body_length])
    if flow_of(sequence, manifest["flows"]) in manifest["blocked_flows"]:
        signature = manifest["signature"].encode("ascii")
        offset = sequence % (body_length - len(signature) + 1)
        body[offset:offset + len(signature)] = signature
    return bytes(body) + b"\0"


def frame_headers(manifest: dict[str, Any], sequence: int) -> bytes:
    """EtherType, IPv4 and UDP headers (frame bytes 12..41)."""
    length = payload_length(manifest["frame_size"])
    flow = flow_of(sequence, manifest["flows"])
    source_ip = bytes((*SOURCE_NET, flow + 1))
    ip = bytearray(struct.pack(
        "!BBHHHBBH4s4s", 0x45, 0, IPV4_HEADER + UDP_HEADER + length,
        sequence & 0xFFFF, 0x4000, 64, 17, 0, source_ip, DESTINATION_IP))
    ip[10:12] = ipv4_checksum(bytes(ip)).to_bytes(2, "big")
    udp = struct.pack("!HHHH", manifest["run_nonce"],
                      0x8000 | (sequence >> 16), UDP_HEADER + length, 0)
    return ETH_P_IP.to_bytes(2, "big") + bytes(ip) + udp


def build_frame(manifest: dict[str, Any], sequence: int) -> bytes:
    """The frame the probe transmits (without FCS)."""
    return (parse_mac(manifest["peer_mac"]) + parse_mac(manifest["source_mac"])
            + frame_headers(manifest, sequence)
            + plaintext_payload(manifest, sequence))


def payload_scan_drops(payload: bytes, signature: bytes) -> bool:
    """Upstream payload_scan -i: strstr() over the payload up to its first
    NUL; a hit drops the frame."""
    return signature in payload.split(b"\0", 1)[0]


def frame_identity(frame: bytes, run_nonce: int) -> int | None:
    """Sequence number of an E5 frame of this run, or None for other traffic."""
    if len(frame) < L4_PAYLOAD_OFFSET:
        return None
    if int.from_bytes(frame[12:14], "big") != ETH_P_IP or frame[14] != 0x45:
        return None
    if frame[23] != 17 or frame[30:34] != DESTINATION_IP:
        return None
    source_port, destination_port = struct.unpack("!HH", frame[34:38])
    if source_port != run_nonce or not destination_port & 0x8000:
        return None
    return ((destination_port & 0x7FFF) << 16) | int.from_bytes(frame[18:20], "big")


# --------------------------------------------------------------------------
# Correctness check (the function the per-run audit calls).

def check_e5_frames(manifest: dict[str, Any], frames: Iterable[bytes],
                    sent: int | None = None, error_limit: int = 20) -> dict[str, Any]:
    """Validate the frames received from one E5 run against the manifest.

    sent defaults to manifest["count"]. Passing requires every frame of a
    non-signature flow with sequence < sent exactly once and correct, and no
    frame of a signature flow.
    """
    sent = manifest["count"] if sent is None else sent
    if not 0 <= sent <= manifest["count"]:
        raise ValueError("sent must be 0..count")
    signature = manifest["signature"].encode("ascii")
    receive_mac = parse_mac(manifest["receive_mac"])
    expected_source_mac = parse_mac(manifest["expected_source_mac"])
    frame_length = manifest["frame_size"] - FCS_SIZE
    keystream = aes256_ctr_keystream(
        bytes.fromhex(manifest["aes_key"]), bytes.fromhex(manifest["aes_iv"]),
        payload_length(manifest["frame_size"]))
    counts = {key: 0 for key in (
        "ambient", "received", "valid", "duplicates", "unknown_sequence",
        "wrong_length", "wrong_mac", "header_mismatch", "signature_delivered",
        "payload_not_encrypted", "payload_corrupted")}
    errors: list[str] = []
    seen: set[int] = set()
    delivered_per_flow = [0] * manifest["flows"]

    def fail(kind: str, sequence: int, detail: str) -> None:
        counts[kind] += 1
        if len(errors) < error_limit:
            errors.append(f"seq {sequence}: {detail}")

    for frame in frames:
        sequence = frame_identity(frame, manifest["run_nonce"])
        if sequence is None:
            counts["ambient"] += 1
            continue
        counts["received"] += 1
        if sequence >= sent:
            fail("unknown_sequence", sequence, "sequence was never sent")
            continue
        if sequence in seen:
            fail("duplicates", sequence, "delivered more than once")
            continue
        seen.add(sequence)
        plaintext = plaintext_payload(manifest, sequence)
        if payload_scan_drops(plaintext, signature):
            fail("signature_delivered", sequence,
                 "payload carries the signature; payload_scan must drop it")
            continue
        if len(frame) != frame_length:
            fail("wrong_length", sequence, f"length {len(frame)} != {frame_length}")
            continue
        if frame[0:6] != receive_mac or frame[6:12] != expected_source_mac:
            fail("wrong_mac", sequence, "Ethernet addresses are not the reflected pair")
            continue
        if frame[12:L4_PAYLOAD_OFFSET] != frame_headers(manifest, sequence):
            fail("header_mismatch", sequence, "IPv4/UDP headers changed")
            continue
        payload = frame[L4_PAYLOAD_OFFSET:]
        if payload == bytes(x ^ y for x, y in zip(plaintext, keystream)):
            counts["valid"] += 1
            delivered_per_flow[flow_of(sequence, manifest["flows"])] += 1
        elif payload == plaintext:
            fail("payload_not_encrypted", sequence, "payload is still plaintext")
        else:
            fail("payload_corrupted", sequence,
                 "payload is neither the AES-256-CTR ciphertext nor plaintext")

    blocked = set(manifest["blocked_flows"])
    expected = [s for s in range(sent)
                if flow_of(s, manifest["flows"]) not in blocked]
    missing = [s for s in expected if s not in seen]
    for sequence in missing[:max(0, error_limit - len(errors))]:
        errors.append(f"seq {sequence}: expected but not received")
    per_flow = []
    for flow in range(manifest["flows"]):
        flow_sent = len(range(flow, sent, manifest["flows"]))
        per_flow.append({
            "flow": flow, "source_ip": "%d.%d.%d.%d" % (*SOURCE_NET, flow + 1),
            "signature": flow in blocked, "sent": flow_sent,
            "expected_delivered": 0 if flow in blocked else flow_sent,
            "delivered_valid": delivered_per_flow[flow],
        })
    failures = sum(counts[key] for key in counts
                   if key not in ("ambient", "received", "valid"))
    return {
        "passed": bool(sent > 0 and not missing and failures == 0
                       and counts["valid"] == len(expected)),
        "sent": sent,
        "expected_delivered": len(expected),
        "expected_dropped": sent - len(expected),
        "missing": len(missing),
        **counts,
        "per_flow": per_flow,
        "errors": errors,
    }


def check_manager_log(text: str, expected_binaries: dict[int, str]) -> list[str]:
    """Errors unless the manager logged each expected override and each of
    those services became READY."""
    overrides = {int(service): path for service, path in OVERRIDE_LINE.findall(text)}
    ready = {int(service) for service in READY_LINE.findall(text)}
    errors = []
    for service, path in sorted(expected_binaries.items()):
        if overrides.get(service) != path:
            errors.append(f"service {service}: manager did not launch {path} "
                          f"(logged {overrides.get(service)!r})")
        if service not in ready:
            errors.append(f"service {service}: never became READY")
    return errors


def audit_e5_run(probe_dir: Path, manager_log: Path | None = None,
                 expected_binaries: dict[int, str] | None = None) -> dict[str, Any]:
    """Audit one E5 run directory written by the probe subcommand."""
    manifest = json.loads((probe_dir / "manifest.json").read_text(encoding="utf-8"))
    probe = json.loads((probe_dir / "probe.json").read_text(encoding="utf-8"))
    frames = [bytes.fromhex(line) for line in
              (probe_dir / "received.hex").read_text(encoding="utf-8").split()]
    result = check_e5_frames(manifest, frames, sent=probe["sent"])
    result["probe_errors"] = probe.get("receive_errors", [])
    result["manager_log_errors"] = []
    if manager_log is not None:
        result["manager_log_errors"] = check_manager_log(
            manager_log.read_text(encoding="utf-8", errors="replace"),
            expected_binaries or {})
    if probe["sent"] != manifest["count"]:
        result["errors"].append(f"probe sent {probe['sent']} of {manifest['count']}")
    result["passed"] = bool(result["passed"] and not result["probe_errors"]
                            and not result["manager_log_errors"]
                            and probe["sent"] == manifest["count"])
    result["manifest"] = manifest
    return result


# --------------------------------------------------------------------------
# AF_PACKET probe (root, generator host).

def run_probe(args: argparse.Namespace) -> int:
    def interface_mac(name: str) -> str:
        return (Path("/sys/class/net") / name / "address").read_text(
            encoding="utf-8").strip()

    receive_interface = args.receive_interface or args.interface
    source_mac = args.source_mac or interface_mac(args.interface)
    manifest = make_manifest(
        frame_size=args.frame_size, count=args.count, flows=args.flows,
        blocked_flows=args.blocked_flows, signature=args.signature,
        run_nonce=args.run_nonce or random.SystemRandom().randint(1024, 0xFFFF),
        source_mac=source_mac, peer_mac=args.peer_mac,
        receive_mac=interface_mac(receive_interface),
        expected_source_mac=args.expected_source_mac or args.peer_mac)
    frames = [build_frame(manifest, s) for s in range(args.count)]
    blocked = set(manifest["blocked_flows"])
    expected = sum(1 for s in range(args.count)
                   if flow_of(s, args.flows) not in blocked)
    receive_mac = parse_mac(manifest["receive_mac"])
    expected_source_mac = parse_mac(manifest["expected_source_mac"])
    received: list[bytes] = []
    stats = {"ambient": 0, "receive_errors": []}
    sending_done = threading.Event()
    deadline = time.monotonic() + args.count / args.rate_pps + args.timeout + 1.0

    def receive() -> None:
        try:
            with socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                               socket.htons(ETH_P_IP)) as receiver:
                receiver.bind((receive_interface, 0))
                receiver.settimeout(0.1)
                settle = None
                while time.monotonic() < deadline:
                    if sending_done.is_set() and len(received) >= expected:
                        # Linger briefly so a late signature frame is seen.
                        settle = settle or time.monotonic() + 0.5
                        if time.monotonic() >= settle:
                            break
                    try:
                        frame, address = receiver.recvfrom(65535)
                    except TimeoutError:
                        continue
                    if len(address) > 2 and address[2] == socket.PACKET_OUTGOING:
                        continue
                    if (frame[0:6] != receive_mac or frame[6:12] != expected_source_mac
                            or frame_identity(frame, manifest["run_nonce"]) is None):
                        stats["ambient"] += 1
                        continue
                    received.append(frame)
        except OSError as error:
            stats["receive_errors"].append(str(error))

    receiver = threading.Thread(target=receive, name="e5-probe-rx")
    receiver.start()
    time.sleep(0.1)
    interval = 1.0 / args.rate_pps
    sent = 0
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0) as sender:
        sender.bind((args.interface, 0))
        started = time.monotonic()
        for sequence, frame in enumerate(frames):
            remaining = started + sequence * interval - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            sender.send(frame)
            sent += 1
    sending_done.set()
    receiver.join()

    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output / "received.hex").write_text(
        "".join(frame.hex() + "\n" for frame in received), encoding="utf-8")
    probe = {"generator": "e5-af-packet-ipv4-udp-probe", "sent": sent,
             "received": len(received), "ambient": stats["ambient"],
             "rate_pps": args.rate_pps, "interface": args.interface,
             "receive_interface": receive_interface,
             "receive_errors": stats["receive_errors"]}
    (args.output / "probe.json").write_text(
        json.dumps(probe, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(probe, sort_keys=True))
    return 0 if not stats["receive_errors"] else 1


def parse_flow_list(value: str) -> list[int]:
    if not value:
        return []
    try:
        return [int(item) for item in value.split(",")]
    except ValueError as error:
        raise argparse.ArgumentTypeError("flows must be comma-separated integers") from error


def parse_binary(value: str) -> tuple[int, str]:
    service, separator, path = value.partition("=")
    if not separator or not service.isdigit() or not path.startswith("/"):
        raise argparse.ArgumentTypeError("expected SERVICE=/absolute/path")
    return int(service), path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)

    probe = commands.add_parser("probe", help="send and capture E5 frames (root)")
    probe.add_argument("--interface", required=True, help="transmit interface")
    probe.add_argument("--receive-interface")
    probe.add_argument("--source-mac")
    probe.add_argument("--peer-mac", required=True, help="DUT ingress MAC")
    probe.add_argument("--expected-source-mac",
                       help="source MAC of returned frames (default --peer-mac)")
    probe.add_argument("--output", type=Path, required=True)
    probe.add_argument("--count", type=int, default=1000)
    probe.add_argument("--rate-pps", type=float, default=100.0)
    probe.add_argument("--frame-size", type=int, default=64)
    probe.add_argument("--flows", type=int, default=DEFAULT_FLOWS)
    probe.add_argument("--blocked-flows", type=parse_flow_list,
                       default=list(DEFAULT_BLOCKED_FLOWS))
    probe.add_argument("--signature", default=DEFAULT_SIGNATURE)
    probe.add_argument("--run-nonce", type=int, default=0)
    probe.add_argument("--timeout", type=float, default=3.0)

    audit = commands.add_parser("audit", help="validate a probe directory")
    audit.add_argument("--probe-dir", type=Path, required=True)
    audit.add_argument("--manager-log", type=Path)
    audit.add_argument("--expect-binary", type=parse_binary, action="append",
                       default=[], metavar="SERVICE=PATH")
    audit.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "probe":
        if args.rate_pps <= 0 or args.timeout <= 0:
            parser.error("rate-pps and timeout must be positive")
        return run_probe(args)
    result = audit_e5_run(args.probe_dir, args.manager_log, dict(args.expect_binary))
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    summary = {key: result[key] for key in (
        "passed", "sent", "expected_delivered", "valid", "missing",
        "signature_delivered", "payload_not_encrypted", "payload_corrupted")}
    print(json.dumps(summary, sort_keys=True))
    for error in result["errors"] + result["manager_log_errors"]:
        print(f"E5: {error}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
