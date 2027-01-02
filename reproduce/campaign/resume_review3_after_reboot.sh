#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Continue the review-3 queue after the host rebooted:
#   resume_review3_after_reboot.sh WORK_DIR STAGE...
# Run as the normal user from an updated, clean WORK_DIR/harness. It reports the
# state the reboot left, sets aside unfinished same-program folders, which cannot
# resume, and starts the named stages in one unit. Adapter sessions resume.
set -Eeuo pipefail
work=$(cd "${1:?work directory}" && pwd)
(($# > 1)) || { echo 'Name the stages to run'; exit 2; }
harness="$work/harness"
if pgrep -x 'onvm_mgr|onvm_mgr_combin|bench_capacityg|testpmd|dpdk-testpmd|xdpsock|l2fwd' >/dev/null ||
    systemctl list-units --no-legend 'xpm-*' | grep -q running; then
    echo 'A benchmark is still running'; exit 1
fi
[[ -z $(git -C "$harness" status --porcelain --untracked-files=no) ]] || { echo 'The harness clone is not clean'; exit 1; }
echo "Booted: $(who -b | awk '{print $3, $4}'); kernel $(uname -r); boost $(cat /sys/devices/system/cpu/cpufreq/boost)"
echo "Last start time for a trial: $(date -d "@$(<"$work/deadline")")"
stamp=$(date +%Y%m%dT%H%M)
for stage in "${@:2}"; do
    folder="$harness/bench/results/review3/$stage"
    if [[ $stage == same-program-* && -d $folder ]]; then
        sudo mv "$folder" "$folder.stopped-$stamp"
        echo "Set aside $folder.stopped-$stamp"
    fi
done
exec "$harness/reproduce/campaign/launch_review3_queue.sh" "$@"
