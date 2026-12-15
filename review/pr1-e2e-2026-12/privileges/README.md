# Least-privilege sudo for the PR #1 end-to-end hardware review

Nothing here has touched amma. These are the files you review, plus how they were tested.

## 1. What needs root, and why

Source: a line-by-line inventory of the harness (`review-full-evaluation` @ `fed9db8`) and of the route-gate script (`cross-chain-communication`).

| Root operation | Why root is required | Where |
|---|---|---|
| Attach/detach XDP programs, open zero-copy AF_XDP sockets on the DUT ports | `CAP_NET_ADMIN` + `CAP_BPF`/`CAP_SYS_ADMIN` | manager (libxdp), `xdp.sh` |
| `ethtool -L` channels, `-A` pause frames, `-K/-N` flow steering on the 4 test NICs | `CAP_NET_ADMIN` | `nic.sh`, `capacity_support.py` |
| Write `/proc/irq/N/smp_affinity_list` for the DUT queue IRQs | root-only proc file | `capacity_support.py` |
| Pause/resume `irqbalance` (SIGSTOP/SIGCONT) during a point | signal to a root process | `capacity_support.py` |
| Set `nr_hugepages` on NUMA nodes 2 and 3; mount/unmount hugetlbfs | root-only sysfs, `CAP_SYS_ADMIN` | `hugepages.sh`, `measure_point.py` |
| DPDK EAL as root: hugepages, `/run/dpdk`, `ulimit -l unlimited` | memory locking, device access | every runner |
| `perf stat -a -C <DUT CPUs>`, with MSR (mperf/tsc) events | system-wide PMU access | `measure_point.py` |
| `sched_setaffinity` on generator and DUT threads | other processes' affinity | `measure_point.py` |
| Gates: temporary IPs/neighbors on the generator NICs, `modprobe pktgen` (in-tree module) | `CAP_NET_ADMIN`, module loading | `run_combined_traffic_gate.sh` |
| memcpy uprobe audit (`bpftrace`), `perf record` for the O2A ceiling investigation | BPF/uprobes, system-wide perf | our audit steps |

Everything else runs as you, `raj.modi`, never through sudo:
- cloning and building (DPDK, manager, NFs, generator, baselines);
- the analysis scripts, the tests and the report;
- copying results out.

## 2. Why a plain sudo rule on the harness would be full root

