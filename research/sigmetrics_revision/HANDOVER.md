# Handover: XPM SIGMETRICS 2027 revision, "next iteration"

This file lets another agent continue the work without the chat history. Last updated **Thu 17 Dec 2026, 13:00 IST**. All times are IST (UTC+5:30), and you should quote times to the user in IST too.

## 1. Goal

Harsh's brief, "XPM: next research and benchmarking iteration", asks for evidence for the SIGMETRICS 2027 paper (main target; ICDCS is on hold). The priorities:

| # | Priority | Status |
|---|---|---|
| P1 | Ownership fix: fix the drop-path frame leak, run deterministic tests, list unsupported conditions, measure overhead | **Done.** [Report](campaigns/p1-ownership/report.md), branch `p1-ownership-fix` |
| P2 | Root cause of ingress receive-buffer loss | **Done.** [Report](campaigns/p2-ingress/report.md) |
| P3 | Copy vs ownership transfer, paired, around 128 B and the 1500-byte MTU | **Done.** [Report](campaigns/p3-copy-transfer/report.md) |
| P4 | Simplest competing ONVM adapter with native in-process NFs, compared fairly | **Running** on amma (see §4) |
| P5 | Deployment: A2O/O2A, 1500 MTU, concurrent chains (E3), Linux TCP alongside (E4), real NFs (E5) | **Partly done.** A2O and O2A 1518 B are finished, and so is E5 at 64 B. E5 at 1518 B, E4 and E3 are queued after P4 |
| P6 | References: matched FLASH chain, modern DPDK AF_XDP | **Blocked.** Vanilla FLASH's chain mode never signals it is ready, and DPDK 24.11 doesn't build on amma. Record it as blocked; don't modify FLASH |

Integrity rules from the brief:
- Keep the claim ledger (`claim_ledger.csv`) and the progress tracker (`progress.md`) up to date.
- Write each stage report in 6 points: work, measurements, interpretation, claims supported or refuted, limitations, next experiment.
- Never fabricate, infer missing data or suppress unfavourable results.
- If a result is bad, decide whether it's a **testing** issue (fix it and rerun) or an **architecture** issue (report it honestly).

## 2. Paper-scope rules (from the user)

- Three headline comparisons: native chain vs FLASH, ONVM chain vs stock ONVM, full architecture vs KNI. We may be on par or slightly behind on the first two, but should win the third. KNI is now kept only as historical reference data (Harsh's point that it's a weak baseline).
- Vanilla FLASH only. Never mention or make FLASH kernel changes.
- Fix and rerun only bugs on our side.

## 3. Where things are

**GitHub** (`rajmodi8905/Afxdp_path_manager`). Commit only as `git -c user.name=RAJMODI -c user.email=24110282@iitgn.ac.in`, with no Claude co-author trailers. Push every change promptly, because Claude Duet only sees GitHub.

