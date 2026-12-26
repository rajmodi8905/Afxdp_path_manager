#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Start the queue as a system unit: launch_review3_queue.sh WORK_DIR [STAGE...]
# The stop step restores the two host settings the queue changes, also when the
# unit is killed.
set -Eeuo pipefail
work=$(cd "${1:?work directory}" && pwd)
restore='echo auto >/sys/bus/usb/devices/usb3/power/control; for n in enp129s0f0np0 enp129s0f1np1; do ethtool --show-priv-flags $n | grep -Eq "^xdp_tx_mpwqe *: on" || ethtool --set-priv-flags $n xdp_tx_mpwqe on; done'
exec sudo systemd-run --unit=xpm-r3-queue --slice=afxdpbench.slice --collect \
    -p KillMode=mixed -p TimeoutStopSec=180 -p "ExecStopPost=/bin/bash -c '${restore//\$/\$\$}'" \
    -p "StandardOutput=append:$work/queue.log" -p "StandardError=append:$work/queue.log" \
    -E COMPACT_DEADLINE="$(<"$work/deadline")" \
    "$work/harness/reproduce/campaign/run_review3_queue.sh" run "$work" "${@:2}"
