# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer: systems and networking. Paper commit eabc3bb4. Rubric 1.0. Confidence 4 of 5.
I did not write or edit any part of this paper. I saw no earlier review or score.
I read the full PDF with appendices, recomputed numbers from `data/`, and checked prior work and DOIs on the web.

## 1. Summary

XPM is a user-space manager that owns one AF_XDP socket per port and gives each UMEM frame a permanent DPDK mbuf, so rebuilt OpenNetVM (ONVM) secondary processes and in-process native functions can pass the same frame without copying payload.
On one host with ConnectX-6 Dx ports, four trivial forwarders reach 3.75-4.00 Mpps at 64, 1024 and 1518 B on one queue per port, at 1.9x the cycles per packet of an adapter that runs the native functions over ONVM mbufs.
The paper also reports an NF crash-recovery protocol, a utilisation-law model that works for imposed NF load but not across frame sizes, and a well-executed diagnosis of an mlx5 transmit copy path.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.0 | The motivating chain (scan, encrypt, monitor; section 1) gains nothing: copy and transfer both confirm 16.15 kpps at 1518 B, and 664.00 against 660.53 kpps at 64 B (Table 5). Host TCP falls from about 16.5 Gb/s to 0.18-42 Mb/s under load (Table 13). The "NIC must stay on its Linux driver" premise does not exclude the mlx5 PMD on this NIC. |
| C2 Novelty | 2.5 | The paper concedes shared UMEM, per-frame headers and home-pool return to CNDP (sections 1, 8). Pinned mbufs are a DPDK API (section 3.1). The authors' own adapters already run the mixed chain without copying, the fused one at about half the cycles (Table 3). The cross-runtime recovery protocol and the driver-copy finding are new. |
| C3 Design and correctness | 3.5 | Clear states, invariants, guard and fault model (sections 3.2-3.4). 20 of 20 live fail-stop trials balance; I confirmed zero unaccounted and zero overcounted frames. The fixture reports 5,000 attempts without failure. Live tests run only at 64 B and 0.5-1.0 Mpps, and native NF crashes are not discussed. |
| C4 Evaluation soundness | 2.0 | Several headline claims rest on unmatched, unstable or selectively reported results (weaknesses 1-6). |
| C5 Modelling and insight | 3.0 | The driver-copy cause is confirmed by a registered intervention (Table 9). H3 predicts the imposed-load knee within 3.1%. The capacity bound is off by 1.6-7.5x, and the IRQ model does not beat a constant (29.2% against 28.1%, and 10.8% against 9.0%). |
| C6 Presentation | 2.5 | Precise prose and good figures 1-4. The message is buried under six or more dated campaigns, and the same configuration appears with several values (weakness 6). |
| C7 Reproducibility and integrity | 2.5 | Unusually candid about many negative results, and the tables I checked regenerate. But the data package contains a baseline rerun that the paper says was not done, and it goes against XPM (weakness 3). The artifact is "planned", with no host named. |

Weighted total 2.5 before caps (2.475 unrounded).

## 3. Caps

- **K3 applies (2.5).** The abstract says the driver copy path "lowers this to 3.08 Mpps" at 128 B and gives no other affected size. The paper's own Table 9 confirms 2.04 Mpps at 192 B and 1.41 Mpps at 256 B with the default driver, which is 52% and 36% of the 64 B rate. A reader will take 3.08 as the worst case. Two further omissions support the cap:
  - The 39-53% copying gain is the best of five sizes. It uses the slower classifier program and is zero in the realistic chain.
  - The 6-8% adapter lead omits the 20 December replay at 1518 B, where the adapter passed 5 of 5 trials at XPM's earlier rate and XPM passed 3 of 5.
- **K4 applies (2.5).** The strongest mixed-chain baseline is the same ONVM adapter over ONVM's native mlx5 PMD. It is absent, and the paper does not say so. See weakness 1.
- **K5 applies (3.0).** C1 and C4 are both 2.0.
- **K2 considered, not applied.** The inaccurate baseline statement (weakness 3) contradicts section 6.4, not a claim in the abstract.
- **K1 not applied.** I found no fabricated number and no invented reference.

