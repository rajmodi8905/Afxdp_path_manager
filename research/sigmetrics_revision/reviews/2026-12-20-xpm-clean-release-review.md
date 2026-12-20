# Review: the XPM SIGMETRICS 2027 paper and PR #3 (`xpm-clean-release`)

**What was reviewed:** PR rajmodi8905/Afxdp_path_manager#3 at commit `c4a92111` (20 Dec 2026, 16:56 IST).
- **The paper:** `paper/XPM-SIGMETRICS2027-benchmark-update.pdf` (19 pages; references start on page 18) and its LaTeX source.
- **The code:** the C datapath, the harness, the reproduction scripts and the docs.
- **Where the numbers come from:** every number below was read from `paper/generated/*.tex` or
  `reproduce/inputs/benchmark-update-values.csv` in that commit. Those two sources agree on all 199 values.

**How it was reviewed:** as a strict SIGMETRICS 2027 programme-committee member would.
- I read the paper and checked its claims against the data in the branch.
- Three reviewers ran in parallel, one each on the C code, the artifact and related work (web-verified).
- I checked the most serious code finding (W8, the NEXT bug) by hand.

---

## 1. Verdict

| Criterion | Score (1–5) | Reason, in one line |
|---|---|---|
| Overall | **2: reject in current form** | A working system, but no clear thesis, and the key results aren't stable from session to session |
| Novelty | 2.5 | The new part is narrow, and the paper doesn't state it. CNDP and the DPDK AF_XDP PMD cover most of the mechanisms, and the paper cites neither |
| Soundness of the evaluation | 2 | The same configuration gives rates up to 2× apart in different sessions; the baselines are old or mismatched |
| Modelling (needed for the Systems track) | 1.5 | Fits one induced bottleneck after calibration; doesn't explain the system's real limit |
| Presentation | 2.5 | Honest but dense and hedged; reads like a lab report; little data shown as figures |
| Artifact | 3 | "Functional": CI is green and the offline tests pass. Not "Reproduced": the raw data behind the new results isn't published |

**Reviewer confidence:** high on the evaluation and the artifact; medium on novelty.

**Chance of acceptance as submitted:** low.

**What the PC would likely say:** "a careful engineering effort whose main question, whether this design is better than the obvious alternative, the paper answers with 'it depends on frame size and session'. The capacity model is textbook and does not explain the system's measured limit."

**Strengths a fair reviewer would credit:**
- Real ownership machinery, carefully built: home pools, a refill-debt bound, an RCU-style grace period, owner tags, and a frame audit at shutdown.
- Very careful validation: sequence numbers, NIC counters, ownership counters, and checks that NIC settings were restored.
- Honest reporting: losses are disclosed, unfavourable rows are kept, and predictions were registered before the held-out test.
- Loss is localised to the NIC's receive queue (the ingress `rx_out_of_buffer` counter).
- The recovery outage is broken down into its parts.
- Generative-AI use is disclosed.
- The datapath has no critical bug in the evaluated configuration: no frame leaks, double returns or returns to the wrong pool.

---

## 2. Major weaknesses

### W1. There is no clear thesis or reason to adopt the design
- **The abstract's main comparison has no conclusion:** against zero-copy ONVM adapters, XPM's throughput "depends on frame size and measurement session".
- **The simpler competitor wins most of the head-to-head:** in Table 4, the fused adapter beats redirect-only XPM at 64, 128 and 1024 B.
- **XPM is less CPU-efficient:** at 1518 B and a common load it needs 19.6 thousand cycles per packet, against 10.5 thousand for the fused adapter.
- **The functional advantages are claimed but never shown:** native NFs keep their interface, ONVM keeps its process boundary, and the manager controls the XDP policy. No experiment shows something the adapter can't do. The paper also cites DPDK 25.11's custom XDP programs, which undercuts the policy-control argument.
- **Contribution 3 promises "a measurement study of the architectural alternatives"** but delivers mixed results with no takeaway.

### W2. The same setup gives very different rates in different sessions, which undermines every comparison
The same nominal configuration gives very different results in different sessions:

