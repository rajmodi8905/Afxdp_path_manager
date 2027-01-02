# Outstanding review-3 measurements

These runs close the hardware gaps listed in PR #4. All times are IST.

## State on 28 December (read this first)

amma lost power on 27 December and booted into Linux `6.8.0-163` on 28 December
at 10:59. Every earlier result is from `-138` or `-149`. Results of different
kernels are never pooled, and no earlier experiment is repeated on `-163`.

| Item | Location |
|---|---|
| Running queue | unit `xpm-r4-queue`, `~/xpm-r4`, harness at `055909de` |
| Its stages | `same-program-onvm-1nf`, `same-program-onvm-4nf`, `same-program-native-1nf` |
| Next, starts by itself | unit `xpm-r5-chain`, `~/xpm-r5`, branch `xpm-adapter-real-chain` |
| Status | `~/xpm-r4/status.tsv`, `~/xpm-r5/chain.tsv`, `~/xpm-r5/status.tsv` |
| Results | `<work dir>/harness/bench/results/review3/` |
| Last start of a trial | 30 December, 02:00 (root access ends at 05:15) |

`xpm-r5-chain` runs `chain_new_experiments.sh`. It waits for `xpm-r4-queue`,
clones the branch, builds the generator, the router and the adapter
(`~/xpm-r5/prepare.log`), qualifies each new stage at low load, and runs the
stages that passed:

| Stage | Question | Registered outcomes |
|---|---|---|
| `copy-states` | Does the slow state end after one buffer pool of backlog? Is the cost per 64 B line? | `copy-state-predictions.json` |
| `descriptor-sizes` | Do frames per transmit descriptor set the rate of the copying state? | `descriptor-size-predictions.json` |
| `program-cost` | What does the classifier cost a mixed chain on `-163`? | `program-cost-predictions.json` |
| `nf-cost` | Up to which NF cost does transfer beat copying? | `nf-cost-predictions.json` |
| `scan-depth` | The same sweep with a real scanner that reads 64 to 1472 bytes | `scan-depth-predictions.json` |
| `real-chain-router`, `real-chain-aes` | XPM and both adapters on chains of real NFs | N3 in `nf-cost-predictions.json` |
| `adapter-crash` | What does killing an NF do to an adapter chain? | none |
| `adapter-crash-new-id`, `adapter-crash-new-core` | The same with a new instance ID, and with a free core as well | none; `adapter-crash-predictions.json` |

`scan-depth` was added after `xpm-r5-chain` had been queued. `real-chain-router`
failed its qualification because one adapter process took more than 10 s to exit
after all its traffic had been counted. Such a trial is now repeated for every
system and stays in the records. The unit `xpm-r6-chain` (`~/xpm-r6`) runs last:
the router chain, and `scan-depth` if `xpm-r5-scan` did not complete it. The unit
`xpm-r7-chain` (`~/xpm-r7`) follows with `adapter-crash-new-id`, `capacity-by-cost`
and `capacity-by-size` (`capacity-predictions.json`). `real-chain-aes` stopped at
trial 89, after its 1518-byte part, because an adapter process was slow to exit.
The unit `xpm-r8-chain` measures its 64-byte part (`real-chain-aes-64`) in the
harness of `~/xpm-r7`.

Router chain and `scan-depth`: complete in `~/xpm-r6` on 28 December (their first
qualification failed on one stray non-IPv4 frame, which the audit now allows).
`adapter-crash-new-id`: complete, and in all nine trials the manager refused the
replacement with "Requested core is busy". The unit `xpm-r10-chain` (`~/xpm-r10`)
therefore runs `adapter-crash-new-core`, which also gives the replacement a free
core (`adapter-crash-predictions.json`). `xpm-r9-chain` finds nothing left to run.

The size trials of `copy-states` refuted the 64-byte line form. Their transmit
counters show why: while copying, the NIC completes a fixed number of
descriptors per second, and the driver packs 3 to 7 copied frames into each
(`score_descriptor_sizes.py`). `xpm-r11-chain` (`~/xpm-r11`) tests this on new
sizes and on the fused adapter (`descriptor-size-predictions.json`).

