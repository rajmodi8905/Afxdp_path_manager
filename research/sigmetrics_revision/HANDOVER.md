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

## 4. What is running now

Root unit **`xpm-resume-seq4`** runs `/var/lib/xpm-next/resume-seq.sh` (copy in `run-scripts/resume-seq.sh`). It started at 12:37 IST. Steps, in order:

1. **P4 TX zero-copy qualification:** done, rc 0, 6/6 points valid.
2. **P4 main campaign:** `p4-onvm-native-adapter/bench/results/p4-adapter-run/main/`, about 10 h, expected around 22:45 IST. It compares XPM O2A against `adapter-dedicated` and `adapter-fused` at 64/128/1024/1518 B, at loss threshold and at 10/50/90% latency loads. If a point fails only because a DUT process took more than 10 s to exit, the step retries, at most 3 times. The attempt is moved to `aside/*-slowstop-N` and logged in the queue as `p4-retry`.
3. **E5 at 1518 B:** real NFs (payload scan, AES, monitor), fresh campaign in `p5-deployment/e5-1518`.
4. **E4:** first a no-load check comparing one channel with a dedicated TCP queue (`e4-check/`), then the full rerun with the TCP queue (`e4-v2`).
5. **E3, split interrupts:** `e3-split`. It runs last because amma froze during this step on 17 Dec.
6. `resume-done`.

Every step applies and restores host isolation. A step that fails within 10 minutes writes `halt <step>-fast-fail` and stops the queue.

**Check progress:**
```bash
ssh amma.iitgn.ac.in 'systemctl is-active xpm-resume-seq4; tail -5 ~/xpm-next/xpm-next-run/bench/results/p5-deployment/sequence.tsv; grep -c "DONE.*valid" ~/xpm-next/p4-onvm-native-adapter/bench/results/p4-adapter-run/main.log'
```

**Root access:** `/etc/sudoers.d/93-xpm-next`, passwordless, expires Fri 18 Dec 04:15 IST (timer `xpm-next-revoke`). Never extend or create grants yourself; the user runs the grant command. Hardware lock: `~/Afxdp_path_manager/bench/results/.paper-hardware.lock`. Run hardware jobs only as `sudo systemd-run --unit=... --collect --slice=afxdpbench.slice <script>`, so they don't depend on the VPN.

## 5. After the queue finishes

1. **Analyse.** The tools are in the checkouts on amma; run them with `python3 -I`.
   - P4: `bench/review/report_adapter.py` in the P4 checkout, over `p4-adapter-run/main`.
   - E3: `bench/p5/p5_report.py e3 --campaign .../e3-split`.
   - E4: `p5_report.py e4 --campaign` for each of `e4-check/one-channel`, `e4-check/tcp-queue` and `e4-v2`.
   - E5: `p5_report.py e5 --campaign .../e5-1518`, plus `bench/review/report_ndrpdr.py`.
2. **Classify each result as a testing or an architecture issue:**
   - If E3 (each chain at 50%/90% load, alone vs both together) still caps near 1.95 Mpps per chain with split IRQs, that's an architecture limit: report it.
   - If E4 TCP with a dedicated queue stays far below the 6.9 Gb/s TCP-alone baseline, that's an architecture limit of the XDP_PASS path on the XSK queue: report it.
   - If P4's competing adapter matches or beats XPM, say so in the paper (novelty claim).
3. **Write the P4 and P5 stage reports** as `campaigns/p4-adapter/report.md` and `campaigns/p5-deployment/report.md`, in the 6-point format. Update `claim_ledger.csv` and `progress.md`. Commit and push to `xpm-next-run`.
4. **Clean up amma:**
   - Set the USB hub back: `echo auto | sudo tee /sys/bus/usb/devices/usb3/power/control`.
   - Confirm no XDP programs are on the test ports (`ip -d link show` on `enp129s0f0np0`, `enp129s0f1np1`, `enp193s0f0np0`, `enp193s0f1np1`).
   - Confirm `user.slice` and `system.slice` have empty `AllowedCPUs` with effective cpuset 0-31, CPU boost is 1, no `xpmcoex` netns remains, the hardware lock is free, and test-port channels are 1.
5. **Report to the user in IST:** the results, testing vs architecture classification, and what changed.

## 6. Known results so far (64 B unless stated)

| Item | Result |
|---|---|
| A2O, NDR/PDR Mpps | 2.33/3.60 (64 B), 2.35/3.56 (1024 B), 2.45/3.04 (1518 B) |
| O2A at 1518 B, NDR/PDR | 2.44/3.69 Mpps |
| E5 at 64 B | PDR 0.806 Mpps, NDR ~0.70. Intentional NF drops are counted separately from loss |
| E3 first run | Capped at ~1.95 Mpps per chain, 45% loss at 0.9. **Testing issue:** both DUT ports' IRQs were on CPU 23 (fixed with split IRQs) |
| E4 first run | TCP fell from 6.9 to 0.6 Gb/s. **Mostly testing issues:** single queue, baseline run without the generator, whole-run retransmits, iperf on CPU 0 (fixed in `f716e99d`) |
| P1 overhead at 1 Mpps | −0.06% to +0.01% |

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
