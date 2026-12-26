# Third review: PR #3 (`xpm-clean-release`) after the 24–26 Dec revision

**What was reviewed:** PR #3 at `c8fc314b` (26 Dec, 16:03 IST). That is 12 commits and 110 files after the last review (`9ddfae82`), including new hardware runs on 24, 25 and 26 Dec. The paper is 24 pages: a 20-page body, references, and appendices A–C.

**How it was checked:**
- I read the whole PDF and compared the old and new LaTeX.
- I recomputed the new tables from `reproduce/inputs/*.csv`.
- I compared the search brackets, attempts and packet counters with the raw campaign files on the testbed (read-only).
- I read the datapath and harness changes. `reproduce/smoke.sh` passes, and CI is green.
- I checked the format rules against the official SIGMETRICS 2027 call for papers.

---

## 1. Verdict

**Weak reject as it stands: 2.5 out of 5 (it was 2).** This is the biggest improvement so far, and the paper is now fixable before the deadline. Do not submit this PDF, though: one baseline column is measured wrongly, one headline range no longer reproduces, and the main comparison leaves out sessions that disagree with it.

If the must-fix list in section 3 is done, I expect a genuine borderline paper (3 to 3.5).

| Criterion | 20 Dec | 21 Dec | 26 Dec | Why it moved |
|---|---|---|---|---|
| Overall | 2 | 2 | **2.5** | Real new evidence, but new reporting problems |
| Novelty | 2.5 | 2.5 | **3** | The CNDP contrast is now clear, and the claim is narrower and defensible |
| Soundness | 2 | 2 | **2.5** | Fixed search and new runs, against M1–M4 below |
| Modelling | 1.5 | 1.5 | **2** | There is an IRQ stage and registered predictions, but the predictions fail |
| Presentation | 2.5 | 3 | **3.5** | Clearer and complete, apart from a broken reference |
| Artifact | 3 | 3 | **3.5** | Licences, tags, per-trial data and hashes added |

---

## 2. What got better (verified)

| Item | Evidence |
|---|---|
| **XPM's lead over the adapter is real in the new session** | Survey pass/fail brackets at 64 B: XPM 4.016/4.037 Mpps, fused adapter 3.725/3.745. At 1518 B: 4.083/4.104 against 3.784/3.893. The adapter was searched just as hard, so this is not a search artefact |
| **Recovery is fixed** | Median receive gap is 92.6 ms (range 50.8–103.5), down from 2.07 s. In 20 of 20 trials the frame audit balances. Recomputed from `revision-recovery.csv` |
| **The revised build is not slower** | On 24 Dec the old and new builds deliver the same rate at all five operating points. Redirect-only XPM passed 10 of 10 runs at 3.618 Mpps (64 B) and 10 of 10 at 3.675 Mpps (1518 B) |
| **The NEXT action works on hardware** | Five trials, 2,499,955 packets in order, clean audits. The extra fix (publish `chain_index` before the hand-off) is correct |
| **Transfer beats copy at 1518 B** | Brackets of 2.869/3.000 against 2.081/2.213 Mpps. This is a real 1.4–1.5× gain |
| **A raw AF_XDP reference exists** | `xdpsock` with no NFs confirms 3.758 Mpps. Four NFs across two runtimes run at the bare AF_XDP single-queue rate. **This is the best result in the paper, and it is under-used** |
| Related work, licences, tags, provenance, appendix | Done. The body is within the 20-page limit; references and appendix do not count |

---

## 3. Must fix before submission

### M1. The adapter comparison reports only the best session
The abstract and Table 3 say XPM beats both adapter layouts at all four sizes "in one session". There are four sets of measurements, and the paper mentions only the last:

| XPM redirect vs best adapter | 64 B | 128 B | 1024 B | 1518 B |
|---|---|---|---|---|
| 18 Dec (separate runs) | +5.5% | +36.8% | +5.6% | +6.4% |
| 19 Dec (interleaved) | **−51.3%** | **−4.9%** | **−4.2%** | +7.5% |
| 25 Dec (interleaved, in the paper) | +7.8% | +30.1% | +1.9% | +7.9% |

The 20 Dec fixed-rate replay was also in the last version and has been removed. Its runs that passed the loss limit, XPM against the fused adapter:
- 64 B: 4/5 against 3/5
- 128 B: 4/5 against 0/5
- 1024 B: 2/5 against 5/5
- 1518 B: 3/5 against 5/5

