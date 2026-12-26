#!/usr/bin/env python3
"""Resume the frozen E2 acquisition after an audited collector timing error."""
import json
import os
from pathlib import Path
import sys

root = Path(os.environ['XPM_HARNESS'])
sys.path.insert(0, str(root / 'reproduce/campaign'))
import run_e2
from paths import hardware_lock

TIMING_ERROR = 'collector window differs from generator interval by more than 1%'


def recover(output):
    sys.path.insert(0, str(root / 'bench/paper'))
    from run_point import verify_restoration
    state_path = output / 'campaign-status.json'
    state = json.loads(state_path.read_text())
    current = state.get('current')
    if state['status'] != 'stopped' or not current:
        raise RuntimeError('Expected an unrecorded stopped E2 point')
    relative = current['directory']
    failed = output / relative
    summary = failed / 'measurement-summary.json'
    data = json.loads(summary.read_text())
    if set(data.get('errors', [])) != {TIMING_ERROR} or data.get('generator_rate_pass') is not True:
        raise RuntimeError('The stopped point is not the isolated collector-window timing error')
    verify_restoration(failed, current['plan']['variant'])
    cleanup = json.loads((failed / 'raw/runtime-cleanup.json').read_text())
    if any(item['status'] not in ('removed', 'absent') for item in cleanup):
        raise RuntimeError('Runtime restoration is incomplete')
    audit = failed / 'collector-window-rejection.json'
    run_e2.ndr.save(audit, {'reason': TIMING_ERROR, 'original_summary_sha256': run_e2.ndr.digest(summary),
                            'original_log_sha256': run_e2.ndr.digest(failed.with_suffix('.log')),
                            'wrapper_sha256': run_e2.ndr.digest(Path(__file__).resolve()),
                            'current': current, 'restoration_verified': True})
    state['points'].append({'identity': ['invalid-attempt', relative], 'relative': relative,
                            'classification': 'invalid', 'returncode': 1, 'evidence_file': audit.name,
                            'evidence_sha256': run_e2.ndr.digest(audit)})
    state['current'] = None
    run_e2.ndr.save(state_path, state)
    print(f'Recorded rejected collector interval {relative}; retrying the same identity', flush=True)


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('root required')
    # A collector timing error is censored, never accepted as evidence of PDR.
    # Do not modify the actual frozen source or measurement policy.
    run_e2.ndr.SOURCE_ERRORS.add(TIMING_ERROR)
    if '--recover-collector-window' in sys.argv:
        sys.argv.remove('--recover-collector-window')
        output = Path(sys.argv[sys.argv.index('--output') + 1])
        with hardware_lock():
            recover(output)
    run_e2.main()
