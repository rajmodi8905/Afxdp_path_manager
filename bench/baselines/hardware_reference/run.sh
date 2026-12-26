#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -Eeuo pipefail
repo=$(cd "$(dirname "$0")/../../.." && pwd)
common="$repo/bench/common"
source "$common/lib.sh"
bench_load_config "$repo"
bench_require_root
[[ ${BENCH_POINT_MODE:-0} == 1 && ${BENCH_CAPACITY_MODE:-0} == 1 && $BENCH_QUEUE_COUNT == 1 ]]
output= duration= frame_size= rate_pps=
while (($#)); do
    case $1 in
        --output) output=$2; shift 2;;
        --duration) duration=$2; shift 2;;
        --frame-size) frame_size=$2; shift 2;;
        --rate-pps) rate_pps=$2; shift 2;;
        --count) shift 2;;
        *) exit 64;;
    esac
done
[[ $duration =~ ^[0-9]+$ && $frame_size =~ ^[0-9]+$ && $rate_pps =~ ^[0-9]+$ ]]
variant=${BENCH_PAPER_VARIANT:?}
state="$output/raw/state"
bench_validate_state_dir "$state"
mkdir -p "$state"
pid=
control_fifo=
cleanup() {
    local rc=$?
    trap - EXIT INT TERM
    set +e
    if [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null; then
        kill -INT "$pid"
        for _ in {1..50}; do kill -0 "$pid" 2>/dev/null || break; sleep .1; done
        if kill -0 "$pid" 2>/dev/null; then kill -TERM "$pid"; rc=1; fi
        for _ in {1..30}; do kill -0 "$pid" 2>/dev/null || break; sleep .1; done
        if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid"; rc=1; fi
        wait "$pid"
    fi
    if [[ -f $state/napi.tsv ]]; then
        while IFS=$'\t' read -r path value; do printf '%s\n' "$value" >"$path" || rc=1; done <"$state/napi.tsv"
    fi
    if [[ -n $control_fifo ]]; then rm -f -- "$control_fifo"; fi
    "$common/cleanup.sh" "$state" || rc=1
    if [[ -f $state/napi.tsv ]]; then
        while IFS=$'\t' read -r path value; do
            [[ $(cat "$path") == "$value" ]] || rc=1
        done <"$state/napi.tsv"
    fi
    exit "$rc"
}
for component in xdp nic cpu hugepages; do "$common/$component.sh" snapshot "$state"; done
trap cleanup EXIT INT TERM
for component in cpu hugepages nic; do "$common/$component.sh" prepare "$state"; done
prefix="bench_hwref_${BASHPID}"
case "$variant" in
    testpmd_io)
        binary=${BENCH_TESTPMD_BINARY:?}
        cmd=("$binary" -l 24,25 -n 4 -w "$DUT_DPDK_PCI" -w "$DUT_AF_XDP_PCI" --master-lcore 24 --socket-mem=0,0,0,1024 --file-prefix "$prefix" --huge-dir "$state/hugetlbfs" -- --port-topology=paired --forward-mode=io --rxq=1 --txq=1 --nb-cores=1 --total-num-mbufs=32768 --auto-start --stats-period=2)
        ;;
    testpmd_macswap)
        binary=${BENCH_TESTPMD_BINARY:?}
        cmd=("$binary" -l 24,25 -n 4 -w "$DUT_DPDK_PCI" --master-lcore 24 --socket-mem=0,0,0,1024 --file-prefix "$prefix" --huge-dir "$state/hugetlbfs" -- --port-topology=loop --forward-mode=macswap --rxq=1 --txq=1 --nb-cores=1 --total-num-mbufs=32768 --auto-start --stats-period=2)
        ;;
    xdpsock_l2fwd)
        "$common/xdp.sh" mark-owned "$state" "$DUT_AF_XDP"
        binary=${BENCH_XDPSOCK_BINARY:?}
        cmd=(taskset -c 25 "$binary" --interface="$DUT_AF_XDP" --l2fwd --zero-copy --queue=0 --interval=1)
        ;;
    modern_afxdp_io|modern_afxdp_macswap|modern_afxdp_loop)
        forward_mode=macswap
        [[ $variant == modern_afxdp_io ]] && forward_mode=io
        # Without busy polling the PMD waits up to 1 s in poll() on a port with
        # no traffic. The loop variant has one port, which returns its frames.
        modern_ports=("$DUT_DPDK" "$DUT_AF_XDP")
        port_options=(--port-topology=paired)
        if [[ $variant == modern_afxdp_loop ]]; then
            modern_ports=("$DUT_AF_XDP")
            port_options=(--port-topology=loop)
        fi
        binary=${BENCH_MODERN_TESTPMD_BINARY:?}
        # 0 disables preferred busy polling in the PMD (interrupt-driven NAPI).
        busy_budget=${BENCH_MODERN_BUSY_BUDGET:-32}
        [[ $busy_budget =~ ^[0-9]+$ ]] || exit 64
        export LIBXDP_OBJECT_PATH=${LIBXDP_OBJECT_PATH:-/usr/local/lib/bpf}
        vdevs=()
        for iface in "${modern_ports[@]}"; do
            vdevs+=(--vdev "net_af_xdp$((${#vdevs[@]} / 2)),iface=$iface,start_queue=0,queue_count=1,shared_umem=1,busy_budget=$busy_budget")
            "$common/xdp.sh" mark-owned "$state" "$iface"
            ((busy_budget > 0)) || continue
            for parameter in napi_defer_hard_irqs gro_flush_timeout; do
                path="/sys/class/net/$iface/$parameter"
                value=$(cat "$path")
                printf '%s\t%s\n' "$path" "$value" >>"$state/napi.tsv"
                if [[ $parameter == napi_defer_hard_irqs ]]; then printf '2\n' >"$path"; else printf '200000\n' >"$path"; fi
            done
        done
        cmd=("$binary" -l 24,25 -n 4 --no-pci --main-lcore 24 --socket-mem=0,0,0,1024 --file-prefix "$prefix" --huge-dir "$state/hugetlbfs" "${vdevs[@]}" -- "${port_options[@]}" --forward-mode="$forward_mode" --rxq=1 --txq=1 --nb-cores=1 --total-num-mbufs=32768 --auto-start --stats-period=2)
        ;;
    *) exit 64;;