| Configuration | Values reported in the paper or its data | Spread |
|---|---|---|
| O2A mixed chain, 64 B | 3.65 (KNI section), 2.930 (classifier, Table 4), 2.805 (transfer, Table 2), 2.320 (shared IRQ, Table 6), 1.760 (redirect, Table 4) | up to 2.1× |
| O2A mixed chain, 1518 B | 3.69 (deployment section, which supplies the abstract's 45.42 Gb/s), 2.902 (Table 2), 2.867 (Table 4) | 1.29× |
| One native NF, 64 B, 8 NIC-local CPUs | 4.67 (`matched` campaign) vs 3.96 (`chains` campaign) | 1.18× |
| Four ONVM NFs, 1024 B | 4.19 (`matched`) vs 2.93 (`chains`) | 1.43× |
| Control at 128 B and 3.20 Mpps, IRQ on CPU 23 (Table 6) | 0.002% loss vs 5.320% loss | 2,600× |

**Table 4 is contradicted by the paper's own recheck.** It reports 1.760 Mpps for XPM at 64 B. The next paragraph says XPM passed all five runs at 3.618 Mpps.

**The cause is in the harness.** `bench/review/ndrpdr.py` `search()` bisects using one short run per rate.
- One chance failure becomes a permanent upper limit for that search, and the result can't climb back.
- `confirm()` then backs off 5% after each failed group, and 25% after 11 failures.
- On a system whose losses are noisy, this can understate capacity by about half.

**The paper reports the wrong kind of spread.** It gives within-session min–max as "repeatability", but the session effect is much larger, so those ranges don't support inference.

**The headline numbers look selected:**
- The abstract's 45.42 Gb/s is the best of three sessions.
- Table 1's 1.48× copy result comes from an older campaign, not the current one.

### W3. Most framework comparisons measure a shared limit, not the frameworks
- **Almost everything lands at the same rate:** 39 of the 48 single-kind rates (chain length 1–4, 64 or 1024 B, XPM native, XPM-ONVM, stock ONVM) fall between 3.8 and 4.3 Mpps. That points to one single-queue limit in the kernel or the testbed.
- **The gaps reported are smaller than the noise:** the 1.04–1.06× lead over stock ONVM is smaller than the session spread in W2.
- **Absolute performance is low and has no reference point:** at 100 GbE, 64 B traffic runs at about 2.5% of line rate and 1518 B at about 45%. There is no hardware ceiling to compare against, such as DPDK `testpmd` on the bifurcated mlx5 driver or `xdpsock` l2fwd on the same cores.

### W4. The baselines are dated, unmatched or straw men
- **KNI is presented first:** 9.1× faster than KNI. KNI was removed from DPDK in 23.11.
- **The latency comparison isn't like for like:** it is called a "comparable offered load", but XPM is at 10% of its PDR while KNI is at 90% of its own. That explains 29 µs vs 913 µs.
- **The ONVM baselines are old and were modified by the authors:** they use DPDK 20.05 with a PMD the authors repaired. Modern PMDs have `shared_umem` (20.11), `busy_budget` (21.05) and custom XDP programs, and a strict reviewer will call the 20.05 baseline a straw man. The repairs aren't fully disclosed: page alignment, checksum masking, and TX before wakeup.
- **The FLASH comparison is unmatched:**
  - It sets XPM with two NFs (3.95 Mpps, 5.0 core-equivalents) against FLASH with one NF (4.05 Mpps, 2.0 core-equivalents).
  - The matched one-NF number exists in the same campaign: 3.96 vs 4.05, at 2.0 cores each.
  - The paper doesn't say whether "vanilla FLASH" means copy mode on a stock kernel or zero-copy on the FLASH kernel.

### W5. Zero-copy brings little end-to-end benefit, and some size effects are unexplained
- **Copy beats transfer at 64 B** (2.970 vs 2.805), and the two tie at 256 B.
- **CPU cycles per packet change by less than 1%** at every size.
- **In the real workload (scan, AES, monitor) copy equals transfer,** because the AES NF is the bottleneck.
- **The only solid benefit is fewer cache misses** (about 48% fewer) and lower p99 latency at 1024 B and above. The title, "Zero-Copy Interoperability", invites the question "what does zero-copy buy?"
- **Rates move oddly with frame size:**
  - 256 B delivers 1.50 Mpps, against 2.50–2.95 at 512 B.
  - 128 B is lower than both 64 and 1024 B for several systems.
  - The paper says "the cause of the small-frame crossover" and "the earlier size dip" remain open. Unexplained dips in core results erode trust.

### W6. The model is too thin for the SIGMETRICS Systems track
- **It is a textbook bottleneck bound:** the operational-law bound with one `min()`.
- **Without calibration it misses badly:** demands measured at low load underestimate the confirmed rates by 1.6–7.5×.
- **The fit that works is calibrated:** H3 matches within 3.1% only after calibrating C to the baseline PDR and using the demand at 90% load. The held-out test is just two points.
- **It doesn't explain the system's real limit.** The paper shows that interrupt and NAPI service on the shared IRQ CPU dominates loss, yet the model has no such stage.
- **The prediction it does make is weak:** "a throughput bound of 10.28 Mpps" against a measured 3.9.

### W7. Novelty and related work are exposed
The paper misses prior work a strict reviewer will know:
- **CNDP:** one UMEM split into per-port regions, a permanent `pktmbuf_t` header in every frame, and completion-ring return to the owning region's pool.
- **The DPDK AF_XDP PMD's history:**
  - 19.08 already gave zero-copy by attaching UMEM frames to mbufs as external buffers.
  - From 19.11 the mempool *is* the UMEM.
  - 20.11 added `shared_umem`, including across interfaces.
- **MiddleNet** (NetSoft 2022, TNSM 2023): ONVM-derived managers for both the DPDK PMD and AF_XDP. It joins them through SR-IOV, with one or two copies per crossing.
- **Others:** SPRIGHT, L25GC, OVS AF_XDP, VPP af_xdp, Parola (CCR 2023), Cai (SIGCOMM 2021, NUMA/IRQ), and FTMB/CHC (NF fault tolerance).

The reference list has 24 entries.

**What is genuinely new:** one manager hosts both native AF_XDP NFs and unmodified-source ONVM secondary processes over a single UMEM. Packets cross in both directions without copying, on a stock kernel, with no SR-IOV and no kernel patches, and a frame audit spans both ownership domains. The paper never states this claim crisply or contrasts it with CNDP or MiddleNet.

### W8. Functional limits, including a real compatibility bug
- **Only one crossing per packet:** a native → ONVM → native chain can't be built.
- **Other limits on what the design supports:**
  - one queue per port;
  - four NFs tested;
  - ONVM's shared lookup tables aren't supported;
  - NFs must be trusted.
- **The NEXT action is broken (verified).**
  - XPM sets `chain_index = 0` when it delivers to service 1 (`onvm_combined_dpdk.c:207`), and `target_stage - 1` after an A2O crossing (`onvm_crosschain_ipc.c:681`).
  - Stock ONVM leaves `chain_index == k` after it delivers to `sc[k]` (`onvm_pkt.c`).
  - So an NF that returns `ONVM_NF_ACTION_NEXT` is sent back to itself, and processes every packet twice.
  - This contradicts "source-compatible". The evaluated NFs only use TONF/OUT, which hides it.
- **The CPU layout limits itself:** the mixed chain needs nine cores, one more than the NIC's NUMA node has, so the IRQ CPU sits on a remote node. That is the bottleneck the paper then measures.
- **The IOMMU runs in translated mode,** which is non-standard and not justified. It costs the adapter 16% of the IRQ CPU in `iommu_dma_sync_single_for_cpu`.

### W9. The deployment results are mostly negative but presented as positive
- **TCP coexistence:**
  - TCP drops from 16.5 Gb/s to 0.18 Mb/s on the shared queue and 42 Mb/s on the separate queue.
  - The offered XPM load of 3.285 Mpps is above XPM's own capacity in that layout: it loses 9.83% even without TCP. So this is an overload test and says little.
  - Just binding XPM, with no traffic, costs 21–37% of TCP throughput.
  - "Improves TCP goodput" is literally true but misleading.
- **Recovery:** a 2.07 s outage, at least 96% of it the ONVM library's 1-second sleeps. That is easy to fix and should be fixed.
- **Independent chains:** they need split IRQs. On our runs (kernel 6.8.0-149, 17 and 18 Dec), the split-IRQ and second-queue configurations froze the host twice. The paper doesn't mention it.

### W10. Disclosure and provenance
- **The host freezes aren't disclosed.**
- **Builds and kernels are mixed across tables with no provenance for each table:** the release build, the profiling build, recovery build `43ab24b`, "the earlier campaign", and kernels 6.8.0-138 and -149.
- **The fixes to the competing design (the repaired PMD) need a full diff in the artifact and a summary in the paper.**
- **XPM's redirect-only XDP program was added after the first comparison,** so the paper should say so.

### W11. Presentation
- **No single crisp claim:** the abstract and intro list results without one claim backed by numbers.
- **Weak motivation:** one hypothetical sentence.
- **Little shown graphically:** almost every result is a table of single numbers. There are only two data figures, and no loss-vs-load curves, latency CDFs or prediction-vs-measurement plots. About 2 pages of the 20 are unused.
- **Implementation section is one paragraph,** with no lines of code, thread model, or size of the change to the ONVM library.
- **Hedging everywhere:** "leave … open", "consistent with", "in that session".
- **Units and precision are inconsistent:**
  - "−5.24 and −14.85" with no unit;
  - the 1518 B row of Table 3 uses lower precision and three runs;
  - Table 1 mixes three campaigns.
- **The recovery section mixes two builds:** the release build in the text, `43ab24b` in Table 9.

### W12. Artifact and anonymity
- **Double-blind risk:** the repository is **public** under a personal account and now contains the anonymous manuscript. `docs/dpdk-sdk.patch:2` carries a personal iitgn.ac.in email, and `.gitmodules` and the reproduce README carry GitHub usernames.
- **The raw data behind the new results** (E1–E6, C1, M1, P5, P4) is in an "acquisition evidence bundle" that isn't published anywhere. Those numbers can't be regenerated outside.
- **Licensing:** 30 of the 57 new C/H files have no license, and some carry the GWU/UCR openNetVM header by mistake.
- **Pinned commits can disappear:** `6dbdf3b5`, `b2712489`, `09527f66` and `7d48f1c4` are reachable only from dev branches, and the repo has no tags.
- **Testbed constants are hard-coded in the campaign code:** CPUs 22/23, `enp129s0f1np1`, and the management-NIC guard `enp68s0f0np0`. On another host that guard protects nothing, while the scripts run `ethtool` as root.
- **The README over-claims what `reproduce/smoke.sh` covers:** it runs model tests, `--help` on 5 of 18 entry points, and one grep.
- **The PR is far too big to review:** 1,060 files and +62k/−54k lines. It bundles the code release with the manuscript, and its description is stale (it says the largest file is a 222 KiB C source; the PDF is 347 KiB).

---

## 3. Code review (C datapath)

No critical defect was found in the evaluated configuration (zero copy, busy poll, `-z -N`).

**Major**
- **NEXT `chain_index` off by one** (W8, verified).
- **Poll mode (`-p`) can stop refilling for good:**
  - What goes wrong: on a poll() timeout the loop does `continue` and skips `afxdp_handle_receive`. That is the only place the RX thread refills the fill ring and drains the completion queue.
  - When it happens: once the allocator briefly runs dry, RX never recovers.
  - Where: `onvm_afxdp.c:2688`, `onvm_combined_dpdk.c:342`.
  - It contradicts the "refill every pass" comments.

**Minor**
- **Copy mode doesn't flush its last packets:** port 0 never sends an idle kick (`onvm_afxdp.c:3828`), so the last packets of a burst sit in the TX ring until the next burst.
- **The validation-build allocator leaks a frame** whenever a range or state check fails (`onvm_afxdp_frames.c:196`).
- **An NF that dies while starting leaks its rings and slot** until shutdown (`control.c:971`).
- **Instance IDs are never reused,** so the manager exits after about 127 restarts.
- **Excess OUT packets are dropped silently** beyond `max_count`, with no backpressure.
- **An inherited ONVM bug:** an invalid action abandons the rest of the batch. Under deferred drop those frames stay tagged until a crash sweep.
- **`global_exit` is a data race:** it should use atomics.
- **Command-line options are parsed with `atoi`** and not validated.
- **XDP parser gaps:** no `ihl ≥ 5` check, non-first fragments are parsed as TCP, and `bpf_htons` is an unconditional byte swap.
- **Recovery depends on DPDK 20.x ring internals** (`cons.head`, `&r[1]`).

**Things an artifact evaluator will notice**
- About 260 lines of commented-out TX thread (`onvm_afxdp.c:2902–3159`).
- "TEST CHANGE:" and "NEW:" narration in comments.
- Comments saying the zero-copy path "copies".
- Stale config constants: `AFXDP_BASE_CORE 16`, `eth0`, and "Each NF gets its own XSK socket".
- `o2a_frame_reserve_blocked` is never incremented, yet a test asserts that it is 0.
- The TCP port 22 pass rule and the child NF paths are hard-coded.

---

## 4. Plan to fix every issue

**Dates:** abstract **4 Jan 2027**, paper **11 Jan 2027** (23:59 AoE, which is 12 Jan, 17:29 IST). That leaves about 21 days.

**Ordering:** work that decides the paper's story comes first. Hardware time on amma is the scarce resource, so the offline work runs alongside it.

### Phase 0: choose the thesis (20–21 Dec, the authors decide)
**Recommended claim:**
- XPM provides a capability no existing system offers: zero-copy crossings in both directions between native AF_XDP NFs and DPDK/ONVM NFs, on a stock kernel, with no SR-IOV.
- It does so at throughput statistically equivalent to the best single-kind alternative.
- A validated model of the AF_XDP NIC-service stage explains where the capacity goes: shared or split IRQ, NUMA placement, XDP-program cost, batching.

**Drop every "faster than" claim** that the data can't support across sessions. This fixes **W1 and W6** (with Phase 5) and frames **W5** honestly.

### Phase 1: make the measurements trustworthy (21–24 Dec)
1. **Replace the PDR search.** **Fixes W2.**
   - Adopt a search built for noisy systems: MLRsearch (IETF BMWG draft, used by FD.io CSIT), or repeated trials at each rate with a target loss ratio and a goal-exceed fraction.
   - Never let a single short failure fix the upper limit.
   - Store each trial, so pass-probability vs offered-load curves can be plotted.
2. **Run an A/A test.** **Fixes W2.**
   - Run one fixed configuration (O2A at 64 B, and the fused adapter at 64 B) in three separate sessions on different days.
   - Measure the session-to-session variance, and only claim differences larger than that.
3. **Freeze the testbed.** **Fixes W2 and W10.**
   - One kernel for every campaign.
   - One generator layout (decide on CPU 22 once, for all campaigns).
   - One build for each system, with its hash recorded.
   - Boost and C-states fixed and recorded.
4. **Decide on the IOMMU.** **Fixes W8.** Test IOMMU passthrough (`iommu=pt`). Either adopt it for every system, or justify translated mode and show its cost.
5. **Explain the 128 B and 256 B dips.** **Fixes W5.**
   - Run generator-to-generator loopback, or DUT `testpmd` on the bifurcated mlx5 driver, at 112–288 B.
   - If the dips come from the testbed, censor those sizes and say why.
   - If they come from XPM or AF_XDP, explain them (for example MPWQE stride, or PCIe/DDIO effects).
6. **Add hardware ceilings.** **Fixes W3.** Measure `testpmd` io-fwd (bifurcated mlx5, so no unbinding) and `xdpsock` l2fwd, both zero-copy on a single queue on the same cores. Every result can then be read against the single-queue limit.

### Phase 2: rerun the core comparisons cleanly (25–31 Dec, on amma)
One campaign, one build, one kernel, in randomised interleaved order, with at least **3 independent sessions** of 5 confirmations each:
1. **Redirect-only and classifier XPM vs the dedicated and fused adapter,** at 64, 128, 256, 512, 1024 and 1518 B. Add CPU per Mpps at a common load. **Fixes W1, W2 and W4.**
2. **Copy vs transfer at the same six sizes,** plus common-load cycles, cache misses and p99 latency. **Fixes W2 and W5.**
3. **XPM-ONVM vs stock ONVM,** on the repaired 20.05 PMD *and* on a modern PMD (Phase 3). **Fixes W3 and W4.**
4. **Native XPM vs FLASH with the same number of NFs** (one vs one; a chain if FLASH's chain mode can run). Report CPU per Mpps and the FLASH mode used. **Fixes W4.**

**Report:** for each configuration, the median across sessions with a bootstrap confidence interval. For parity claims, use an equivalence test (TOST, ±5%). Plot loss vs offered load, with a band for the session-to-session spread.

### Phase 3: bring the baselines up to date (22–30 Dec, alongside Phases 1–2)
1. **Build DPDK 23.11 or 24.11 on amma** in an isolated prefix. The earlier build failure needs meson, ninja and pyelftools in a virtualenv.
2. **Run a two-port forwarder on the modern AF_XDP PMD** with `shared_umem=1`, `busy_budget`, zero-copy and one mempool.
3. **If time allows, port the in-process adapter callback onto it.**
4. **If porting stock ONVM is impossible,** keep the 20.05 baseline and say so plainly.

**Also:**
- Move KNI to a short historical note. Remove the 10%-vs-90% latency comparison.
- If an exception-path reference is wanted, use virtio-user/TAP.
- Put the PMD repairs in the artifact as a patch, and summarise them in an appendix.

**Fixes W4 and W10.**

### Phase 4: fix the system where it's cheap (21–26 Dec, offline, then short runs)
1. **Fix the NEXT `chain_index` bug.** **Fixes W8.**
   - Add a test using an upstream NF that returns `NEXT`.
   - Rebuild 2–3 more upstream ONVM NFs to back the source-compatibility claim (for example `basic_monitor` and `flow_tracker`), with their lines of code changed: zero.
2. **Cut the recovery outage.** **Fixes W9.**
   - Replace the ONVM library's 1-second sleeps while waiting for an NF ID and the running state with millisecond polling or an event.
   - Rerun C1 (20 trials, about 1 hour on amma).
   - The outage should drop from 2.07 s to tens of ms, which becomes a strong positive result.
3. **Fix the remaining code defects** (**W8, W12**):
   - the poll-mode refill bug;
   - the copy-mode idle kick;
   - the validation-build allocator leak;
   - the leak when an NF dies while starting;
   - instance-ID reuse;
   - atomics for `global_exit`;
   - validation of command-line options;
   - the XDP parser checks.
4. **Clean up the code** (**W12**):
   - delete the dead code and the edit-history comments, and fix the stale ones;
   - wire up or remove `o2a_frame_reserve_blocked`;
   - make redirect-only the default for ports dedicated to forwarding.
5. **Optional, larger:** reduce XPM to eight cores (fuse the RX and TX threads of a port, or run the manager inside an NF thread), so the IRQ CPU can sit on the NIC's node. Otherwise treat IRQ placement explicitly as a measured factor in the model. **W8.**

### Phase 5: build a model worth the Systems track (24 Dec–2 Jan, mostly offline)
1. **Make service demand depend on load:** `d + a/b̄`, with `a` and `d` fitted per stage from the profiling data that already exists. **Fixes W6.**
2. **Add an explicit NAPI/IRQ stage:** XDP, refill, TX submission and completion on the IRQ core, measured with perf at saturation and summed for every port that shares that core. **Fixes W6.**
3. **Register predictions in advance, then test them** for at least five configurations not used in calibration. **Fixes W6 and W1.** Candidates:
   - shared vs split IRQ (2.32 vs 4.26 Mpps at 64 B);
   - classifier vs redirect-only (about 117 ns per packet on the remote IRQ CPU);
   - copy vs transfer at each size;
   - remote vs local workers;
   - one to four NFs.
4. **Plot prediction against measurement** with error bars. This turns the IRQ and pacing findings into a modelling contribution.

### Phase 6: stability and disclosure (alongside the other phases)
1. **Check whether Harsh's split-IRQ and two-queue runs (E1, E4) hit any freezes.**
2. **With the user's approval,** enable kdump/netconsole and repeat one split-IRQ run to get a crash record.
3. **Either way,** disclose the freezes and the conditions in the limitations section.
4. **Add a provenance table** (in an appendix or the artifact) mapping every table and figure to its campaign, date, kernel and build hash.

**Fixes W9 and W10.**

### Phase 7: rewrite the paper (27 Dec–10 Jan, alongside the runs)
1. **New abstract and introduction around the Phase 0 claim.**
   - Give a concrete motivation: reuse existing DPDK/ONVM NFs where NICs can't be unbound (Kubernetes/AF_XDP device plugins, shared hosts), and contrast with MiddleNet's SR-IOV copies.
   - Give numbers for every claim.
2. **Rewrite related work** to add CNDP, the history of the DPDK AF_XDP PMD, MiddleNet, SPRIGHT, L25GC, OVS AF_XDP, VPP af_xdp, Parola, Cai, the sfc NUMA patch and FTMB/CHC. State exactly what is new.
3. **Use the space for figures:**
   - loss vs load curves with session bands;
   - per-stage demand stacked bars;
   - latency CDFs;
   - model prediction vs measurement.
4. **One takeaway per subsection,** less hedging, consistent units and precision, and a real implementation section (lines of code, threads, size of the library change).
5. **State the limitations explicitly:** one crossing per packet, a single queue, trusted NFs, the host freezes, the IOMMU mode, one testbed.

**Fixes W1, W7, W11 and W5.**

### Phase 8: artifact and anonymity (before 4 Jan)
1. **Fix the double-blind exposure (W12):**
   - take the manuscript out of the public repo (make the repo private until the decision, or keep the paper on a private branch);
   - serve reviewers an anonymised mirror (for example anonymous.4open.science);
   - strip the email from `docs/dpdk-sdk.patch`.
2. **Publish the raw-data bundle** (Zenodo or similar; an anonymised link for review) and add its DOI to `reproduce/README.md`.
3. **Add licenses:** BSD-3 headers on the new C files, matching ONVM, and SPDX GPL-2.0 on the BPF programs. Fix the misattributed headers.
4. **Tag the pinned commits** (`6dbdf3b5`, `b2712489`, `09527f66`, `7d48f1c4`), and archive the DPDK fork pin.
5. **Move the host constants into config,** including the management-NIC guard, and make the smoke test honest about what it checks.
6. **Split PR #3** into a code release and a separate paper/results PR, and refresh its description.

### Timeline (IST)

| Dates | Work | Needs |
|---|---|---|
| 20–21 Dec | Phase 0 decision. Phase 1 offline (new search, A/A plan). Phase 4 items 1–3 coded. Start the DPDK 24.11 build | Authors' decision |
| 22–24 Dec | Phase 1 hardware: A/A sessions, 128/256 B dip check, ceilings, IOMMU check. C1 rerun with the fast-restart library | amma + root grant + VPN |
| 25–31 Dec | Phase 2 clean campaign (3 sessions). Phase 3 modern-PMD runs. Phase 5 model fitting | amma (about 5 days) |
| 1–3 Jan | Analysis, figures, model validation. Freeze the abstract on 3 Jan | — |
| 4 Jan | **Submit abstract** | — |
| 4–11 Jan | Phase 7 writing, internal review, Phase 8 artifact/anonymity | — |
| 12 Jan, 17:29 IST | **Submit paper** | — |

**Risk and fallback:** if Phase 2 still shows XPM consistently behind the adapter, recentre the paper on the measurement and model (Phases 1, 5 and 6): "where AF_XDP NF chains lose capacity, and a model that predicts it". Present XPM as the instrument that makes those measurements possible.