- **Why it matters:** the files for the earlier sessions are in the public artifact. A reviewer who finds them will call this cherry-picking, and that alone can sink the paper.
- **The good news:** the 19 Dec 64 B value (1.760) came from the old search, which trusted a single short trial. The 24 Dec runs passed 10 of 10 at 3.618 Mpps, so there is a legitimate reason to replace it.
- **Fix:** run two more sessions with the new search, report all of them with `cross_session_e2.py`, and say in one sentence why the 19 Dec search was replaced. Until then, do not write "at all four sizes" without the earlier results next to it.

### M2. The "Modern PMD I/O" column in Table 6 is a measurement error
- **The paper says:** the DPDK 24.11 AF_XDP driver confirms 0.098 Mpps at all four sizes.
- **What happened:** in a 5-second trial at 3 Mpps and 1024 B, the driver transmitted 5.01 million packets and the generator's port physically received 4.99 million. The collector counted only 1.08 million. **78% of the packets that came back were not counted.**
- **Second sign:** the same unchanged-MAC mode lost 100% of packets with the plain mlx5 driver at 100 kpps. The paper mentions this but still publishes the AF_XDP column.
- **Likely cause:** unchanged MAC addresses arriving on a second generator port do not reach the collector's queues (switch learning or flow steering). I have not proved which.
- **The MAC-swap column is weak too:** identical runs at 1.02 Mpps and 1518 B lost between 0% and 24%. Only one mode was tried (busy polling with a budget of 32, everything on one core), while `xdpsock` used a separate interrupt core.
- **Fix:** delete the I/O column. Re-run MAC-swap with `busy_budget=0` and the interrupt on CPU 23, as for the other systems. If it still cannot be confirmed, leave the modern PMD out and say so. A broken baseline is worse than a missing one.

### M3. The "1.04–1.06× stock ONVM" claim no longer reproduces
- §6.4 says single-NF XPM delivers **4.21 Mpps** at 64 B. The next paragraph says **3.234 Mpps** for the same chain. Nothing explains the difference.
- Appendix A shows why this is serious: on 24 Dec, **both** the old and new builds lost 20% of packets at 4.234 Mpps and delivered about 3.38.
- The 4.21 figure is from 14–15 Dec on kernel 6.8.0-138. The host has run 6.8.0-149 since 17 Dec. The FLASH and chain-length results are from before the change too.
- XPM's current 3.234 is *below* the 4.00 quoted for stock ONVM over AF_XDP.
- **Fix:** re-measure XPM-ONVM against ONVM over the repaired PMD in one session on the current kernel, and FLASH against native if time allows. Otherwise remove the ratio, and state the kernel next to every older number.

### M4. The IRQ model does not predict, and the size dip is unexplained
- **Accuracy:** mean error on the five registered predictions is **29.2%**, with a worst case of 90.3%. Guessing each XDP program's average archived rate gives **28.1%**. The model currently adds nothing over a constant.
- **Eight earlier predictions are not mentioned in the paper.** They were registered on 25 Dec at 11:20 IST and then replaced; only the README says so. Scored against the 25 Dec session, their mean error is 10.8% and the worst is 24.7%. They also predict 128 B to be the *fastest* redirect size, and it is the slowest. Report them.
- **There is a hole in the size curve that the paper never states plainly:**

| Frame | 64 B | 128 B | 192 B | 256 B | 384 B | 768 B |
|---|---|---|---|---|---|---|
| XPM (Mpps) | 3.94 | 3.08 | **2.01** | **1.41** (classifier) | 3.90 | 3.88 |

- **Fix:** run `xdpsock` at 128, 192, 256 and 384 B (about 30 minutes). If it dips too, the cause is the NIC or kernel, and that is a finding worth a paragraph. If it does not, XPM has a bug. Then either model the dip or limit the model's claim to sizes outside it.

### M5. The confirmation rule in the paper is not the one that was used
- **Undisclosed rule:** when 3 or 4 of 5 runs pass, the code repeats the group *at the same rate* and accepts a clean second group. §5 only describes backing off.
- **It affects 5 of 16 cells in Table 3, including the 64 B headline.** 3.935 Mpps passed 4 of 5, then 5 of 5. The published CSV holds only the passing group, although Figure 5 does show the failed run.
- **The 1518 B row used different rules:** a coarser 5% search, a 10% back-off and no repeat, in a separate block (19:22–20:17, against 11:19–16:00 for the other sizes). Under that rule the classifier dropped from 2.916 (4 of 5 passed) to 2.624 without a repeat.
- **It was applied to both systems,** so it does not create XPM's lead. It just has to be disclosed.
- **Fix:** describe the rule, give pass counts (for example "9 of 10"), and publish the failed trials.
- Also remove the "widest 95% bootstrap interval is 0.0024 Mpps" sentence. It measures loss at one fixed rate, and reads as if PDR were known to 0.06%.