esac
if [[ $variant != xdpsock_l2fwd ]]; then
    # The application exits through its own quit command, avoiding the
    # asynchronous SIGINT shutdown race in testpmd.
    control_fifo="$output/raw/reference-control.fifo"
    mkfifo -m 0600 "$control_fifo"
    exec 8<>"$control_fifo"
    cmd+=(--interactive)
fi
printf '%q ' "${cmd[@]}" >"$output/raw/reference-command.txt"
printf '\n' >>"$output/raw/reference-command.txt"
BENCHMARK=hardware-reference VARIANT="$variant" BENCH_DURATION_SECONDS="$duration" python3 "$common/metadata.py" --output "$output/metadata.json" --benchmark hardware-reference --variant "$variant" --frame-size "$frame_size" --run 1
python3 - "$output/metadata.json" "${cmd[@]}" <<'PYMETA'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]); data = json.loads(p.read_text()); data["reference_command"] = sys.argv[2:]
p.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
PYMETA
"$common/counters.sh" --output "$output/raw/nic-before.json" --interfaces "$DUT_DPDK" "$DUT_AF_XDP" "$GEN_DPDK" "$GEN_AF_XDP"
if [[ $variant == modern_afxdp_* ]]; then
    LD_PRELOAD="${BENCH_XDP_SOCKET_AUDIT_LIB:?}${LD_PRELOAD:+:$LD_PRELOAD}" stdbuf -oL -eL "${cmd[@]}" <&8 >"$output/raw/app.log" 2>&1 &
elif [[ $variant == xdpsock_l2fwd ]]; then
    stdbuf -oL -eL "${cmd[@]}" >"$output/raw/app.log" 2>&1 &
else
    stdbuf -oL -eL "${cmd[@]}" <&8 >"$output/raw/app.log" 2>&1 &
fi
pid=$!
bench_register_pid "$state" "$pid" hardware-reference
ready=0
for _ in {1..120}; do
    kill -0 "$pid" 2>/dev/null || { cat "$output/raw/app.log" >&2; exit 1; }
    if [[ $variant == xdpsock_l2fwd ]]; then
        if grep -q 'rxdrop\|l2fwd\|Rx packets' "$output/raw/app.log" && ip -details link show dev "$DUT_AF_XDP" | grep -Eq 'prog/xdp|xdp id|xdpdrv'; then ready=1; break; fi
    elif grep -qiE '(io|macswap) packet forwarding - ports=' "$output/raw/app.log"; then
        ready=1; break
    fi
    sleep .25
done
((ready == 1)) || { echo 'Reference readiness timeout'; cat "$output/raw/app.log" >&2; exit 1; }
case "$variant" in
    xdpsock_l2fwd)
        ss -a -f xdp -m -e >"$output/raw/xdp-sockets.txt"
        python3 "$repo/bench/baselines/hardware_reference/audit.py" xdpsock "$output/raw/xdp-sockets.txt" "$DUT_AF_XDP" >"$output/raw/reference-socket-audit.json"
        ;;
    modern_afxdp_*)
        ss -a -f xdp -m -e >"$output/raw/xdp-sockets.txt" 2>&1 || true
        python3 "$repo/bench/baselines/hardware_reference/audit.py" modern "$output/raw/app.log" "${modern_ports[@]}" >"$output/raw/reference-socket-audit.json"
        ;;
esac
bench_measure_paper_point --stop-pid "$pid"
