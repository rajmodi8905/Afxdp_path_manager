#!/usr/bin/env python3
"""Run reproducible, fail-closed paper experiment repetitions."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = {
    "combined": {
        "runner": ROOT / "bench/manager/combined/run.sh",
        "csv": "b4-combined.csv",
        "audit": "combined-summary.json",
        "artifacts": [
            ROOT / "onvm/onvm_mgr/build/onvm_mgr_combined",
            ROOT / "onvm/onvm_mgr/afxdp/af_xdp_kern.o",
            ROOT / "examples/simple_forward/build/simple_forward",
            ROOT / "examples/bridge/build/bridge",
        ],
    },
    "kni": {
        "runner": ROOT / "bench/baselines/kni_nic/run.sh",
        "csv": "b4-kni-nic.csv",
        "audit": "kni-nic-summary.json",
        "artifacts": [
            ROOT / "bench/baselines/kni_nic/build/kni_nic",
            ROOT / "bench/baselines/kni_nic/reflector_loader",
            ROOT / "bench/baselines/kni_nic/kni_reflector_kern.o",
            ROOT / "bench/.build/kni_bridge/build-manifest.json",
            ROOT / "bench/.build/kni_bridge/source/kernel/linux/kni/rte_kni.ko",
            ROOT / "onvm/onvm_mgr/build/onvm_mgr_combined",
            ROOT / "onvm/onvm_mgr/afxdp/af_xdp_kern.o",
        ],
    },
}


def parse_sizes(value: str) -> list[int]:
    try:
        sizes = [int(item) for item in value.split(",")]
    except ValueError as error:
        raise argparse.ArgumentTypeError("sizes must be comma-separated integers") from error
    if not sizes or len(set(sizes)) != len(sizes) or any(
            size < 64 or size > 1518 for size in sizes):
        raise argparse.ArgumentTypeError("sizes must be unique values from 64 to 1518")
    return sizes


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_output(*args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True,
    )
    return completed.stdout.strip()


def validate_child(directory: Path, spec: dict[str, Any], threshold: float,
                   frame_size: int) -> dict[str, str]:
    audit = load_json(directory / spec["audit"])
    if audit.get("passed") is not True:
        raise ValueError(f"{directory}: correctness audit failed")
    child_metadata = load_json(directory / "metadata.json")
    if child_metadata.get("build_mode") != "release":
        raise ValueError(f"{directory}: child did not use a release build")
    if child_metadata.get("frame_size") != frame_size:
        raise ValueError(f"{directory}: metadata frame size mismatch")
    with (directory / spec["csv"]).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 1:
        raise ValueError(f"{directory}: expected exactly one normalized row")
    row = rows[0]
    if row.get("correctness_pass") != "true":
        raise ValueError(f"{directory}: normalized correctness failed")
    loss_pct = float(row.get("loss_pct", "nan"))
    if not math.isfinite(loss_pct) or loss_pct < 0 or loss_pct > threshold:
        raise ValueError(f"{directory}: loss exceeds {threshold}%")
    for field in ("wrong_magic", "wrong_path_id", "wrong_hop_count",
                  "duplicates", "out_of_order_packets", "missing_sequence_numbers",
                  "malformed_packets"):
        if int(row.get(field, -1)) != 0:
            raise ValueError(f"{directory}: {field} is non-zero")
    if int(row.get("frame_size", -1)) != frame_size:
        raise ValueError(f"{directory}: normalized frame size mismatch")
    return row


def verify_artifacts() -> dict[str, str]:
    missing = [str(path) for spec in VARIANTS.values()
               for path in [spec["runner"], *spec["artifacts"]]
               if not path.exists()]
    if missing:
        raise ValueError("missing prebuilt artifacts (installation/build not attempted): " +
                         ", ".join(missing))
    for submodule in (ROOT / "dpdk", ROOT / "tools/Pktgen/pktgen-dpdk"):
        completed = subprocess.run(
            ["git", "-C", str(submodule), "status", "--porcelain"],
            check=False, capture_output=True, text=True,
        )
        if completed.returncode or completed.stdout.strip():
            raise ValueError(f"submodule is not clean: {submodule}")
    return {
        str(path.relative_to(ROOT)): sha256(path)
        for spec in VARIANTS.values() for path in spec["artifacts"]
    }


def write_summary(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", choices=("combined-vs-kni",),
                        default="combined-vs-kni")
    parser.add_argument("--sizes", type=parse_sizes,
                        default=parse_sizes("64,128,256,512,1024,1518"))
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--duration", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--rate-pps", type=int, default=100)
    parser.add_argument("--loss-threshold-pct", type=float, default=0.01)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("the master runner requires root")
    if args.repetitions <= 0 or args.duration <= 0 or args.warmup < 0:
        parser.error("repetitions/duration must be positive and warmup non-negative")
    if args.rate_pps <= 0 or args.loss_threshold_pct < 0:
        parser.error("rate must be positive and loss threshold non-negative")
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    output = (args.output or ROOT / "bench/results" / timestamp).resolve()
    results_root = (ROOT / "bench/results").resolve()
    if results_root not in output.parents:
        parser.error(f"output must be below {results_root}")
    if output.exists() and any(output.iterdir()):
        parser.error(f"output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "raw"
    raw.mkdir()
    metadata = {
        "schema_version": 1, "benchmark": args.benchmark,
        "started_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "sizes": args.sizes, "repetitions": args.repetitions,
        "duration_seconds": args.duration, "warmup_seconds": args.warmup,
        "rate_pps": args.rate_pps, "loss_threshold_pct": args.loss_threshold_pct,
        "dut_cpu_set": "23-31", "generator_cpu_set": "16-22",
        "build_verification": "prebuilt release artifacts and clean submodules",
        "source_git_sha": git_output("rev-parse", "HEAD"),
        "source_git_status": git_output("status", "--short"),
        "capacity_claim": False,
        "status": "running",
    }
    (output / "metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    try:
        metadata["artifact_sha256"] = verify_artifacts()
        shutil.copy2(ROOT / "bench/config/amma.env", raw / "amma.env")
        preflight_dir = raw / "preflight"
        preflight_dir.mkdir()
        preflight = subprocess.run(
            [str(ROOT / "bench/common/preflight.sh"),
             str(preflight_dir / "metadata.json"),
             "--state-dir", str(preflight_dir / "state")],
            cwd=ROOT, check=False, capture_output=True, text=True,
        )
        (preflight_dir / "stdout.log").write_text(preflight.stdout, encoding="utf-8")
        (preflight_dir / "stderr.log").write_text(preflight.stderr, encoding="utf-8")
        if preflight.returncode:
            raise RuntimeError(f"preflight failed with exit {preflight.returncode}")

        rows: list[dict[str, str]] = []
        for repetition in range(1, args.repetitions + 1):
            for size in args.sizes:
                for variant, spec in VARIANTS.items():
                    directory = raw / "runs" / variant / f"frame-{size}" / f"run-{repetition:02d}"
                    directory.mkdir(parents=True)
                    command = [
                        str(spec["runner"]), "--output", str(directory),
                        "--duration", str(args.duration), "--frame-size", str(size),
                        "--rate-pps", str(args.rate_pps), "--count",
                        str(args.duration * args.rate_pps),
                    ]
                    if variant == "combined":
                        command.extend(["--warmup", str(args.warmup)])
                    completed = subprocess.run(
                        command, cwd=ROOT, check=False, capture_output=True, text=True,
                    )
                    (directory / "master.stdout.log").write_text(
                        completed.stdout, encoding="utf-8")
                    (directory / "master.stderr.log").write_text(
                        completed.stderr, encoding="utf-8")
                    if completed.returncode:
                        raise RuntimeError(
                            f"{variant} frame={size} repetition={repetition} "
                            f"failed with exit {completed.returncode}"
                        )
                    row = validate_child(
                        directory, spec, args.loss_threshold_pct, size,
                    )
                    row.update({
                        "master_variant": variant,
                        "master_repetition": str(repetition),
                        "result_directory": str(directory.relative_to(output)),
                    })
                    rows.append(row)
        write_summary(output / "summary.csv", rows)
        metadata["status"] = "complete"
        metadata["completed_points"] = len(rows)
        metadata["completed_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    except Exception as error:
        metadata["status"] = "failed"
        metadata["error"] = str(error)
        (output / "failure.json").write_text(
            json.dumps({"error": str(error)}, indent=2) + "\n", encoding="utf-8"
        )
        return_code = 1
    else:
        return_code = 0
    finally:
        (output / "metadata.json").write_text(
            json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        if "SUDO_UID" in os.environ:
            subprocess.run(["chown", "-R", f"{os.environ['SUDO_UID']}:" +
                            os.environ.get("SUDO_GID", os.environ["SUDO_UID"]),
                            str(output)], check=False)
    if return_code == 0:
        print(f"master benchmark PASS: {output}")
    else:
        print(f"master benchmark FAILED: {output}", file=sys.stderr)
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
