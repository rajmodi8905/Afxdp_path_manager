#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Start the queue as a system unit: launch_review3_queue.sh WORK_DIR [STAGE...]
# UNIT names the unit. AFTER=<unit> makes it wait for an earlier queue to end.
# The stop step restores the host settings even when the unit is killed.
set -Eeuo pipefail
work=$(cd "${1:?work directory}" && pwd)
campaign="$work/harness/reproduce/campaign"
exec sudo systemd-run --unit="${UNIT:-xpm-r3-queue}" --slice=afxdpbench.slice --collect \
    -p KillMode=mixed -p TimeoutStopSec=180 -p "ExecStopPost=$campaign/restore_review3_host.sh" \
    -p "StandardOutput=append:$work/queue.log" -p "StandardError=append:$work/queue.log" \
    -E COMPACT_DEADLINE="$(<"$work/deadline")" -E WAIT_FOR_UNIT="${AFTER:-}" \
    -E EXPECTED_KERNEL="${EXPECTED_KERNEL:-6.8.0-149-generic}" \
    "$campaign/run_review3_queue.sh" run "$work" "${@:2}"