Result of 29 December: the packing rule holds within 1% at every size with usable
trials, but one time per descriptor fails. A full descriptor takes 1.47 us with 12
blocks of 64 bytes and 1.85 us with 13 to 15 (`score_descriptor_blocks.py`).
`xpm-r12-chain` (`~/xpm-r12`) tests that at new sizes (`descriptor-blocks`,
`descriptor-block-predictions.json`) and then repeats the single-kind comparison
in a second session (`same-program-*-s2`), in another random order.

Dropped on purpose: the 1518 B part of `adapter-session-3` and
`adapter-session-4-no-inline`. Never run the split-interrupt or TCP layouts,
because the host stopped twice while they ran.

After the queue: read each stage's audits, then
`export_december28.py`, `score_copy_states.py`, `score_nf_cost.py`,
`emit_december28_tex.py` and `plot_december28.py`. Check that usb3 is back to
`auto` and `xdp_tx_mpwqe` is on, and stop `xpm-r4-heartbeat`. Report every
outcome, including refuted predictions.

Early sign, one size and one boot: with one ONVM NF at 1024 B, the classifier
that saturated at 3.3-3.4 Mpps on `-149` now reaches 4.8-4.9, with the same
manager binary and XDP object. The cause is unknown. The generator binary also
differs between the two runs.

# Until 27 December

The rest of this file describes the earlier queue on kernel `-149`.

## Where things are on amma

| Item | Location |
|---|---|
| Clean clone of this branch | `~/xpm-r3/harness` |
| Stage status and logs | `~/xpm-r3/status.tsv`, `~/xpm-r3/<stage>.log` |
| Host settings before the runs | `~/xpm-r3/host-before.txt` |
| Adapter and ONVM results | `<25 Dec tree>/source/bench/results/revision-review3/` |
| All other results | `~/xpm-r3/harness/bench/results/review3/` |

The 25 December tree is `~/Afxdp_path_manager/bench/.build/pr3-priority-20261225`.
Its source and binaries are used unchanged. Low-load qualification output sits
beside the results, in folders ending in `-qualify`.

## Stages, in order

1. `adapter-session-2`: XPM against both adapters, 64 to 1518 B, same rules as 25 December.
2. `egress-inline`: tests the cause of the 192-256 B rate drop (below).
3. `modern-budget32`, `modern-budget0`: DPDK 24.11 AF_XDP PMD with and without busy polling.
4. `mlx5-1024`, `xdpsock-128`: reference entries that are dashes in the paper.
5. `onvm-pmd-1nf`: XPM against OpenNetVM on the repaired AF_XDP PMD, one NF, kernel -149.
6. `flash-native`: one-NF FLASH against one-NF XPM, kernel -149.
7. `adapter-session-3`: as stage 1.
8. `onvm-pmd-4nf`: as stage 5 with four NFs.

Start it with `launch_review3_queue.sh ~/xpm-r3 [STAGE...]`; naming stages
resumes part of the queue. It runs as the systemd unit `xpm-r3-queue` and needs
no login session. Do not update `~/xpm-r3/harness` while it runs.
The full queue started on 26 December at 22:16 and should take about 20 hours.
A failed stage is recorded and the next one starts, unless the host is not
clean. No point starts after 11:00 on 28 December. Root access ends at 13:47.

## The OpenNetVM manager crash

The first attempt at `adapter-session-2` stopped after five minutes. The
dedicated adapter's OpenNetVM manager crashed at 4.29 Mpps offered. The same
crash stopped one trial of the 19 December session. The cause is in DPDK 20.05,
which the adapters and the OpenNetVM baseline use: `af_xdp_rx_zc` returns -1
when the packet pool is empty, the burst count is unsigned, and OpenNetVM then
processes 65535 packets. Our driver patches do not touch that code, and XPM
does not use it.

`crash_retry.py` now repeats such a trial at the same rate and records it as
`runtime_failure`, as for a rejected shutdown. The stopped attempt is kept as
`e2-session-2.stopped-by-crash`. The full session runs again in the unit
`xpm-r3-queue2`, which starts when `xpm-r3-queue` ends. Do not stop the second
unit while the first runs, because its stop step restores the USB setting.
Report the number of crashes with the adapter results.

These files in `~/xpm-r3/harness` are newer than its checked-out commit:
`crash_retry.py`, `run_adapter_session.py`, `run_additional.py`,
`run_review3_queue.sh`, and `launch_review3_queue.sh`. They match commit
`5d020df5`.

## The generator hugepage failure

