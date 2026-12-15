# Self-review of the SIGMETRICS draft, 15 December 2026

Method: the end-of-paper question list of the Research-Paper-Writing-Skills
`paper-review.md`, answered with evidence from the draft and marked `pass`,
`revised` (fixed today) or `open` (would need a new experiment; stated as a
limitation instead). The critical rule applied throughout: every claim must be
technically correct and supported by a measurement in the paper.

Inputs: an independent skeptical review (20 items) and a copy-edit pass
(15 items), both acted on today (commits 738a4dc, 982da3e, 0e7d4eb).

## 1. Contribution

| Question | Verdict | Evidence / change |
|---|---|---|
| New knowledge for readers | pass | One UMEM under two NF representations with ownership transfer across processes (§3); a transmit flaw in DPDK 20.05's AF_XDP PMD (§7.3); busy-polling demand falls with load, so low-load demands mispredict capacity by 1.6-7.5x (§7.6); two testbed effects that silently invalidate AF_XDP measurements (§6). |
| Meaningful failure case | pass | Mixed DPDK/AF_XDP chains on kernel-owned NICs today copy or detour through KNI (§1, §2). |
| Non-obvious idea | revised | Intro now states what is new against the AF_XDP PMD (private mempool), FLASH (no DPDK NFs) and ONVM (owns the NIC); §8 "Scope of the novelty". |
| Insightful rather than predictable gain | pass | 9.1x rate and 31x lower median latency over the KNI detour, with the CPU cost reported (§7.1); copy is 3% faster at 64 B and transfer 1.48x faster at 1024 B (§7.1). |
| Clear novelty type | pass | System design plus measurement findings. |

## 2. Writing clarity

| Question | Verdict | Evidence / change |
|---|---|---|
| Reproducible from the paper | pass | Testbed, placement, search, audits and baseline adaptations in §6; artifacts promised in §10. Testbed description corrected today (two EPYC 7302 sockets, SMT off, CPU 23's node). |
| Detail for each module | pass | Ownership states (Fig. 2), epoch grace period, owner tags and sweep (§3.4), library change disclosed (§5). |
| Motivation of each module | pass | Each design subsection opens with the hazard it removes. |
| Consistent terms | revised | "KNI detour" everywhere (text, tables, legends); "XPM" in all legends; one-NF native chain described the same way in §5, §7.2, §7.4. |
| One message per paragraph | revised | Long intro paragraph split; background paragraphs merged. |

## 3. Experimental strength

| Question | Verdict | Evidence / change |
|---|---|---|
| Meaningful margins | pass | Mixed chain vs KNI detour: 7.9-9.2x across sizes. Reference comparisons are on par by design: native within 2-4% of single-NF FLASH, ONVM side 1.04-1.06x over the fixed PMD. |
| Competitive absolute numbers | pass, with limit | One queue tops out near 4 Mpps; stock ONVM with kernel bypass reaches 7.11 Mpps and is reported in §8. |
| Consistent across settings | pass | Four frame sizes, 1-4 NF chains, two placements (§7.4). |
| Strengths and failures reported | pass | Light-load CPU cost (51% more cycles than KNI, 2.56x FLASH), copy faster at 64 B, model rejected at low-load demands, one 32-frame leak before the recovery fix. |

## 4. Evaluation completeness

| Question | Verdict | Evidence / change |
|---|---|---|
| Ablations of key choices | pass | Transfer vs copy on one build (same binaries verified by hash); zero copy vs the earlier copying build; NUMA layouts; with/without the epoch wait. |
| Fair baselines | revised | KNI configuration disclosed (mlx5 ingress, one polling core, default rte_kni, untuned) and its cap called unexplained; FLASH vanilla only; stock ONVM measured with the PMD as shipped and fixed in one session. |
| Standard metrics | pass | RFC 2544-style PDR at <=0.1% loss, p50/p99 RTT, cycles and cache misses per delivered packet. |
| Challenging scenarios | open | Rates use forwarding NFs; payload-scan and AES NFs were checked for correctness only (§3.2). Stated in §8. |
| Protocols documented | pass | Five 30 s confirmation runs, min-max ranges, per-run audits, pre-registered model predictions. |

## 5. Method soundness

| Question | Verdict | Evidence / change |
|---|---|---|
| Realistic setting | pass, with limit | Kernel-owned NICs, stock kernel; one queue per port and <=1,024 B stated as scope. |
| Hidden defects | revised | NF killed mid-burst could leak up to 32 frames: fixed with owner tags and a sweep, re-measured (20/20 clean). §6 says which build each result uses. Throughput re-checked on the recovery build: the eight ONVM-chain cases changed by −0.6% to +2.6% and the crossing at 64/1024 B by −0.6% to +1.0% (`analysis/recovery_regression.py`). |
| Robust without retuning | pass | Same ring sizes and placement across all systems. |
| Benefit vs complexity | pass | NF library change is one metadata byte; NFs are source-compatible. |
| Could net benefit be negative? | open | At light load busy polling costs more CPU than KNI; said in §7.1, §8 and the conclusion. Kernel traffic alongside a loaded chain is not measured (§8). |

## Open items (not fixable before submission without new experiments)

- Multi-queue scaling; kernel services' performance while a chain runs.
- FLASH's own chaining (needs FLASH's kernel change; out of scope by decision).
- A CPU-saving claim against FLASH or KNI: not made.
