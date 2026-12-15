#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_require_root

output=
while (($#)); do
    case $1 in
        --output) output=${2:?missing output}; shift 2 ;;
        -h|--help)
            echo "usage: $0 [--output DIR]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

output=${output:-"$repo_dir/bench/results/stage13-kni-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
build_root="$repo_dir/bench/.build/kni_bridge"
manifest="$build_root/build-manifest.json"
module="$build_root/source/kernel/linux/kni/rte_kni.ko"
app="$script_dir/kni_compat/build/kni_smoke"
patch_file="$script_dir/kni_compat/linux-5.9-6.8.patch"
interface=amma_kni0
trigger_file="$state_dir/trigger"
stop_file="$state_dir/stop"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw"

for artifact in "$manifest" "$module" "$app" "$patch_file"; do
    [[ -r $artifact ]] || {
        echo "missing KNI artifact: $artifact; run setup.sh as repository user" >&2
        exit 66
    }
done
[[ -x $app ]] || { echo "KNI smoke app is not executable" >&2; exit 66; }
[[ ! -d /sys/module/rte_kni ]] || {
    echo "refusing pre-existing rte_kni module" >&2
    exit 1
}
[[ ! -e /sys/class/net/$interface ]] || {
    echo "refusing pre-existing $interface netdev" >&2
    exit 1
}

app_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    touch "$stop_file"
    if [[ -n ${app_pid:-} ]] && kill -0 "$app_pid" 2>/dev/null; then
        for _ in {1..50}; do
            kill -0 "$app_pid" 2>/dev/null || break
            sleep 0.1
        done
    fi
    "$common_dir/cleanup.sh" "$state_dir" || status=1
    if [[ -n ${app_pid:-} ]]; then
        wait "$app_pid" 2>/dev/null || true
    fi
    "$script_dir/cleanup.sh" "$state_dir" || status=1
    if [[ -n ${SUDO_UID:-} ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$output" 2>/dev/null
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM

cp "$manifest" "$output/raw/build-manifest.json"
ip route show default >"$output/raw/default-route-before.txt"
insmod "$module" carrier=on
touch "$state_dir/rte_kni.owned"
[[ -c /dev/kni ]] || { echo "/dev/kni was not created" >&2; exit 1; }

file_prefix="stage13_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
stdbuf -oL -eL "$app" -l 23 -n 1 --no-pci --no-huge --no-shconf \
    --no-telemetry --iova-mode=va --file-prefix="$file_prefix" -- \
    --trigger-file "$trigger_file" --stop-file "$stop_file" \
    >"$output/raw/app.log" 2>&1 &
app_pid=$!
bench_register_pid "$state_dir" "$app_pid" stage13-kni-smoke

ready=0
for _ in {1..200}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/app.log" >&2
        echo "KNI smoke app exited before readiness" >&2
        exit 1
    fi
    if grep -Fq '"kni_ready":true' "$output/raw/app.log" &&
       [[ -e /sys/class/net/$interface ]]; then
        ready=1
        break
    fi
    sleep 0.1
done
(( ready == 1 )) || { echo "KNI readiness timeout" >&2; exit 1; }

ip link set dev "$interface" up
ip -j -s -d link show dev "$interface" >"$output/raw/interface.json"

capture_counters() {
    local destination=$1 base="/sys/class/net/$interface/statistics"
    local rx_packets rx_bytes rx_dropped
    rx_packets=$(<"$base/rx_packets")
    rx_bytes=$(<"$base/rx_bytes")
    rx_dropped=$(<"$base/rx_dropped")
    printf '{"rx_packets":%s,"rx_bytes":%s,"rx_dropped":%s}\n' \
        "$rx_packets" "$rx_bytes" "$rx_dropped" >"$destination"
}
capture_counters "$output/raw/counter-before.json"
before=$(<"/sys/class/net/$interface/statistics/rx_packets")
touch "$trigger_file"

observed=0
for _ in {1..100}; do
    after=$(<"/sys/class/net/$interface/statistics/rx_packets")
    if (( after > before )); then
        observed=1
        break
    fi
    sleep 0.05
done
(( observed == 1 )) || {
    cat "$output/raw/app.log" >&2
    echo "kernel KNI RX counter did not advance" >&2
    exit 1
}
capture_counters "$output/raw/counter-after.json"
printf '{"name":"rte_kni","loaded":true,"refcount":%s}\n' \
    "$(awk '$1=="rte_kni"{print $3}' /proc/modules)" \
    >"$output/raw/module-state.json"
ip route show default >"$output/raw/default-route-after.txt"

python3 "$script_dir/audit.py" \
    --manifest "$output/raw/build-manifest.json" \
    --app-log "$output/raw/app.log" \
    --counter-before "$output/raw/counter-before.json" \
    --counter-after "$output/raw/counter-after.json" \
    --interface "$output/raw/interface.json" \
    --module-state "$output/raw/module-state.json" \
    --route-before "$output/raw/default-route-before.txt" \
    --route-after "$output/raw/default-route-after.txt" \
    --patch "$patch_file" --output "$output/kni-summary.json"

echo "Stage 13 KNI compatibility PASS: $output"