**Total: 2.5, weak reject.**

## 4. Recomputed numbers

| Claim | Recomputed from data | Result |
|---|---|---|
| 3.75-4.00 Mpps at 64/1024/1518 B | 3.935 / 3.754 / 4.001 | Agrees |
| 6-8% over the faster adapter at 1518 B | +6.2%, +7.5%, +7.9% | Agrees for the three sessions; the replay disagrees |
| 39-53% over copying at 1518 B | 1.389x, 1.531x | Agrees, but 53% is inflated by the search rule (weakness 4) |
| 1.9x cycles of the fused adapter | 21,378 / 11,363 = 1.88x | Agrees |
| Kernel-bypass ONVM 2.1x at 64 B | 6.891 / 3.234 = 2.13x | Agrees |
| Median receive gap 92.6 ms over 20 trials | 92.6 ms, range 50.8-103.5 | Agrees |
| 13 of 56 runs above 0.1% loss, ratio 1.01-1.17 | 13 of 56, 1.010-1.167 | Agrees |
| IRQ model error 29.2% against constant 28.1% | 29.2%, 28.1% | Agrees |
| "We did not repeat the repaired-PMD baseline" (6.4) | `review3-reference-trials.csv` holds that repeat | **Contradicted** |

## 5. Strengths

1. **The mlx5 copy-path diagnosis (section 6.6, Table 9).** Six outcomes were registered, one flag was changed, and all six held. The 256 against 257 B contrast is convincing, and xdpsock enters the same state. AF_XDP users on this NIC should know this.
2. **Careful ownership and recovery design (sections 3.2-3.4).** Owner tags, burst publication, a grace period and parking are thought through, including the race in the older drop path.
3. **Honest limits in the body.** The paper reports the unfavourable replay, the 1.9x cycle cost, the failed IRQ predictions and two host freezes, and it declines to claim a general win over the fused adapter.
4. **Loss localisation.** The match between `rx_out_of_buffer` and missing sequence numbers is clean in the first data set.

## 6. Weaknesses, most important first

