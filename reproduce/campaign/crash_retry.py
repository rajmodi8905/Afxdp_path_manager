# SPDX-License-Identifier: BSD-3-Clause
"""Repeat a trial in which the OpenNetVM manager crashed inside its receive loop.

The AF_XDP driver of DPDK 20.05 returns -1 from its receive burst when the
packet pool is empty. The burst count is unsigned, so OpenNetVM processes 65535
packets and dereferences an invalid pointer. This affects the adapters and the
OpenNetVM baseline, not XPM. The crash says nothing about the offered rate, so
the trial is repeated like one with a rejected shutdown, and it is recorded.
"""
import json
import re
import subprocess

import ndrpdr as ndr

ATTEMPTS = 4


def crashed(base, state, started):
    """Return evidence only for a manager exit that the kernel log confirms."""
    current = state.get('current') or {}
    if not current.get('directory'):
        return None
    failed = base / current['directory']
    log, pid_file = failed.with_suffix('.log'), failed / 'raw/manager.pid'
    affinity, cleaned = failed / 'raw/paper-thread-affinity.json', failed / 'raw/runtime-cleanup.json'
    if not all(path.is_file() for path in (log, pid_file, affinity, cleaned)):
        return None
    manager = int(pid_file.read_text())
    if f'DUT PID {manager} exited during measurement' not in log.read_text(errors='replace'):
        return None
    threads = {thread['tid'] for thread in json.loads(affinity.read_text())['dut']
               if thread['pid'] == manager}
    kernel = subprocess.run(['journalctl', '-k', '--no-pager', '-o', 'short-iso', '--since', started],
                            capture_output=True, text=True, check=True).stdout
    faults = [line for line in kernel.splitlines() if ' in onvm_mgr[' in line
              and (match := re.search(r'\[(\d+)\]: segfault', line)) and int(match[1]) in threads]
    if len(faults) != 1:
        return None
    cleanup = json.loads(cleaned.read_text())
    if any(entry['status'] not in ('removed', 'absent') for entry in cleanup):
        raise RuntimeError('Host cleanup after the manager crash needs attention')
    evidence = failed / 'manager-crash.json'
    ndr.save(evidence, {'reason': 'OpenNetVM manager crashed during the trial', 'kernel_record': faults[0],
                        'manager_pid': manager, 'trial': current, 'attempt_log_sha256': ndr.digest(log)})
    return evidence


def record(base, state, evidence):
    relative = state['current']['directory']
    state['points'].append({'identity': ['crashed-attempt', relative], 'relative': relative,
                            'classification': 'runtime_failure', 'returncode': 1, 'evidence_file': evidence.name,
                            'evidence_sha256': ndr.digest(evidence)})
    state['current'] = None
    ndr.save(base / 'campaign-status.json', state)


def repeat_after_crash(campaign, measure):
    for attempt in range(ATTEMPTS):
        started = subprocess.check_output(['date', '+%Y-%m-%d %H:%M:%S'], text=True).strip()
        try:
            return measure()
        except RuntimeError:
            evidence = crashed(campaign.base, campaign.state, started)
            if evidence is None:
                raise
            record(campaign.base, campaign.state, evidence)
            print(ndr.now(), 'CRASH of the OpenNetVM manager; trial repeated', flush=True)
    raise RuntimeError(f'The OpenNetVM manager crashed in {ATTEMPTS} attempts at one trial')
