#!/bin/bash
# Read-only status line; exit 0 when stages 3-4 are finished, failed, or their drivers are gone.
B=~/Afxdp_path_manager/bench/results/review-full-20261203
python3 -I - "$B" <<'PY'
import json, sys, subprocess
b = sys.argv[1]
r = lambda f: json.load(open(f'{b}/{f}'))
p3, p4 = r('profiling-continuation-status.json'), r('matched-continuation-status.json')
plan = {s['id']: s.get('status') for s in r('experiment-plan.json')['stages']}
alive = subprocess.run(['pgrep', '-f', 'continue_(profiles|matched_baselines)[.]py'], capture_output=True, text=True).stdout.split()
print(f"03={plan['03']}:{p3.get('stage')} err={p3.get('error')} | 04={plan['04']}:{p4.get('stage')} err={p4.get('error')} | drivers={len(alive)}")
done = str(plan['04']).startswith('measured') or p3.get('error') or p4.get('error') or not alive
sys.exit(0 if done else 1)
PY