`adapter-session-3` stopped on 27 December at 06:35, at trial 258
(`adapter-fused`, 128 B common load). The generator reserves 2048 hugepages on
NUMA node 2 for each trial, and the file cache had filled that node. The trial
sent no traffic, so it says nothing about the system under test.
`crash_retry.py` now records such a trial as `invalid` and repeats it after
20 s. The unit `xpm-r3-queue3` resumes the session at that trial and keeps the
257 earlier ones. The session therefore has a gap of several hours between its
128 B common-load trials and its 1024 B trials. Report that gap.

## Matching XDP programs

The single-kind launchers never passed `-P`, so the XPM side of
`onvm-pmd-1nf`, `onvm-pmd-4nf` and `flash-native` ran the classifier
(`xdp_sock_prog`). The repaired PMD loads the default redirect program of
libbpf. In those stages both baselines confirm higher rates than XPM. That
compares two XDP programs as well as two systems. `run_same_program.py`
interleaves XPM with the redirect program, XPM with the classifier, and the
baseline, and it saves the program each one attached.

The unit `xpm-r3-queue4` runs from `~/xpm-r3b/harness`, a second clone at
`5ca61a9a`, after the other units end. It has its own `~/xpm-r3b/status.tsv`.
Its stages are:

1. `same-program-onvm-1nf`, `same-program-onvm-4nf`, `same-program-native-1nf`.
2. `adapter-session-4-no-inline`: all four systems at 64 and 128 B with
   `xdp_tx_mpwqe` off. No outcome was registered for this stage.

Report both programs, whatever the outcome.

Until these stages finish, Section 6.4 of the paper reports the three original
stages (Table 7) and says that XPM ran the classifier there.

## The rate drop at 192-256 B

mlx5 copies a transmit frame into the send descriptor when 128 or more
transmissions are outstanding and the frame holds at most 252 bytes (256 with
FCS). The registered outcomes are in
`reproduce/inputs/egress-inline-predictions.json`, committed before the runs.
The test switches the driver flag `xdp_tx_mpwqe` on the two DUT benchmark ports
between trials and restores it on exit.

Result (27 December): all six registered outcomes held. With the default flag,
192- and 256-byte frames are almost all copied at 3.0 Mpps offered, and XPM
delivers 2.13 and 1.56 Mpps. At 257 bytes, or with the flag off, nothing is
copied and XPM delivers 3.00 Mpps. Confirmed rates with the flag on and off:
2.89 and 3.67 Mpps at 128 bytes, 2.04 and 3.67 at 192, 1.41 and 3.31 at 256.
One of 180 trials was rejected by the generator checks, and none ran on a
stalled generator CPU. The data are in
`reproduce/inputs/egress-inline-trials.csv`, and the paper reports them in the
section on where packets are lost. The adapters were not measured with the flag
off, so no adapter comparison should use the flag-off rates.

## The modern PMD without busy polling

With `busy_budget=0`, the DPDK 24.11 AF_XDP PMD calls `poll()` with a 1 s
timeout when a port has no frames and its fill ring needs a wakeup
(`af_xdp_rx_zc` in `rte_eth_af_xdp.c`). In the two-port layout one worker
serves a busy port and an idle one, so it sleeps on the idle port. In the
qualification run, four of five 30 s trials at 100 kpps lost over 99.9% of
their packets with 0.05 active cores (`modern-macswap-budget0`). The stages
therefore use `modern_afxdp_loop`: one port that returns its frames, as in the
`xdpsock` and mlx5 references. Short 5 s trials do not reveal the stall.

## The USB suspend loop

The empty USB hub `usb3` on amma can loop in runtime suspend and take a whole
CPU. From about 11:06 on 26 December it held CPU 12, which hosts a generator
worker. `audit_generator_cpus.py` finds the affected trials:

- `xdpsock` at 128 B in `session-1-final` (28 of 29) and `session-1-targeted` (6 of 6);
- `testpmd_macswap` at 1024 B in `session-1-targeted` and `session-1-completion` (12 of 12);
- every `modern_afxdp_macswap` trial (82 of 82).

The adapter, one-NF, copy/transfer, and model campaigns were not affected. The
queue sets the hub's `power/control` to `on` and returns it to `auto` at the end.

## If amma goes down during the queue

amma stopped answering ping and SSH on 27 December. The last recorded contact was at
12:58, and it did not answer at 18:23. The cause is not known. A reboot ends the
queue units, and they do not start again. To continue:

1. Check the end of the previous boot's kernel log (`journalctl -k -b -1`).
2. Read both `status.tsv` files to find the stages that did not complete.
3. Update `~/xpm-r3b/harness` to this branch and run, as the normal user:
   `resume_review3_after_reboot.sh ~/xpm-r3b STAGE...`

One unit then runs all remaining stages. An adapter session keeps its recorded
trials. The trial that was running when the host stopped is recorded as
`invalid` with `host-interruption.json`, and it is measured again. An
unfinished `same-program-*` stage starts again, and its partial folder is kept
as `*.stopped-<time>`. Report the interruption with the results.

## When the queue ends

1. Run `audit_generator_cpus.py` on every result folder. Discard affected trials.
2. Check the settings against `host-before.txt`.
3. Export the results into `reproduce/inputs/` and regenerate the tables.
4. Update the adapter-session table, the reference table, the ONVM and FLASH
   comparisons, and the discussion of the 128-256 B drop. Report the outcome of
   every registered prediction, including any that fail.

## The scan, encrypt and monitor chain on the adapters

Not run yet. The code is on branch `xpm-adapter-real-chain` and has only passed
NIC-free Python tests. The `flow_monitor` part of the C code compiles with stub
headers on macOS and gives the expected counts. The DPDK host has not been
compiled yet.

`e5_adapter_dedicated` and `e5_adapter_fused` run the unmodified upstream
`payload_scan` and `aes_encrypt`, built from the stock OpenNetVM tree, and then
XPM's `flow_monitor` inside an adapter process. The fused adapter puts both
monitors in one process. It does not fuse them into `aes_encrypt`, because that
NF stays unmodified. Steps on amma:

1. Clone the branch to a new directory. Do not change the 25 December tree.
2. Give the clone its own copy of the stock build
   (`bench/.build/onvm_af_xdp`), because the build record is written there.
3. Run `bench/baselines/onvm_native_adapter/build.sh` as the normal user. It
   runs 13 checks without a NIC, including the `flow_monitor` records, and
   checks that both upstream NFs match the sources that XPM runs.
4. Run `reproduce/campaign/run_adapter_workload.py --qualify-only` as root,
   read `adapter-audit.json` and `e5-accounting.json` of each trial, and then
   run it without that option.

It should need three to four hours for the two sizes, estimated from the trial count. The encryptor limits this chain,
so similar rates for all systems are the likely outcome. Report the result in
Section 6.2 whatever it is.

## Follow-up tests of 29 December

`chain_new_experiments.sh` runs these stages. Predictions are registered in
`reproduce/inputs/` before the first trial, and every outcome is reported.

- `matched-crash` (`run_matched_crash.py`): the first ONVM NF ends by SIGTERM or
  SIGKILL on XPM, on the dedicated adapter with the stock manager, and on that
  adapter with `bench/baselines/onvm_supervisor`. The supervisor changes no
  OpenNetVM code. It waits for the NF's exit and sends the stop message that a
  killed NF cannot send.
- `local-irq` (`run_local_irq.py`): both ports' shared interrupt core on the
  NIC's NUMA node, for XPM and both adapters. Queued on 29
  December after it was agreed. Other interrupt layouts were in use before two
  host freezes, so agree on any new one first.
- `xpm-layout` (`run_xpm_layout.py`): added after `local-irq` showed both adapters
  ahead of XPM at 1518 B. It moves each XPM worker to the remote CPU in turn,
  picks one layout by a registered rule, and measures that layout against both
  adapters in new trials. Queued on 29 December after it was agreed.
  It stopped at 20:29 IST in the 64 B search, because 997 `p4_adapter_*` runtime
  folders of earlier adapter trials had filled `/run`. `runtime_cleanup.py` did
  not know that prefix; it now removes each folder after its trial. Part 1 and the
  1518 B comparison were complete and are kept.
- `xpm-layout-rest`: the same script with `--choice`, for 64 B from the start,
  1024 B, and 512 B in the layout chosen before. The cut-off 64 B search is
  exported but not used as a confirmed rate.
- `adapter-layout` (`run_adapter_layout.py`): the same search over five layouts for
  each adapter, because XPM had been given eight and the adapters one. Queued on
  29 December after it was agreed, to start when `xpm-layout-rest` ends.
  Complete at 23:13 IST. Both adapters keep the layout they had.
