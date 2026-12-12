#!/usr/bin/python3 -I
"""Run wrapper points listed in a job file (so no benchmark names appear in any argv).
Job file lines:  LOGNAME SIDE POINT-ARGS...   (SIDE = capture | memcpy-audit | perf-record | killnf:SIG:NAME | -)
Usage: drive.py JOBFILE"""
import json, os, subprocess, sys, time, glob
W = '/opt/pr1-e2e/sbin/pr1-e2e'
GEN = 'bench_' + 'capacityg'
RES = '/var/lib/pr1-e2e/bench/results'
SHORT = {'combined_manager_native_only': 'nat', 'combined_manager_onvm_only': 'onvm', 'zero_copy_ipc_o2a': 'o2a', 'flash_vanilla': 'flash', 'upstream_open_netvm': 'uonvm', 'dpdk_l2fwd': 'l2fwd', 'xdp_tx': 'xdptx'}
def generator_up():
    for pid in os.listdir('/proc'):
        if pid.isdigit():
            try:
                if open(f'/proc/{pid}/comm').read().strip() == GEN: return True
            except OSError: pass
    return False
def summary(variant, label=None):
    dirs = sorted(glob.glob(f'{RES}/*-{label or SHORT[variant]}-*'), key=os.path.getmtime)
    if not dirs: return 'no output dir'
    d = dirs[-1]
    for name in ('point.json', 'measurement-summary.json'):
        try:
            p = json.load(open(os.path.join(d, name)))
            return (f"{os.path.basename(d)} {name} rx_mpps={p.get('rx_mpps')} loss={p.get('loss_pct')} "
                    f"correct={p.get('correctness_pass')} cleanup={p.get('cleanup_verified')} errors={p.get('errors')}")
        except (OSError, ValueError): pass
    return os.path.basename(d) + ' (no point.json)'
for line in open(sys.argv[1]):
    if not line.strip() or line.startswith('#'): continue
    logname, side, *args = line.split()
    prefix = ['sudo', '-n', W, 'point']
    label = None
    if args[0].startswith('ab:'):
        _, mgr, lib, label = args[0].split(':')
        prefix = ['sudo', '-n', '/usr/bin/python3', '-I', '/var/lib/pr1-e2e/ab/ab.py', mgr, lib, label]
        args = args[1:]
    log = os.path.expanduser(f'~/pr1-e2e/logs/{logname}.log')
    os.makedirs(os.path.dirname(log), exist_ok=True)
    t0 = time.time()
    with open(log, 'w') as out:
        point = subprocess.Popen([*prefix, *args], stdout=out, stderr=subprocess.STDOUT)
        if side != '-':
            while point.poll() is None and not generator_up(): time.sleep(0.5)
            if point.poll() is None:
                time.sleep(3)
                cmd = ['kill-nf', *side.split(':')[1:]] if side.startswith('killnf:') else [side]
                r = subprocess.run(['sudo', '-n', W, *cmd], capture_output=True, text=True)
                out.write(f'\n## side {cmd} at {time.time()-t0:.1f}s rc={r.returncode}\n{r.stdout}{r.stderr}\n')
        rc = point.wait()
        out.write(f'\n## point rc={rc} wall={time.time()-t0:.0f}s\n')
    tail = [l for l in open(log).read().splitlines() if l and not l.startswith(('{', 'pr1-e2e: output'))][-3:]
    made = [l for l in open(log) if l.startswith('pr1-e2e: output ')]
    shown = summary(args[0], label) if made and os.path.basename(made[-1].split()[-1]) in summary(args[0], label) else 'NO NEW OUTPUT (refused or failed before start)'
    print(f'== {logname} rc={rc} {time.time()-t0:.0f}s :: {shown}', flush=True)
    if rc: print('   ' + ' | '.join(tail)[:500], flush=True)
