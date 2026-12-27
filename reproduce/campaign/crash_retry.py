# SPDX-License-Identifier: BSD-3-Clause
"""Repeat a trial that ended for a reason unrelated to its offered rate.

Manager crash: the AF_XDP driver of DPDK 20.05 returns -1 from its receive burst when the
packet pool is empty. The burst count is unsigned, so OpenNetVM processes 65535
packets and dereferences an invalid pointer. This affects the adapters and the
OpenNetVM baseline, not XPM. The crash says nothing about the offered rate, so
the trial is repeated like one with a rejected shutdown, and it is recorded.

Unstarted trial: the traffic generator reserves hugepages on its own NUMA node
for every trial. If the kernel cannot find enough contiguous memory there, the
trial ends before any packet is sent. It is recorded as invalid and repeated.

Interrupted trial: the host stopped during the trial, so no result was recorded.
A resumed campaign records the attempt as invalid, whatever files it left, and
measures the trial again.
"""
import json
from pathlib import Path
import re
import subprocess
import time

import ndrpdr as ndr

ATTEMPTS = 4
NO_HUGEPAGES = 'RuntimeError: generator-local hugepages unavailable'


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


def record_unstarted(base, state, restore_check):
    """Record a trial that failed for lack of generator memory, before any traffic."""
    current = state.get('current') or {}
    if not current.get('directory'):
        return False
    failed = base / current['directory']
    log, generator = failed.with_suffix('.log'), failed / 'generator'
    if not log.is_file() or NO_HUGEPAGES not in log.read_text(errors='replace'):
        return False
    if not generator.is_dir() or any(generator.iterdir()):
        return False
    restore_check(failed, current['plan']['variant'])
    cleanup = json.loads((failed / 'raw/runtime-cleanup.json').read_text())
    if any(entry['status'] not in ('removed', 'absent') for entry in cleanup):
        raise RuntimeError('Host cleanup after the unstarted trial needs attention')
    evidence = failed / 'setup-failure.json'
    ndr.save(evidence, {'reason': 'Generator hugepages unavailable; no traffic was sent', 'trial': current,
                        'attempt_log_sha256': ndr.digest(log)})
    state['points'].append({'identity': ['invalid-attempt', current['directory']],
                            'relative': current['directory'], 'classification': 'invalid', 'returncode': 1,
                            'evidence_file': evidence.name, 'evidence_sha256': ndr.digest(evidence)})
    state['current'] = None
    ndr.save(base / 'campaign-status.json', state)
    return True


def boot_time():
    return int(re.search(r'^btime (\d+)$', Path('/proc/stat').read_text(), re.M)[1])


def record_interrupted(base, state, booted=None):
    """Record the trial that was running when the host stopped.

    The host must have booted after the last write to the trial. The reboot
    itself removed its processes, XDP programs, and host settings.
    """
    current = state.get('current') or {}
    if not current.get('directory'):
        return False
    relative = current['directory']
    if any(point.get('relative') == relative for point in state['points']):
        return False
    failed = base / relative
    log = failed.with_suffix('.log')
    if not log.is_file() or not failed.is_dir():
        return False
    booted = boot_time() if booted is None else booted
    written = max(path.stat().st_mtime for path in (log, failed, *failed.rglob('*')))
    if written >= booted:
        return False
    evidence = failed / 'host-interruption.json'
    ndr.save(evidence, {'reason': 'The host stopped during the trial', 'trial': current,
                        'last_write_epoch': written, 'host_boot_epoch': booted,
                        'files_left': sorted(str(path.relative_to(failed)) for path in failed.rglob('*')
                                             if path.is_file() and path != evidence),
                        'attempt_log_sha256': ndr.digest(log)})
    state['points'].append({'identity': ['invalid-attempt', relative], 'relative': relative,
                            'classification': 'invalid', 'returncode': 1, 'evidence_file': evidence.name,
                            'evidence_sha256': ndr.digest(evidence)})
    state['current'] = None
    ndr.save(base / 'campaign-status.json', state)
    return True


def repeat_after_crash(campaign, measure):
    for attempt in range(ATTEMPTS):
        started = subprocess.check_output(['date', '+%Y-%m-%d %H:%M:%S'], text=True).strip()
        try:
            return measure()
        except RuntimeError:
            if record_unstarted(campaign.base, campaign.state, campaign.restore_check):
                print(ndr.now(), 'INVALID no generator hugepages; trial repeated', flush=True)
                time.sleep(20)
                continue
            evidence = crashed(campaign.base, campaign.state, started)
            if evidence is None:
                raise
            record(campaign.base, campaign.state, evidence)
            print(ndr.now(), 'CRASH of the OpenNetVM manager; trial repeated', flush=True)
    raise RuntimeError(f'{ATTEMPTS} attempts at one trial crashed or could not start')
