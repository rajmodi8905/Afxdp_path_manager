#!/bin/bash
# Runs as root under systemd (unit xpm-fix-seq). One hardware step at a time;
# a failed step is logged and the sequence moves on. Every runner takes the
# shared hardware lock itself, so nothing else can drive the NICs meanwhile.
# Order is by priority for the paper, so whatever runs out of root time last
# matters least.
set -u
R=/home/raj.modi/xpm-next/release-fixes
I=/home/raj.modi/xpm-next/fix-inputs
OUT=$R/bench/results
LOG=/home/raj.modi/xpm-next/fix-campaign
export XPM_HARNESS=$R XPM_ADAPTER_HARNESS=$R XPM_ADAPTER_INPUTS=$I
export XPM_RESULTS=/home/raj.modi/Afxdp_path_manager/bench/results
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG"

stamp() { date -u +%Y%m%dT%H%M%SZ; }
step() {
    local name=$1; shift
    printf '%s\tSTART\t%s\t%s\n' "$(date -u +%FT%TZ)" "$name" "$*" >> "$LOG/sequence.tsv"
    "$@" >> "$LOG/$name.log" 2>&1
    local rc=$?
    printf '%s\tEND\t%s\trc=%s\n' "$(date -u +%FT%TZ)" "$name" "$rc" >> "$LOG/sequence.tsv"
    chown -R raj.modi:raj.modi "$LOG"
    return 0
}

# 1. Sanity of the revised build: NEXT chain delivery and old-vs-new regression (~35 min).
step fix-checks python3 -B "$R/reproduce/campaign/run_fix_checks.py" --output "$OUT/fix-checks-$(stamp)" \
    --old-harness /home/raj.modi/xpm-next/xpm-next-run
# 2. Independent E2 sessions (each re-qualifies, re-surveys and re-confirms every
#    system in its own randomized order, ~4 h each), separated by other work.
step e2-s1 python3 -B "$R/reproduce/campaign/run_e2.py" --output "$OUT/fix-e2-s1-$(stamp)" --session 1
# 3. Hardware ceilings on the same host, one receive queue each: XDP_TX bounce in the
#    kernel (no AF_XDP) and DPDK l2fwd on the bifurcated mlx5 driver (~1.7 h).
step ceilings python3 -B "$R/bench/review/ndrpdr.py" --harness-root "$R" --implementation-root "$R" \
    --output "$OUT/fix-ceilings-$(stamp)" --variants xdp_tx dpdk_l2fwd --sizes 64 1024 --xdp-tx-queues 1
step e2-s2 python3 -B "$R/reproduce/campaign/run_e2.py" --output "$OUT/fix-e2-s2-$(stamp)" --session 2
# 4. Fixed-rate replay of the archived operating points, both systems (~1 h).
step replay python3 -B "$R/reproduce/campaign/run_redirect_replay.py" --output "$OUT/fix-replay-$(stamp)"
step e2-s3 python3 -B "$R/reproduce/campaign/run_e2.py" --output "$OUT/fix-e2-s3-$(stamp)" --session 3
# 5. Fail-stop recovery with the 1 ms library polling (~1 h).
step c1 env XPM_CAMPAIGN="$OUT/fix-campaign" python3 -B "$R/reproduce/campaign/run_c1.py" \
    --output "$OUT/fix-campaign/c1-$(stamp)"
printf '%s\tDONE\n' "$(date -u +%FT%TZ)" >> "$LOG/sequence.tsv"
chown -R raj.modi:raj.modi "$LOG"