**1. The motivation does not hold on the evaluated NIC, and the strongest baseline is missing (sections 1, 2, 6.4).**
The paper requires the NIC to stay bound to its Linux driver, and presents the 2.1x gap as the "trade-off for leaving the NIC bound to its Linux driver". The mlx5 PMD is bifurcated. The [DPDK 20.05 mlx5 guide](https://doc.dpdk.org/guides-20.05/nics/mlx5.html), for the release used here, says the kernel modules must remain loaded and bound, and that kernel interfaces remain functional. It also lists flow isolated mode, which lets the application take only chosen flows. So on this testbed stock ONVM already keeps the Linux driver, can leave selected traffic to the host, and is 2.1x faster.
The natural competitor is therefore the paper's own fused or dedicated adapter, run over the mlx5 PMD. The paper has both pieces and never combines them or explains why. XPM may still matter on NICs without a bifurcated driver, or where XDP programmability is required, but the paper neither argues nor tests this.

**2. The motivating scenario shows no benefit (section 6.3, Tables 5, 6, 13).**
In the scan, encrypt and monitor chain, transfer equals copying in capacity at 1518 B and is 0.5% lower at 64 B. Cycles differ by at most 0.3%. The encryptor limits 1518 B traffic to 21.53 kpps offered, about 0.26 Gb/s, so the handoff is irrelevant. In this chain loss occurs at the encryptor's ring, not at the NIC, which also limits the abstract's "most observed loss occurs at the NIC receive queue" to trivial forwarders.
The second half of the scenario, a host that still serves its own traffic, is tested only in overload, where TCP collapses by more than 99.6% on either queue.

**3. The data package contradicts a statement in section 6.4, against XPM.**
The paper says "We did not repeat the repaired-PMD baseline on that kernel", and leaves in place a 14-15 December result where XPM is 1.03-1.06x the baseline. `review3-reference-trials.csv` contains the repeat (stages `onvm-pmd-1nf`, `onvm-pmd-4nf`), with five of five trials passing at every rate below:

| Chain | ONVM over repaired AF_XDP PMD | XPM | Baseline lead |
|---|---|---|---|
| 1 NF, 64 B | 3.858 | 3.234 | 19% |
| 1 NF, 1024 B | 4.410 | 3.234 | 36% |
| 4 NFs, 64 B | 4.042 | 3.234 | 25% |
| 4 NFs, 1024 B | 4.287 | 3.062 | 40% |

The same file shows FLASH ahead of native XPM by 11% at 64 B (4.180 against 3.751) and 14% at 1024 B (4.287 against 3.752). The paper reports only 4.05 against 3.96 at 64 B.
Tables 7 and 9 use other rows of this file, so the authors had at least part of it when they built this PDF. The unfavourable rows may have arrived later; the file has no dates or kernel versions, so I cannot tell. Either way, the submission must report them. They change the conclusion for single-kind chains from "no ranking" to "XPM is slower".

**4. The headline margins are close to the noise of the search procedure (sections 5, 6.1, 6.2).**
- On 25 December the XPM classifier chain at 1518 B confirms 2.624 Mpps in Table 3 and 2.811 Mpps in Table 1. That 7% gap on one day, apparently for one configuration, equals the claimed 6-8% lead over the adapter.
- The 53% copying gain depends on one trial. Copying passed four of five trials at 2.040 Mpps and lost 0.88% in the fifth, so the rule dropped the rate by 10% to 1.836. Against 2.040 the gain is 38%, the same as the first session.
- At 128 B, redirect XPM confirms 3.08 in Table 3 and 2.89 in Table 9 with the same default driver. The abstract quotes the higher value.
- Rechecks at 1518 B point both ways. The 20 December replay favours the adapter. `benchmark-update-values.csv` also holds a recheck that XPM passed five times and the adapter none, which the paper does not report.
- Every "sustained" value is one session of five 30 s runs. Within-session ranges are far smaller than between-session changes and hide them.

**5. The IRQ-separation claim depends on an unusually low control (section 6.6, abstract).**
The split layout is reported to raise the rate at all three sizes: 2.320 to 4.260 at 64 B, 2.943 to 3.072 at 128 B, and 2.943 to 3.572 at 1024 B. The shared layout reaches 3.94, 3.08 and 3.75 Mpps in Table 3. Against those values the split layout gains 8% at 64 B, nothing at 128 B, and loses 5% at 1024 B. The section does not name the XDP program, which could explain part of this. The 128 B gain (4%) is well inside the 2.19-3.20 Mpps range the paper reports for that size. One session cannot support this abstract claim.
The IRQ core (CPU 23) also sits on NUMA node 2 while the chain runs on node 3 (section 5). Since interrupt service is the claimed bottleneck, the placement of that core should be a studied variable and not a fixed handicap for every AF_XDP result.

**6. Numbers for one configuration disagree across sections without explanation.**
- One native NF at 64 B on eight CPUs: 3.96 Mpps in section 6.4, 4.67 in section 6.5, and 3.75 in the data. The 3.96 looks like the remote-node curve of Figure 6, but section 6.4 does not say so. If that is right, FLASH was compared with XPM under a different placement.
- One ONVM NF: 4.21 Mpps, then 3.234. The paper admits it does not know why a 23% loss appeared. This is unresolved for the authors' own system.
- On 25 December four mixed NFs reach 3.94 Mpps while one ONVM NF reaches 3.234. More work gives a higher rate. The paper does not comment, and the 2.1x comparison uses the slower one.
- Redirect XPM at 64 B ranges from 1.76 to 3.94 Mpps.

**7. The "comparable to a one-port AF_XDP forwarder" claim is unmatched (section 6.4, Table 7).**
xdpsock uses one polling core; XPM uses eight, plus the interrupt core. xdpsock receives and transmits on one port; XPM uses two ports and two queues, so "on one queue" in the abstract is inaccurate. Campaigns differ, and xdpsock was searched so coarsely that three sizes share one grid value (3.758). Table 7 gives no CPU cost. The body states most of this; the abstract states none of it.

**8. The DPDK 24.11 PMD reference is not credible as it stands (Table 7).**
It delivers 0.51-1.08 Mpps and has no passing rate at 1024 B, while the authors' patched 20.05 PMD delivers about 4 Mpps under ONVM on the same hardware. This suggests a configuration or driver problem. The paper says the cause is unknown. It should be fixed or removed.

**9. Novelty is thin after subtraction (sections 1, 6.2, 8).**
The adapters show that a mixed chain needs no new manager: native callbacks over ONVM mbufs give the capability without copying, and the fused layout does so at about half the cycles. What remains is direct control of the rings, a separate native interface, and frame recovery. Recovery is the most original part, yet it gets half a page of evaluation, no baseline (what happens when an adapter NF or a stock ONVM NF dies?), and no test near capacity.
"Unmodified source" also needs its limits in the abstract: single segment, reference count one, no retained clones, no direct frees, no shared lookup tables, one crossing per packet. Four example NFs are shown to qualify.

**10. FLASH is described incorrectly (sections 2, 8).**
The paper says FLASH uses "in-process rings". Its [public repository](https://github.com/networkedsystemsIITB/flash) describes a modified kernel that redirects packets between sockets of separate NFs, and says zero-copy chaining does not work on a standard kernel. That is a real advantage for XPM that the paper misses. The paper also never tests a FLASH chain, only a single forwarder, and should say why.

**11. Scale.** One host, one NIC family, one queue per port, at most 4 Mpps on 100 GbE. No multi-queue result is given, though this is how AF_XDP is normally scaled. Mixed packet sizes are not tested, which matters because 129-256 B frames trigger the collapse.

## 7. Desk checks

| Check | Result |
|---|---|
| D1 length | Pass. Technical content ends on page 20. Appendices are allowed by the CFP |
| D2 anonymity | Pass for the PDF text. I did not inspect an artifact |
| D3 AI disclosure | Pass (section 5) |
| D4 references | **Fail, minor.** All 15 DOIs I checked resolve to the cited works. The FLASH sentence in section 8 is not supported by its source |
| D5 release declaration | **Fail.** The contents are listed, but not where they will be hosted |
| D6 reviewer nomination | Cannot be checked from the materials |
| D7 registration by 4 January AoE | Cannot be checked from the materials |

## 8. Questions for the authors

1. Why is the mixed chain not evaluated with your adapter over the mlx5 PMD, using flow isolation to leave selected traffic to Linux? What does XPM offer in that comparison?
2. When were the `onvm-pmd-*` and `flash-native` rows collected, on which kernel, and why does section 6.4 say the baseline was not repeated?
3. Which XDP program was used in the IRQ intervention and in the one-NF comparisons? Why is the shared 64 B control 2.32 Mpps when the same layout gives 3.0-3.9 elsewhere?
4. Why does one ONVM NF run slower than four mixed NFs on 25 December?
5. Under which placement was the 3.96 Mpps native result taken, and did FLASH use the same one?
6. What happens to the chain, and to other NFs, when a native in-process NF crashes? What is the recovery gap at 90% of capacity?
7. How does host TCP behave when XPM runs below its loss limit, for example at 50% and 80% of PDR?

## 9. Fixes most likely to raise the score

1. **Add the mixed adapter over the mlx5 PMD and rewrite the motivation around what a bifurcated driver cannot do.** Test a NIC without one if possible. This decides C1 and removes K4.
2. **Rewrite three abstract claims:** give the 192 and 256 B rates (or a mixed-size result), state that the realistic chain shows no gain from zero copy, and qualify the adapter lead with the replay. This removes K3 at no experimental cost.
3. **Report the repeated ONVM and FLASH baselines** and correct section 6.4. This is required for integrity.
4. **Use one search procedure and at least three interleaved sessions** for every abstract number, with between-session uncertainty. Repeat the IRQ intervention with the redirect program.
5. **Lead with recovery and the driver-copy finding.** Compare crash behaviour with stock ONVM and the adapter near capacity. These are the parts prior work does not have.
6. **Add a heavy-traffic workload where the handoff matters,** with NFs light enough that the crossing is visible, and host traffic measured at non-overload rates.
