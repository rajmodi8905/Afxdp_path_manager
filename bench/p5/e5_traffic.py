#!/usr/bin/env python3
"""Payload files for capacitygen's IPv4/UDP mode (P5 experiment E5 at throughput).

The low-rate E5 oracle (bench/manager/combined/e5_check.py) varies the payload
per sequence and checks every frame in Python. At line rate the generator
instead sends one fixed payload per policy class and compares each delivered
payload with one precomputed ciphertext:

  plain     printable filler + NUL; payload_scan forwards it
  blocked   the same filler with the signature in the middle + NUL;
            payload_scan -i drops it (intentional policy filtering)
  expected  plain XOR the upstream AES-256-CTR keystream (fixed key and IV),
            i.e. what aes_encrypt writes over the whole UDP payload. With
            nf_router as the second NF the payload must arrive unchanged.

strstr() stops at the first NUL, so the position of that NUL sets how many
payload bytes the unmodified payload_scan reads. scan_bytes moves it forward
(BENCH_E5_SCAN_BYTES); by default the whole payload is scanned.

The AES implementation is e5_check's independent one (checked against FIPS-197,
SP 800-38A and the vendored aes.c by tests/test_e5_real_nfs.py).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench/manager/combined"))
import e5_check  # noqa: E402

# One flow in four is blocked (flows 3, 7, ..., 55 of 56): 25 % intentional
# filtering, the same share as the 750/250 low-rate correctness fixture.
DEFAULT_BLOCKED_FLOWS = ",".join(str(f) for f in range(3, 56, 4))
FILLER = b"0123456789abcdef."


def parse_blocked(spec: str, flows: int = 56) -> list[int]:
    try:
        values = [int(item) for item in spec.split(",")]
    except ValueError as error:
        raise ValueError(f"invalid blocked-flow list: {spec!r}") from error
    if not values or len(set(values)) != len(values) or any(not 0 <= v < flows for v in values):
        raise ValueError(f"blocked flows must be distinct flow ids below {flows}: {spec!r}")
    return sorted(values)


def payloads(frame_size: int, signature: str, second: str = "aes_encrypt",
             scan_bytes: int | None = None) -> dict[str, bytes]:
    raw = e5_check.validate_signature(signature, frame_size)
    length = e5_check.payload_length(frame_size)
    body = (FILLER * (length // len(FILLER) + 1))[:length - 1]
    scanned = length if scan_bytes is None else scan_bytes
    if not len(raw) < scanned <= length:
        raise ValueError(f"scan depth must be {len(raw) + 1}..{length} bytes: {scanned}")
    plain = body[:scanned - 1] + b"\0" + body[scanned:] + (b"\0" if scanned < length else b"")
    offset = (scanned - 1 - len(raw)) // 2
    blocked = plain[:offset] + raw + plain[offset + len(raw):]
    if second == "nf_router":
        keystream = bytes(length)
    elif second != "aes_encrypt":
        raise ValueError(f"unknown second NF: {second}")
    else:
        keystream = e5_check.aes256_ctr_keystream(e5_check.UPSTREAM_AES_KEY,
                                                  e5_check.UPSTREAM_AES_IV, length)
    expected = bytes(a ^ b for a, b in zip(plain, keystream))
    assert len(plain) == len(blocked) == len(expected) == length
    assert not e5_check.payload_scan_drops(plain, raw)
    assert e5_check.payload_scan_drops(blocked, raw)
    return {"plain": plain, "blocked": blocked, "expected": expected}


def prepare_generator_files(directory: Path, frame_size: int, signature: str,
                            blocked_spec: str = DEFAULT_BLOCKED_FLOWS,
                            flows: int = 56, second: str = "aes_encrypt",
                            scan_bytes: int | None = None) -> list[str]:
    """Write the three payload files and a manifest; return capacitygen options."""
    blocked = parse_blocked(blocked_spec, flows)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, data in payloads(frame_size, signature, second, scan_bytes).items():
        path = directory / f"{name}.bin"
        path.write_bytes(data)
        files[name] = {"path": str(path), "bytes": len(data),
                       "sha256": hashlib.sha256(data).hexdigest()}
    manifest = {"schema": "p5-e5-throughput-traffic/1", "frame_size": frame_size,
                "signature": signature, "blocked_flows": blocked, "flows": flows,
                "scan_bytes": scan_bytes or e5_check.payload_length(frame_size),
                "aes_key": e5_check.UPSTREAM_AES_KEY.hex(), "aes_iv": e5_check.UPSTREAM_AES_IV.hex(),
                "chain": [{"service": 1, "nf": "payload_scan", "args": f"-i -s {signature}"},
                          {"service": 2, "nf": second,
                           "args": "-d 3" if second == "aes_encrypt" else "-f nf_router/route.conf"}],
                "files": files}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return ["--ipv4-udp", "--payload", files["plain"]["path"],
            "--blocked-payload", files["blocked"]["path"],
            "--expected-payload", files["expected"]["path"],
            "--blocked-flows", ",".join(map(str, blocked))]