| Branch | Contents |
|---|---|
| `xpm-next-run` | **Main branch for this iteration.** The harness (`bench/p5/*`, `bench/review/*`), research records in `research/sigmetrics_revision/`, and copies of the run scripts in `research/sigmetrics_revision/run-scripts/` |
| `p1-ownership-fix` | The P1 frame-leak fix |
| `p2-ingress-instrumentation` | The P2 instrumentation |
| `p4-onvm-native-adapter-harsh-ai` | The P4 competing adapter, as run on amma (`fc203d6d`: manager master lcore 24, not 23) |
| `final_pr` (PR #2), `final_branch_with_results`, `paper-final` | Earlier paper and results deliverables. Don't rewrite them |

**amma** (`ssh amma.iitgn.ac.in`, needs the IITGN VPN; the user reconnects it when asked):

| Path | What |
|---|---|
| `~/xpm-next/xpm-next-run` | XPM checkout used for runs, detached at `f716e99d`. Its `bench/results` is a symlink to `~/Afxdp_path_manager/bench/results` |
| `~/xpm-next/p4-onvm-native-adapter` | P4 checkout at `fc203d6d`. The harness requires it to be committed and clean |
| `~/Afxdp_path_manager` | Root checkout. **Don't modify its code**; only its results folder is used |
| `/var/lib/xpm-next/*.sh` | Root-owned run scripts that root units execute. Local copies are in `run-scripts/` |
| `/var/lib/pr1-final/host_isolation.py` | Applies and restores CPU isolation (boost off, performance governor, C-states ≤ C1, system slices confined to CPU 0) |
| `~/xpm-next/xpm-next-run/bench/results/p5-deployment/sequence.tsv` | **Queue log**: one line per step, as `step<TAB>time<TAB>rc`. Read this first |
| `.../p5-deployment/aside/` and `p4-adapter-run/aside/` | Failed or superseded attempts. They are moved here, never deleted |

## 4. State as of 18 Dec 2026, ~19:00 IST

**Running:** unit `xpm-p4-redirect` (script `run-scripts/p4-redirect.sh`): full P4 XPM-only campaign
(64/128/1024/1518 B, PDR + latency) with the redirect-only XDP program, output
`~/xpm-next/p4-onvm-native-adapter/bench/results/p4-redirect/main`. Started 18:16 IST, expected
~20:45 IST. Progress: `grep "^Current\|completed cases" .../p4-redirect/main/progress.md`;
queue log `~/xpm-next/xpm-next-run/bench/results/p5-deployment/sequence.tsv` (`p4r-*` lines;
`p4r-done` = finished). Stop cleanly between attempts with `touch .../p4-redirect/STOP`.

**P4 root cause found (18 Dec, 17:00–18:45 IST).** XPM's O2A ceiling (~2.82 Mpps at 64 B vs the
adapter's 3.47) came from XPM's own XDP program: it parses every packet (ARP / TCP-22 / pass rules),
so the queue IRQ CPU 23 — NUMA node 2, while the NIC and UMEM are on node 3 — takes the first DRAM
miss on each frame (~117 ns/packet, visible as a stall in `__xsk_map_redirect`). The DPDK PMD's
default program (used by the adapter) never reads the packet. Evidence chain (all on amma under
`p4-onvm-native-adapter/bench/results/`):
1. need_wakeup on (`p4-needwakeup2`): 2.81 Mpps → not the cause.
2. 2048-entry rings (`p4-ring2048`, build `~/xpm-next/xpm-ring2048`): 2.81 Mpps → not the cause.
3. Saturated CPU-23 profile (`p4-profile-sat`): XPM 355 ns/packet vs adapter 288; the difference is
   `__xsk_map_redirect` (124.5 vs 7 ns). `perf c2c` (`p4-c2c`): no contended kernel line; IBS shows a stall, not a slow load.
4. Redirect-only program (`p4-minxdp`, build `~/xpm-next/xpm-minxdp`, source
   `campaigns/p4-adapter/diag/af_xdp_kern_min.c`): **3.66 Mpps** at saturation, 0.00007% loss at 3.3 Mpps.
Fix committed as an opt-in second program `xdp_redirect_prog` in `af_xdp_kern.c` (xpm-next-run
`76b861d2`), selected by `BENCH_XDP_PROG=xdp_redirect_prog` (manager `-P`); default unchanged; the
manager refuses `AFXDP_XDP_PASS` with it. P4 branch `b2712489` passes the variable too.
**Paper must disclose:** XPM changed after the first comparison; redirect-only gives up kernel
pass-through on benchmark ports; the IRQ CPU's NUMA placement limits both designs.

**Also done 18 Dec:** E5 1518 B complete (20 kpps, AES-NF bound); P4 and P5 stage reports written;
claim ledger updated. need_wakeup switch (`01825645` + port-1 fix `c9ca55f3`) kept as opt-in.

**Freezes:** amma froze twice (17 Dec 03:31 IST in E3 `--split-irq`; ~18:16 IST in E4 `--tcp-queue`).
**User decision (18 Dec): never run those two configurations again;** reported as a stability limitation.

**Root:** grant `/etc/sudoers.d/92-pr1-e2e-full2`, sudo `NOTAFTER` 07:36 IST Sun 20 Dec; removal timer
`pr1-e2e-full2-revoke.timer` re-armed for the same time. Never extend or create grants yourself.
Hardware lock: `~/Afxdp_path_manager/bench/results/.paper-hardware.lock`. Run hardware jobs only as
`sudo systemd-run --unit=... --collect --slice=afxdpbench.slice <script>` (VPN-independent).
Build: `RTE_SDK=$HOME/Afxdp_path_manager/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc ./scripts/build.sh`;
compile-time overrides go in `EXTRA_CFLAGS` on the `onvm/onvm_mgr` make (env `CFLAGS` breaks the DPDK mk).
Profiling driver: `bench/review/adapter_profile.py` on the P4 branch (`--rate`, `PROFILE_MODE=c2c`).
Gotcha: `pgrep -f <name>` over ssh matches the ssh shell itself; check with `ps` instead.

## 5. What is left
1. When `p4r-done` appears: run `bench/review/report_adapter.py` (P4 checkout) over `p4-redirect/main`,
   compare XPM's PDR/latency per size with the adapter rows of `p4-adapter-run/main`, fill §2b of
   `campaigns/p4-adapter/report.md`, update `claim_ledger.csv` (`p4-adapter-performance`, `novelty`).
2. Fairness check the other way: both systems with IRQs on a NUMA-3 CPU (one size).
3. Consider re-measuring headline XPM numbers with `xdp_redirect_prog` (same program class as the baselines).
4. Optional, needs the user: kernel 6.8.0-138 comparison (reboot), crash capture for the freezes (kdump).
5. P6 (FLASH chain, modern DPDK) remains blocked.
6. Before leaving amma: usb3 `auto`, no XDP on test ports, empty `AllowedCPUs`, boost 1, lock free.

## 6. Known results so far (64 B unless stated)

| Item | Result |
|---|---|
| A2O, NDR/PDR Mpps | 2.33/3.60 (64 B), 2.35/3.56 (1024 B), 2.45/3.04 (1518 B) |
| O2A at 1518 B, NDR/PDR | 2.44/3.69 Mpps |
| E5 at 64 B | PDR 0.806 Mpps, NDR ~0.70. Intentional NF drops are counted separately from loss |
| E3 first run | Capped at ~1.95 Mpps per chain, 45% loss at 0.9. **Testing issue:** both DUT ports' IRQs were on CPU 23 (fixed with split IRQs) |
| E4 first run | TCP fell from 6.9 to 0.6 Gb/s. **Mostly testing issues:** single queue, baseline run without the generator, whole-run retransmits, iperf on CPU 0 (fixed in `f716e99d`) |
| P1 overhead at 1 Mpps | −0.06% to +0.01% |

| P4 (complete, kernel 149), PDR Mpps XPM / adapter-dedicated / adapter-fused | 64 B 2.83/3.43/3.43; 128 B 2.85/2.34/2.28; 1024 B 2.79/3.39/3.39; 1518 B 2.79/3.43/3.46 |
| P4 diagnosis | XPM is capped at ~2.93 Mpps delivered; **all** loss is ingress `rx_out_of_buffer` on the ONVM-side port, zero drops inside XPM, 24,576 free frames; CPU 23 (both ports' IRQs) 92-100% softirq. Same variant delivered 3.69 Mpps at the same CPU-23 load before the reboot (kernel 138). XPM binds without `XDP_USE_NEED_WAKEUP` and calls `sendto()` per TX burst (~930k/s), each scheduling NAPI on CPU 23; DPDK's PMD uses need_wakeup. Opt-in fix `AFXDP_NEED_WAKEUP=1` (`01825645`), not yet measured |
| E5 at 1024/1518 B | Bounded by the stock ONVM `aes_encrypt` NF (~22 / ~15 kpps); XPM delivers all it emits. Audit failures were final-snapshot timing (fixed `037b15b6`) |
| Freezes | 2, both in second-queue/IRQ configs (E3 split-IRQ, E4 tcp-queue); not rerun by user decision |

Odd result to explain before use: in some A2O/O2A rows, p99 latency at 50% load is higher than at 90%.

## 7. Gotchas learned the hard way

- **After any amma reboot**, all of these need restoring:
  - hugepages (node 3 at 1024);
  - test-port channels (1);
  - `/run/dpdk` (recreate as root, mode 0755);
  - the `usb3` storm on kernel 6.8.0-149 (`power/control=on`);
  - stale `raw/state/hugetlbfs` mounts left by killed points: run `bench/common/hugepages.sh restore <state-dir>`;
  - git metadata of any checkout that pointed into `/tmp`.
- **Frozen inputs:** campaigns freeze the hashes of their harness files. A campaign can resume only if no harness file changed; otherwise start a fresh output folder.
- **Unrecorded failed points:** a failed point must be moved aside before resuming ("Inspect unrecorded attempted chain point").
- **Stopping units:** stopping a unit mid-step leaves isolation, netns or ntuple changes behind. Restore them with the step's state file: `host_isolation.py restore --state /var/lib/pr1-final/host-isolation.<tag>-*.json` and `bench/p5/coexist_net.sh restore --state <dir>`.
- **CPU layout:** CPU 23 is on NUMA node 2 and the NIC is on node 3. A DPDK master lcore on 23 breaks node-3-only memory.
- **pgrep/pkill:** don't run `pgrep -f` or `pkill -f` with a pattern that matches your own ssh command line.
- **Never:**
  - touch the management NIC `enp68s0f0np0`;
  - delete `/run/dpdk`;
  - stop GNOME, WebUI or other users' services;
  - reboot, change the kernel or set `isolcpus`;
  - delete results (move them to `aside/`).
- **Secrets:** before every push, grep the diff for secrets (`password|ghp_`). The user once shared the amma password in chat; never use, type or commit it.
- **Shared account:** a VS Code + Codex session (possibly Harsh's AI) was logged in under the user's account on 17 Dec. Don't interfere with it, and ask the user before running anything that could clash.

## 8. Incident log

See `progress.md` § "Testbed incident, 2026-12-17": the 03:31 freeze, the 11:12 reboot, the kernel change from 138 to 149, and the USB storm fix.
