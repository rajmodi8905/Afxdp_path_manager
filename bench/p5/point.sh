#!/bin/bash
# ROOT STEP (P5 qualification): one audited point with the same environment
# bench/review/ndrpdr.py and bench/p5/sequencer.py give a point.
#
#   point.sh NAME VARIANT SIZE PPS DURATION [VAR=VALUE ...]
#
# Inputs come from `sequencer.py prepare-inputs` ($P5_INPUTS); output goes to
# $P5_OUT/qual/NAME. Extra VAR=VALUE pairs (BENCH_XDP_PASS=..., BENCH_CONCURRENT_*)
# are added to the point's environment. With an E4 TCP queue in place
# (coexist_net.sh setup --tcp-queue CPU) pass BENCH_CHANNEL_OVERRIDES=IFACE=2,
# or nic.sh prepare tries to cut the port to one channel, which the kernel
# refuses while the queue-1 n-tuple rule exists (the point then fails).
set -u
(($# >= 5)) || { echo "usage: $0 NAME VARIANT SIZE PPS DURATION [VAR=VALUE ...]" >&2; exit 64; }
[[ $EUID -eq 0 ]] || { echo "point.sh is a root step" >&2; exit 77; }
R=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
I=${P5_INPUTS:-$R/bench/results/p5-deployment/inputs}
O=${P5_OUT:-$R/bench/results/p5-deployment}/qual/$1
name=$1 variant=$2 size=$3 pps=$4 duration=$5; shift 5
extra=(BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU=31 BENCH_PAIRED_IRQ_CPU=23)
case $variant in
    combined_manager_*|zero_copy_ipc_*|e5_throughput_o2a) extra+=(BENCH_REQUIRE_ZERO_COPY_AUDIT=1) ;;
esac
for pair in "$@"; do
    [[ $pair =~ ^BENCH_[A-Z0-9_]+=.*$ ]] || { echo "extra settings must be BENCH_*=VALUE: $pair" >&2; exit 64; }
done
python3 -I - "$I" <<'EOF' || exit 1
import hashlib, json, pathlib, sys
inputs = pathlib.Path(sys.argv[1])
manifest = json.loads((inputs / "inputs-manifest.json").read_text())
for name, expected in manifest["sha256"].items():
    if hashlib.sha256((inputs / name).read_bytes()).hexdigest() != expected:
        sys.exit(f"frozen input changed: {name}")
EOF
exec flock -n "$R/bench/results/.paper-hardware.lock" \
  env BENCH_CAPACITY_MODE=1 BENCH_NATIVE_NFS=2 BENCH_ONVM_NFS=2 BENCH_IMPLEMENTATION_ROOT="$R" \
  BENCH_MANAGER_BINARY="$I/onvm_mgr_combined" BENCH_BPF_OBJECT="$I/af_xdp_kern.o" \
  BENCH_CAPACITY_GENERATOR="$I/bench_capacitygen" BENCH_CONFIG="$I/paired.env" "${extra[@]}" "$@" \
  python3 "$R/bench/paper/run_point.py" --variant "$variant" --frame-size "$size" --offered-pps "$pps" \
  --duration "$duration" --repetition 1 --load-label "qual-$name" --output "$O"
