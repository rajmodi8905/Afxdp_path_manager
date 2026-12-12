#!/usr/bin/python3 -I
"""A/B shim around the root-owned wrapper: same locks, profile, cleanup and job sandbox;
only the manager binary (ours|frozen) and the libxdp it loads (ours|system) change.
Usage: ab.py MGR LIB TAG VARIANT SIZE PPS DURATION REP"""
import importlib.machinery, importlib.util, subprocess, sys
W = '/opt/pr1-e2e/sbin/pr1-e2e'
AB = '/var/lib/pr1-e2e/ab'
loader = importlib.machinery.SourceFileLoader('wrapper', W)
w = importlib.util.module_from_spec(importlib.util.spec_from_loader('wrapper', loader))
loader.exec_module(w)
mgr, lib, tag, *args = sys.argv[1:]
assert mgr in ('ours', 'frozen') and lib in ('ours', 'system') and tag.isalnum()
w.SHORT = dict(w.SHORT, **{args[0]: tag})
real_run, real_job = subprocess.run, w.run_job
class Shim:
    def __getattr__(self, name): return getattr(subprocess, name)
    def run(self, command, *a, **k):
        if mgr == 'frozen' and command and command[0] == 'systemd-run':
            # the frozen binary execs NFs from its compiled-in /tmp/afxdp-pr1-review tree
            command = [command[0], '-p', 'BindReadOnlyPaths=/tmp/afxdp-pr1-review', *command[1:]]
        return real_run(command, *a, **k)
w.subprocess = Shim()
def run_job(argv, environment, workdir, output):
    environment = dict(environment)
    if mgr == 'frozen':
        environment['BENCH_MANAGER_BINARY'] = AB + '/frozen/onvm_mgr_combined'
        environment['BENCH_BPF_OBJECT'] = AB + '/frozen/af_xdp_kern.o'
    saved = w.OPT
    if lib == 'system':
        w.OPT = AB + '/sys'          # run_job sets LD_LIBRARY_PATH=OPT/lib and ReadOnlyPaths=OPT
    try:
        return real_job(argv, environment, workdir, output)
    finally:
        w.OPT = saved
w.run_job = run_job
w.check_expiry()
print('ab:', mgr, lib, tag, args, flush=True)
sys.exit(w.cmd_point(args))
