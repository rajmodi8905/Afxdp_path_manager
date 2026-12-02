#!/bin/bash
# Run one zc_dp experiment with kernel pktgen traffic. Needs root and idle paper NICs.
# usage: sudo ./run_dp.sh <tag> <mode> <secs> <traffic_secs> <pps_per_port|0=max> <count_per_port|0>
#                         [drop_ppm=0] [kill_at=0] [capture=0] [ports=both|0|1]
# env: ZC_FIRST=0|1 (socket order)
set -uo pipefail
tag=$1 mode=$2 secs=$3 tsecs=$4 pps=$5 count=$6 drop=${7:-0} kill_at=${8:-0} capture=${9:-0} ports=${10:-both}
DUT=(enp129s0f0np0 enp129s0f1np1) GEN=(enp193s0f0np0 enp193s0f1np1) IP=(198.18.0.1 198.18.1.1)
THREADS=(16 18)
cd "$(dirname "$0")"
out=results/$tag
rm -rf "$out"; mkdir -p "$out"
log() { echo "[run_dp] $*" | tee -a "$out/run.log"; }

for i in 0 1; do
    if ip -d link show "${DUT[$i]}" | grep -q 'prog/xdp'; then log "XDP already attached on ${DUT[$i]}; refusing"; exit 1; fi
done
if pgrep -x zc_dp >/dev/null || pgrep -x onvm_mgr >/dev/null; then log "another datapath is running; refusing"; exit 1; fi
ch=()
for i in 0 1; do ch[$i]=$(ethtool -l "${DUT[$i]}" | awk '/Current hardware/{c=1} c && /Combined:/{print $2; exit}'); done
pg_loaded=0
cleanup() {
    [[ -w /proc/net/pktgen/pgctrl ]] && echo stop > /proc/net/pktgen/pgctrl 2>/dev/null
    for t in "${THREADS[@]}"; do [[ -w /proc/net/pktgen/kpktgend_$t ]] && echo rem_device_all > /proc/net/pktgen/kpktgend_$t; done
    [[ $pg_loaded -eq 1 ]] && modprobe -r pktgen 2>/dev/null
    pkill -x tcpdump 2>/dev/null
    pkill -9 -x zc_dp 2>/dev/null; pkill -9 -x zc_nf 2>/dev/null
    for i in 0 1; do
        ip link set dev "${DUT[$i]}" xdpdrv off 2>/dev/null; ip link set dev "${DUT[$i]}" xdpgeneric off 2>/dev/null
        ethtool -L "${DUT[$i]}" combined "${ch[$i]}" 2>/dev/null
    done
    rm -f /dev/hugepages/zcproofmap_* 2>/dev/null
    [[ -n ${SUDO_USER:-} ]] && chown -R "$SUDO_USER" "$out" 2>/dev/null
    log "cleanup done: channels restored to ${ch[0]}/${ch[1]}, XDP: $(ip -d link show ${DUT[0]} | grep -c prog/xdp)/$(ip -d link show ${DUT[1]} | grep -c prog/xdp)"
}
trap cleanup EXIT
for i in 0 1; do ethtool -L "${DUT[$i]}" combined 1 || exit 1; done
sleep 2
stat() { cat "/sys/class/net/$1/statistics/$2"; }
for i in 0 1; do ethtool -S "${DUT[$i]}" > "$out/dut$i-ethtool-before"; ethtool -S "${GEN[$i]}" > "$out/gen$i-ethtool-before"; done
declare -A b
for i in 0 1; do b[g$i]=$(stat "${GEN[$i]}" rx_packets); b[d$i]=$(stat "${DUT[$i]}" rx_packets); done

env ${ZC_DIRTY_RINGS:+ZC_DIRTY_RINGS=1} ${ZC_NF_WORK:+ZC_NF_WORK=$ZC_NF_WORK} ${ZC_KILL_EVERY:+ZC_KILL_EVERY=$ZC_KILL_EVERY} ${ZC_KILL_CACHE_RESET:+ZC_KILL_CACHE_RESET=1} ${ZC_KILL_RING_REPAIR:+ZC_KILL_RING_REPAIR=1} ${ZC_STALL_MS:+ZC_STALL_MS=$ZC_STALL_MS} ${ZC_FQ_CAP:+ZC_FQ_CAP=$ZC_FQ_CAP} ${ZC_RX_RING:+ZC_RX_RING=$ZC_RX_RING} ZC_NF=$PWD/build/zc_nf/zc_nf ZC_IP0=${IP[0]} ZC_IP1=${IP[1]} ZC_FIRST=${ZC_FIRST:-0} \
    ./build/zc_dp/zc_dp -l 24,25,26 --file-prefix=zcproof --socket-mem=0,0,0,700 --no-pci --log-level=4 ${ZC_EAL_EXTRA:-} \
    -- "$mode" "$secs" "$drop" "$kill_at" > "$out/zc_dp.log" 2>&1 &