- `xpm-layout-rest` ended at 21:02 IST when the ONVM manager of the dedicated adapter
  faulted in the DPDK 20.05 AF_XDP driver. The repeat rule now also knows the
  message for a fault in the last second of a trial. `xpm-layout-sizes` measures
  the two sizes that were left, 1024 and 512 B.
- `best-layouts` (`run_best_layouts.py`): added work and real NFs for every system in
  the layout chosen for it. Agreed on for the night of 30 December. Complete at
  04:35 IST, all four predictions held. Copying nearly stopped in four of five cells.
- `copy-layout` (`run_copy_layout.py`): exploratory, planned after that result. At
  1518 B copying stops only in the best layout and only at 6.0 Mpps offered. In all
  14 stopped trials the export worker handles under 0.5 million packets, the last
  ONVM NF drops the rest, and the receive pool is empty. The reason is open.
- `slow-nf-layout` (`run_slow_nf_layout.py`): exploratory. Transfer does not stop in
  the same layout with 400 or 800 ns of added work. Complete at 04:53 IST.

The ONVM and adapter baselines leave the DUT ports promiscuous, because their
AF_XDP driver sets the flag and nothing cleared it. It was set from 28 December,
13:22 IST, on port 1 and 16:19 on port 0, and cleared on 30 December at 04:47.

## Last session, 30 December (`~/xpm-r20` on amma)

Three stages, on kernel 6.8.0-163, with predictions registered in `reproduce/inputs/` before the first trial:

| Stage | Question | Predictions |
|---|---|---|
| `crash-polling` | How much of XPM's shorter receive gap comes from polling intervals? The adapter gets a manager and forwarding NF with XPM's intervals (`bench/baselines/onvm_af_xdp/setup_fastpoll.sh`). | `crash-polling-predictions.json` |
| `packing-counts` | Does the driver model hold at packing counts that it was not fitted on (88, 112, 136 and 144 B)? Scored by `score_packing_counts.py`. | `packing-count-predictions.json` |
| `layout-session-2` | Do the best-layout results repeat in a second session? | `layout-session-2-predictions.json` |

A faster copy was checked in memory only (`reproduce/micro/copy_methods.c`, result in
`reproduce/inputs/december30-copy-methods.txt`). At 512 B and above, no alternative is more than 3% faster than
`memcpy`, and prefetching and non-temporal stores are slower. There is no hardware run for it.

`~/xpm-r20/autostart.sh` waits for the 12-hour sudo rule and starts the unit `xpm-r20-chain`, which qualifies
all three stages and runs those that pass. Progress is in `~/xpm-r20/chain.tsv` and `status.tsv`, results in
`~/xpm-r20/harness/bench/results/review3/`. To resume after a power cut, pass the missing names in `STAGES`.

Outcome on 30 December: `packing-counts` complete at 13:45 IST, `crash-polling` complete at 15:58 IST.
`layout-session-2` finished 1518 and 1024 B and ended at 15:37 IST in the confirmations at 512 B. The audit
compared the whole default route, and its metric went from 104 to 20100 with the same gateway and port:
NetworkManager adds 20000 while the Internet is unreachable. The audit now ignores the metric.

`layout-session-2-rest` (2 January) measures the two sizes that were left, 64 and 512 B. Rule, fixed before its
first trial: at 512 B the complete new search counts, and the interrupted one is exported but not used as a
confirmed rate. The registered outcomes of `layout-session-2-predictions.json` apply unchanged.

`classifier-layout` (2 January, `run_classifier_layout.py`): every searched layout used the redirect-only program,
which passes nothing to the kernel. This stage measures the inspecting program in XPM's best layout at 1518 and
64 B, in one session with the redirect program and both adapters. Predictions: `classifier-layout-predictions.json`.
Result: L1 and L2 held (4 and 4% below the redirect program, 2 and 4% above the better adapter in overload, at 1518 and
64 B). L3 failed: at 1518 B the inspecting program confirms 3.98 against 4.42 Mpps, after two of five trials at 4.42 lost
0.13 and 0.32%. L4 stays open: no rate passed at 64 B in three groups, down to 3.58 Mpps. By the registered rule, the paper
says that the lead of XPM needs the redirect-only program.
A stage writes about 3 GB. `MIN_FREE_GB=45` lowers the free-disk check for it, because `/home` was near the default.
