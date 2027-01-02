#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Continue an unattended session: chain_new_experiments.sh WORK_DIR BRANCH REPOSITORY_USER
# Run as root in a transient unit. It waits for WAIT_FOR_UNIT, clones BRANCH and builds as
# the repository user, runs every short qualification, and then runs the stages that passed.
# STAGES limits it to the named stages, and SKIP_BUILD=1 uses the binaries that are there.
# A stage that DONE_IN, the status.tsv of an earlier unit, lists as complete is skipped.
# WORK_DIR needs deadline and standalone.env, as for launch_review3_queue.sh.
set -Eeuo pipefail
export LC_ALL=C TZ=Asia/Kolkata
work=$(cd "${1:?work directory}" && pwd)
branch=${2:?branch}
user=${3:?repository user}
: "${EXPECTED_KERNEL:?}"
status="$work/chain.tsv"
note() { printf '%s\t%s\n' "$(date -Is)" "$*" >>"$status"; }
trap 'note "chain exit=$?"' EXIT
as_user() { runuser -u "$user" -- env HOME="$(getent passwd "$user" | cut -d: -f6)" "$@"; }
# Wait on the housekeeping CPU, so that the check cannot disturb a running measurement.
cpus=$(taskset -pc $$ | sed 's/.*: //')
taskset -pc 0 $$ >/dev/null
note "waiting for ${WAIT_FOR_UNIT:-nothing}"
until [[ $(systemctl is-active "${WAIT_FOR_UNIT:-none}") =~ ^(inactive|failed|unknown)$ ]]; do sleep 60; done
sleep 30
taskset -pc "$cpus" $$ >/dev/null
COMPACT_DEADLINE=$(<"$work/deadline")
export COMPACT_DEADLINE EXPECTED_KERNEL
unset WAIT_FOR_UNIT
if [[ ! -d $work/harness ]]; then
    as_user git clone -q --branch "$branch" https://github.com/rajmodi8905/Afxdp_path_manager.git "$work/harness"
fi
note "harness $(as_user git -C "$work/harness" rev-parse HEAD)"
queue="$work/harness/reproduce/campaign/run_review3_queue.sh"
if [[ -n ${SKIP_BUILD:-} ]]; then
    note 'build skipped'
elif as_user bash "$work/harness/reproduce/campaign/prepare_new_experiments.sh" "$work" >"$work/prepare.log" 2>&1; then
    note 'build complete'
else
    note 'build incomplete, see prepare.log'
fi
# The empty hub usb3 can take a generator CPU while it retries runtime suspend.
printf 'on\n' >/sys/bus/usb/devices/usb3/power/control
read -ra stages <<<"${STAGES:-copy-states program-cost nf-cost scan-depth real-chain-router adapter-crash real-chain-aes}"
if [[ -f ${DONE_IN:-} ]]; then
    left=()
    for stage in "${stages[@]}"; do
        awk -F'\t' -v s="$stage" '$2 == "run" && $3 == s && $4 == "complete" {found = 1} END {exit !found}' "$DONE_IN" || left+=("$stage")
    done
    note "left to run: ${left[*]:-none}"
    ((${#left[@]})) || exit 0
    stages=("${left[@]}")
fi
bash "$queue" qualify "$work" "${stages[@]/#/qualify-}" || note 'the qualification stopped early'
passed=()
for stage in "${stages[@]}"; do
    if awk -F'\t' -v s="qualify-$stage" '$2 == "qualify" && $3 == s {last = $4} END {exit last != "complete"}' "$work/status.tsv"; then
        passed+=("$stage")
    fi
done
note "qualified: ${passed[*]:-none}"
if ((${#passed[@]})); then bash "$queue" run "$work" "${passed[@]}"; fi