The inventory found that the harness, run from a user-writable checkout, is root-equivalent in several ways:
- It `source`s bash config files.
- It runs binaries named by environment variables.
- The manager `exec`s NF binaries from a path compiled into it (Harsh's frozen binary execs NFs from his writable tree).
- Its **restore steps** read their inputs from state files in the results folder:
  - paths and values to write as root (`cpu-governors.tsv`, `hugepages.tsv`, IRQ affinities);
  - PIDs to kill (`pids.tsv`);
  - interfaces to reconfigure;
  - directories to `rm -rf` (`..` is not blocked).
- `runtime_cleanup.py --report` writes any path.
- `make` and `git` run as root.

Allowing `python3`, `bash`, `env`, `flock`, `run_point.py` or `ndrpdr.py` through sudo would therefore grant unrestricted root. **None of them is allowed.**

## 3. What is granted

One sudo rule, for one root-owned program, with fixed argument lists:

```
Cmnd_Alias PR1E2E = /opt/pr1-e2e/sbin/pr1-e2e status, ... point *, ... gate {off,a2o,o2a,bidir} {release,validation},
                    ... kill-nf {TERM,KILL} {bridge,simple_forward}, ... memcpy-audit, ... perf-record, ... cleanup
Defaults!PR1E2E env_reset, !setenv, log_output
raj.modi ALL=(root) NOTAFTER=<install time + 6 h, UTC> NOPASSWD: PR1E2E
```

(Full text: `sudoers.template`.) Every argument list is exact except `point *`. For `point`, the wrapper checks each argument:

| Argument | Allowed values |
|---|---|
| variant | one of 7 names (not KNI) |
| size | 64 / 128 / 512 / 1024 |
| rate | an integer from 1000 pps to line rate |
| duration | 5 or 30 s |
| repetition | 1–10 |

Any other text, extra argument or path is rejected.

**What the wrapper (`pr1-e2e`) guarantees:**
- **Caller input cannot change what runs as root.**
  - The program, scripts, configs, binaries, output path and environment are all fixed constants inside `/opt/pr1-e2e`, which is a root-owned, read-only snapshot.
  - The snapshot's sha256 is reviewed by you before install, and checked file by file against its manifest.
- **No user-writable restore inputs.** Results go to a fresh root-owned directory under `/var/lib/pr1-e2e/results`, so the harness's restore steps only ever read root-owned files. `SUDO_UID` is not passed on, so the harness's `chown` back to the caller does nothing.
- **Every job is a transient systemd unit** (`pr1-e2e-job.service`) with:
  - `PrivateTmp=yes`: predictable `/tmp` names can't be hijacked by other users;
  - `ProtectHome=read-only`: root can't write into any home directory;
  - `ProtectSystem=full`;
  - `NoNewPrivileges=yes`.
- **Stopping only ever hits our own processes.** "Stop" and `kill-nf` act only on processes inside that unit's cgroup. The wrapper never uses `pkill` by name, which would hit Harsh's processes too.
- **It never overlaps another experiment.** It holds Harsh's hardware lock (`.paper-hardware.lock`, opened read-only with `O_NOFOLLOW`) plus its own lock. It refuses to start if either is held, or if any other benchmark process (manager, generator, NFs, `run_point`, `ndrpdr`, `continue_*`) is running.
- **It only touches the four cabled test NICs.** Configs may only name `enp129s0f0np0`, `enp129s0f1np1`, `enp193s0f0np0` and `enp193s0f1np1`. The management NIC `enp68s0f0np0` is rejected.
- **It never leaves irqbalance paused.** It always resumes it, even after an error or Ctrl-C.
- **Every session is recorded.** `log_output` lets you replay any session with `sudoreplay`.

### Additions after Harsh's handover (11 December)

- **Bundle contents.** The bundle is built as `raj.modi` by `build-bundle.sh` and holds:
  - the PR head `3de0d27`, cloned fresh from GitHub and built per the README (clean-build check passed);
  - two manager builds (release and `VALIDATION=1`), compiled with their NF path set to `/opt/pr1-e2e/impl-*` inside a private user and mount namespace;
  - Harsh's harness working tree (`b9fc0be` plus his teardown fix);
  - his frozen generator and env profiles, the FLASH and stock OpenNetVM builds, and his frozen `runtime_cleanup.py` (`edd8fd30…`).
- **libxdp.** `/usr/local/lib/libxdp.so.1.6.0` on amma is owned by `raj.modi`, mode 775. Anything running as that user could replace a library that root jobs load. Jobs therefore load the bundle's own libxdp 1.6.3:
  - built from source against the packaged libbpf-dev 0.5.0 headers, because `/usr/include/bpf` no longer matches its package;
  - loaded through a fixed `LD_LIBRARY_PATH=/opt/pr1-e2e/lib`.
- **Library and symlink rules in `setup.sh`.** It now allows only `$ORIGIN` library search paths, and only relative symlinks that are listed in `MANIFEST.links` and resolve inside the snapshot. Every library must resolve to `/lib`, `/usr/lib` or the snapshot.
- **New fixed subcommands:**
  - `capture`: an 8 s header capture on the generator RX port during our O2A job (for F1);
  - `point … mpwqe-off`: O2A only; sets the `xdp_tx_mpwqe` flag off on the two DUT ports for that point, then restores it;
  - `memcpy-audit`: uses debug-symbol uprobe offsets instead of bpftrace, which isn't installed.
- **Jobs mount `/opt/pr1-e2e` read-only.**

## 4. Expiry, including after a reboot, and failure safety

Expiry is enforced three independent ways:
1. **`NOTAFTER=` inside the sudo rule.** sudo itself refuses after that time. It needs no timer, so it holds across reboots and even if every other mechanism fails.
2. **The wrapper's own expiry check** (`/opt/pr1-e2e/etc/expires-epoch`).
3. **A persistent systemd timer** (`OnCalendar=<expiry>`, `Persistent=true`, unit files in `/etc/systemd/system`). It runs the revoke script, which deletes the rule, snapshot and timer. If the machine is off at expiry, it runs at the next boot.

The install order makes failure safe:
- The snapshot, revoke script and timer go in first.
- The timer must be verified enabled and active before anything else proceeds.
- The sudo rule is installed **last**. It is validated alone with `visudo -cf`, then the whole config is validated with `visudo -c`.
- Any error at any step triggers a full rollback, so no rule is left behind.
- Setup refuses to run if the existing sudoers config doesn't validate, or if any of its files already exist. It never edits `/etc/sudoers` or any other drop-in.

## 5. Operations that stay manual (yours to run, or skipped)

| Operation | Why it is not covered |
|---|---|
| KNI baseline (`insmod rte_kni.ko`, NetworkManager, `tc`) | Loads an out-of-tree kernel module, which is arbitrary kernel code. Excluded from the wrapper; we either skip the KNI re-run or you run it. |
| Turbo / C-states / governor / `isolcpus` (finding F6) | System-wide, affects everyone on the machine. Your call, outside the wrapper. |
| Stopping Open WebUI, GNOME and other services | Not ours to touch. |
| Installing packages (e.g. `bpftrace` if missing) | Package installs run arbitrary maintainer scripts. |
| The setup and revoke themselves | |

**Approved by you on 2026-12-11** (these happen inside the wrapper because Harsh's measurement protocol does them, and all are restored after every point):
- irqbalance is paused for the duration of a point;
- the hugepage pools on nodes 2 and 3 are changed;
- the generator NICs' channels and pause settings are changed.

The wrapper always restores these after each point, and the revoke script resumes irqbalance as a last resort.

## 6. How it will run (once Harsh says he's done)

1. **As `raj.modi`, no sudo:**
   - build everything from the pinned commits into `~/pr1-e2e/stage`, with the manager's NF path compiled as `/opt/pr1-e2e/impl-*`;
   - write `MANIFEST.sha256`;
   - pack `~/pr1-e2e/bundle.tar`;
   - fill the bundle hash into `~/pr1-e2e/setup.sh`.

   I then send you both sha256 values and the file list.
2. **You review and run ONE command.** It copies the setup script to a root-only location, checks its hash, then runs it:

```bash
sudo sh -c 'install -o root -g root -m 0500 /home/raj.modi/pr1-e2e/setup.sh /root/pr1-e2e-setup.sh && echo "<SETUP_SHA256>  /root/pr1-e2e-setup.sh" | sha256sum -c - && /root/pr1-e2e-setup.sh'
```

3. **Verify the grant:**

```bash
sudo -l -U raj.modi | sed -n '/pr1-e2e/,$p'
```

```bash
systemctl list-timers pr1-e2e-revoke.timer --no-pager
```

```bash
stat -c '%U:%G %a %n' /etc/sudoers.d/90-pr1-e2e /opt/pr1-e2e /opt/pr1-e2e/sbin/pr1-e2e
```

4. **Revoke at any time.** This removes the rule first, stops our job, restores the DUT, resumes irqbalance, and deletes the snapshot and timer. Results stay in `/var/lib/pr1-e2e/results`.

```bash
sudo /usr/local/sbin/pr1-e2e-revoke
```

5. **Emergency, rule only:**

```bash
sudo rm -f /etc/sudoers.d/90-pr1-e2e
```

## 7. What was tested (Ubuntu 22.04, sudo 1.9.9, systemd as PID 1, in a container)

- **Allowed commands run:**
  - `status`, `point`, `gate bidir validation`;
  - `kill-nf` and `memcpy-audit` correctly refuse when no job is running.
- **sudo refuses:**
  - `/bin/sh`, `python3`;
  - `gate bidir debug`, `status --extra`;
  - `VAR=value` assignments, `-E`.
- **The wrapper refuses:**
  - KNI;
  - rate `99999999999`, `1000;id`;
  - an extra `--output /etc`.
- **Inside a job:**
  - `/home` is read-only, `/tmp` is private, and `SUDO_UID` is absent;
  - results are `root:root 0644/0755`;
  - the snapshot has no non-root or group/other-writable file.
- **Restart before expiry:** the timer stays enabled and active, and sudo still works.
- **Manual revoke:** rule, wrapper, snapshot and timer are removed; sudo asks for a password again; results are kept.
- **Rollback, with no rule left and `visudo -c` still OK, when:**
  - the bundle contains a symlink;
  - the bundle was swapped after its hash was reviewed;
  - the timer fails to verify;
  - the sudo rule fails to validate.
- **Expiry while powered off:** with a 90 s window and the container stopped across the deadline, after boot sudo refuses and the timer has run the revoke.

### Fixes after the first hardware runs (11 December, 15:10–15:28 UTC)

- Results live in `/var/lib/pr1-e2e/bench/results`: the harness rejects any output
  whose real path lacks `/bench/results/`.
- `gate` passes the PR's documented configuration from `docs/reproducing.md`
  (2 native + 2 ONVM NFs, `O2A_AFTER_SERVICE=2`, `O2A_TARGET_NATIVE=0`, cores 23–31).
- Point directories have short names (`HHMMSS-o2a-64-944223-r1`): DPDK's
  `/var/run/dpdk/<prefix>/mp_socket` must stay under the 108-byte socket limit.
- The harness's own runtime checks look for the PR build under `harness/`; the bundle
  links those four paths to `impl-release/` (relative links, checked by setup).
- New `prepare-memory` (no arguments): `sync`, drop **clean** page cache
  (`drop_caches=1`, no slab, no dirty data), compact nodes 2 and 3. It changes no pool
  size; it only lets the harness's own 2 MiB pool request on node 2 succeed. Node 2 had
  3.5 GB free and 56 GB of page cache, so the 4 GB generator pool failed. Before/after
  numbers are appended to `bench/results/memory-prep.jsonl`.
- Each `impl-*` folder carries a one-commit, hook-free git history of the PR commit,
  because the harness records `git -C <implementation> rev-parse HEAD` and stops if it fails.