dp=$!
for _ in $(seq 60); do grep -q READY "$out/zc_dp.log" && break; kill -0 $dp 2>/dev/null || break; sleep 0.5; done
if ! grep -q READY "$out/zc_dp.log"; then log "zc_dp did not become ready"; cat "$out/zc_dp.log"; exit 1; fi
log "zc_dp ready; mode=$mode first=${ZC_FIRST:-0} traffic ${tsecs}s pps=$pps count=$count drop=$drop kill_at=$kill_at"

if [[ $capture -eq 1 ]]; then
    for i in 0 1; do timeout $((tsecs + 5)) tcpdump -i "${GEN[$i]}" -Q in -nn -c 20000 -s 128 -w "$out/gen$i.pcap" udp 2>/dev/null & done
    sleep 1
fi
if [[ ! -d /proc/net/pktgen ]]; then modprobe pktgen && pg_loaded=1; fi
sel=(0 1); [[ $ports == 0 ]] && sel=(0); [[ $ports == 1 ]] && sel=(1)
for i in "${sel[@]}"; do
    t=${THREADS[$i]} dev="${GEN[$i]}@${THREADS[$i]}"
    echo rem_device_all > /proc/net/pktgen/kpktgend_$t
    echo "add_device $dev" > /proc/net/pktgen/kpktgend_$t
    f=/proc/net/pktgen/$dev
    for c in "count $count" "clone_skb 0" "pkt_size 60" "delay 0" "flag NO_TIMESTAMP" "queue_map_min 0" "queue_map_max 0" \
             "dst_mac $(cat /sys/class/net/${DUT[$i]}/address)" "dst_min ${IP[$i]}" "dst_max ${IP[$i]}" \
             "udp_src_min 9" "udp_src_max 9" "udp_dst_min 9" "udp_dst_max 9"; do echo "$c" > $f; done
    if [[ $pps -gt 0 ]]; then echo "ratep $pps" > $f; echo "burst 1" > $f; else echo "burst 32" > $f; fi
done
echo start > /proc/net/pktgen/pgctrl &
pg=$!
if [[ $count -gt 0 ]]; then
    timeout $((tsecs + 30)) bash -c "while kill -0 $pg 2>/dev/null; do sleep 0.2; done"
else
    sleep "$tsecs"
fi
echo stop > /proc/net/pktgen/pgctrl 2>/dev/null; wait $pg 2>/dev/null
for i in "${sel[@]}"; do
    sent[$i]=$(awk '/pkts-sofar/{print $2}' /proc/net/pktgen/${GEN[$i]}@${THREADS[$i]})
    grep -A2 "^Result" /proc/net/pktgen/${GEN[$i]}@${THREADS[$i]} | tr '\n' ' ' | sed "s/^/gen$i pktgen: /" | tee -a "$out/run.log"; echo
done
log "pktgen stopped; waiting for zc_dp to quiesce and exit"
wait $dp; rc=$?
sleep 1
for i in 0 1; do ethtool -S "${DUT[$i]}" > "$out/dut$i-ethtool-after"; ethtool -S "${GEN[$i]}" > "$out/gen$i-ethtool-after"; done
for i in 0 1; do
    log "gen$i: sent ${sent[$i]:-0}, received back $(( $(stat ${GEN[$i]} rx_packets) - ${b[g$i]} )) | dut$i kernel rx_packets delta $(( $(stat ${DUT[$i]} rx_packets) - ${b[d$i]} ))"
done
for i in 0 1; do
    paste <(grep -E "rx_xsk_|tx_xsk_xmit|rx_out_of_buffer|rx_discards| rx_packets_phy| tx_packets_phy" "$out/dut$i-ethtool-before") \
          <(grep -E "rx_xsk_|tx_xsk_xmit|rx_out_of_buffer|rx_discards| rx_packets_phy| tx_packets_phy" "$out/dut$i-ethtool-after") |
        awk -v p=$i '{d=$4-$2; if (d) printf "dut%d %s +%d\n", p, $1, d}' | tee -a "$out/run.log"
done
for i in 0 1; do
    paste <(grep -E " rx_packets_phy| tx_packets_phy| rx_out_of_buffer| rx_discards_phy" "$out/gen$i-ethtool-before") \
          <(grep -E " rx_packets_phy| tx_packets_phy| rx_out_of_buffer| rx_discards_phy" "$out/gen$i-ethtool-after") |
        awk -v p=$i '{d=$4-$2; printf "gen%d %s +%d\n", p, $1, d}' | tee -a "$out/run.log"
done
if [[ $capture -eq 1 ]]; then sleep 2; for i in 0 1; do [[ -s $out/gen$i.pcap ]] && python3 -I check_pcap.py "$out/gen$i.pcap" "$i" "$mode" | tee -a "$out/run.log"; done; fi
grep -E "^  (ok|FAIL)|RESULT|NF KILLED|NF restarted|reclaim|leftovers|DPDK-owned|killed|discarded|mempool ops|ring repair|fault injection|capped|xdp_statistics" "$out/zc_dp.log" | tee -a "$out/run.log"
log "zc_dp exit code $rc"
exit $rc