### M6. The abstract hides the cost
- The last version said the fused adapter uses fewer CPU cycles. That sentence is gone. At 1518 B and equal load, XPM uses **21.4 thousand cycles per packet against 11.4 thousand (1.9×)**.
- Stock ONVM on its normal mlx5 driver is **2.1× faster** (6.891 against 3.234 Mpps). This is only in §6.4.
- **Fix:** put the cycle cost back in the abstract, and name the kernel-bypass gap in the introduction as the price of keeping the NIC under Linux.

### M7. The copy-versus-transfer test uses the slower XDP program without saying so
Table 1 was measured with the classifier, the harness default. That is why transfer stops at 2.94 Mpps in Table 1 while redirect-only XPM reaches 3.94 in Table 3, and why 64, 128 and 512 B all look the same. The abstract puts 4.001 and 2.811 Mpps for the same 1518 B frame two sentences apart. **Fix:** state the program in Table 1 and the abstract, or re-run with redirect-only.

### M8. Broken reference
Page 13 prints "**Table ??**". `eval-real-comparison.tex:69` uses `tab:copy-pdr`; the label is `tab:copy`.

---

## 4. Should fix

1. **`xdpsock` at 128 B is listed as 1.200 Mpps,** but its survey passed at 3.301 Mpps with zero loss. The confirmations were rejected by the collector. Show a dash or re-run.
2. **XPM with four NFs (4.001) appears faster than bare `xdpsock` (3.758) at 1518 B.** The reference's search was coarse: its true limit is between 3.835 and 4.290. Refine it, or a reviewer will question both numbers.
3. **Host stability.** The paper reports two freezes. The boot log shows five restarts since 17 Dec with no clean shutdown recorded. The abstract's 5.451 Mpps also uses split IRQs, the kind of layout that preceded a freeze. I would drop it from the abstract.
4. **The PR description is out of date.** It still says the adapter qualification and the NEXT test are open. The README evidence row for the adapter table still points to the 19–20 Dec campaign as well.
5. **Anonymity.** The repository is public and contains the manuscript, and `.gitmodules` names a personal account. Use the anonymised artifact, and do not link this repository.
6. **Layout.** The first line of §6.4 runs into the margin. Figure 5's legend uses code names (`xpm-redirect`). Figure 8 spends a third of a page on five points.
7. **Submission rules.** The winter cycle requires a **senior co-author nominated as a reviewer** (Assistant Professor level or above, with at least two papers in a related venue), or the paper is rejected. Papers with no senior co-author are exempt. A reproducibility declaration is also required at submission.

---

## 5. Weaknesses that will remain

- **One host, one NIC family, one queue.** Every result sits near the same 3.8–4.3 Mpps single-queue limit.
- **DPDK 20.05** for the main adapter baseline.
- **Forwarding NFs dominate.** In the realistic scan, encrypt and monitor chain, transfer and copy have equal capacity, because AES is the bottleneck.
- **Modest novelty.** The defensible claim is a capability: unmodified-source ONVM NFs and native AF_XDP functions sharing one frame, with an audit across both.

---

## 6. How to make it stronger

**Change the headline.** From "XPM is faster than the adapter" to: *"XPM runs four NFs across two runtimes at the rate of bare AF_XDP forwarding, with no payload copies, and recovers from an NF crash in about 0.1 s."* The data already supports most of this, it does not depend on a 2–8% lead, and none of the baselines offers it.

| When (IST) | Work | Hardware time |
|---|---|---|
| 26–27 Dec | Text fixes: M5, M6, M7, M8, drop the I/O column (M2), items 4–6 above | none |
| 27–29 Dec | Two more adapter sessions, all four sizes, one search rule (M1) | about 11–12 h |
| 28–29 Dec | `xdpsock` at 128, 192, 256 and 384 B, plus a finer limit at 64 and 1518 B (M4) | about 1 h |
| 28–29 Dec | Modern PMD, MAC-swap, `busy_budget=0` (M2) | about 1 h |
| 29–30 Dec | XPM-ONVM vs ONVM over AF_XDP on the current kernel; FLASH vs native if time allows (M3) | about 3–4 h |
| 30 Dec–2 Jan | Refit or narrow the model; report all 13 predictions (M4) | none |
| 3–4 Jan | Freeze the abstract, name the senior co-author reviewer | none |
| **5 Jan, 17:29** | **Abstract deadline** (4 Jan, 23:59 AoE) | |
| **12 Jan, 17:29** | **Paper deadline** (11 Jan, 23:59 AoE) | |

Hardware times are based on how long the same campaigns took on 25–26 Dec. If only one thing can be run, run the two extra adapter sessions.
