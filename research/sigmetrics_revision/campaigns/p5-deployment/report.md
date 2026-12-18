# P5 stage report: deployment functionality

Campaign `p5-deployment` on amma (kernel 6.8.0-149, paired profile: DUT CPUs 23-31,
generator CPUs 1-22). Raw records: `~/xpm-next/xpm-next-run/bench/results/p5-deployment/`
on amma; per-size summaries in `data/`. Plan and hypotheses: `plan.md`.
All rates are NDR (0 loss) / PDR (≤0.1% loss), median of 5 repetitions unless noted.

## 1. Work completed
- E1 A2O crossing and E2 1518 B frames (A2O and O2A): full NDR/PDR campaigns.
- E3 independent native + ONVM chains at once: first run (shared IRQ CPU), 30 points.
- E4 Linux TCP (iperf3, XDP pass rule `tcp:5201`) beside XPM: first run, 25 points;
  the network namespace and addresses were restored exactly.
- E5 real NFs (payload_scan → aes_encrypt, unmodified ONVM sources → native flow_monitor ×2):
  64 B and 1518 B complete (1518 B re-run 18 Dec 16:40–17:07 IST with the backlog-aware audit).
- Two follow-up configurations were tried to separate shared-resource effects:
  E3 with the two ports' IRQs on different CPUs (`--split-irq`) and E4 with TCP steered
  to its own NIC queue (`--tcp-queue`). **Both froze the host** (below); by the user's
  decision (18 Dec) they are not repeated.

## 2. Measurements

**E1/E2 crossing directions** (Mpps, NDR / PDR):

| Frame | A2O | O2A |
|---|---|---|
| 64 B | 2.33 / 3.60 | PDR 3.65* |
| 1024 B | 2.35 / 3.56 | PDR 3.57* |
| 1518 B | 2.45 / 3.04 | 2.44 / 3.69 |

\* O2A 64/1024 B from the earlier campaign on kernel 6.8.0-138, before the P1 ownership fix; not re-run.

Every point passed the zero-copy and frame-conservation audits; no 1518 B frame was
truncated or copied.

**E3, independent chains, 64 B** (per chain, median of 3):

| Load per chain | Alone: Mpps, loss, p99 | Both active: Mpps, loss, p99 |
|---|---|---|
| 0.5×PDR | native 1.98, 0%, 38 µs; ONVM 1.93, 0%, 39 µs | native 1.92, 2.7%, 682 µs; ONVM 1.92, 0.33%, 535 µs |
| 0.9×PDR | native 3.56, 0%, 63 µs; ONVM 3.47, 0%, 62 µs | each ≈1.95, 44–45% loss, ≈550 µs |

**E4, TCP coexistence, 64 B**:

| Condition | TCP goodput Gb/s (median, min..max) | XPM loss | XPM p99 |
|---|---|---|---|
| TCP only (no manager) | 6.89 (6.84..6.95) | — | — |
| XPM attached, idle | 0.60 (0.59..0.61) | — | — |
| XPM at 0.5×PDR + TCP | 0.48 | 0.09% (alone 0%) | 422 µs (alone 124) |
| XPM at 0.9×PDR + TCP | 0.0014 | 7.6% (alone 0.008%) | 427 µs (alone 98) |

TCP reached the DUT stack (pass rule verified by read-back) and no XPM frame leaked to the kernel.

**E5, real NFs, 64 B**: NDR ≈0.70 Mpps, PDR 0.806 Mpps (5/5 repetitions ≤0.1%).
Intentional policy drops (blocked flows) are subtracted before loss is computed; no
blocked-flow frame was delivered and every delivered payload matched AES-256-CTR.
At 1024/1518 B the stock `aes_encrypt` NF (software AES) is limited to ≈22 / ≈15 kpps,
so the chain runs at the NF's own capacity there; XPM forwarded everything the NF produced.
The 1518 B qualification rate is therefore 10 kpps (`--qualification-rate`, recorded in the protocol).

**E5, real NFs, 1518 B** (re-run with the backlog-aware audit): NDR = PDR = 20.0 kpps; all 42
points valid and zero loss at 10/50/90% of PDR. The chain runs at the software AES NF's capacity
(standalone ≈15–22 kpps at 1024–1518 B), so this measures the NF, not XPM.

**Host freezes** (kernel 6.8.0-149, no crash record in the journal):
- 17 Dec 03:31 IST, during E3 `--split-irq` (second port's IRQ moved to another CPU).
- 17 Dec ≈18:16 IST, at E4 `--tcp-queue` point `xpm_and_tcp-0.9-r1` (TCP on its own
  NIC queue, IRQ on CPU 23).
Both were the first full-load point in a configuration that adds a second active
queue/IRQ to a port running AF_XDP zero-copy. Runs without those changes, including
the same E3/E4 campaigns, never froze.

## 3. Interpretation
- **Both crossing directions work at standard Ethernet MTU**, with audited zero-copy
  forwarding. A2O at 1518 B is ≈18% below O2A at 1518 B; the cause was not isolated.
- **Independent chains do not add up on this layout.** Together they saturate near
  3.9 Mpps, about one chain's PDR. Both ports' queue IRQs share CPU 23, the same core
  identified in P2/P4 as the kernel refill bottleneck, so a shared softirq bottleneck is
  the likely cause. The experiment that would test it (split IRQs) froze the host, so
  this remains a hypothesis.
- **TCP coexistence is functional but slow.** Kernel TCP falls from 6.9 to 0.6 Gb/s as
  soon as the XPM program is attached, before any XPM load. Our guess (not measured) is
  the XDP_PASS path into the stack competing with AF_XDP on the same queue and IRQ CPU.
  Under XPM load, TCP also raises XPM's loss and p99.
- **Real NFs:** XPM's accounting cleanly separates intentional filtering from unintended
  loss; at large frames throughput is bounded by the software AES NF, not by XPM.

## 4. Claims
| Claim | Status |
|---|---|
| Zero-copy forwarding in both crossing directions | Supported (A2O and O2A, audited) |
| Standard 1500 B MTU support | Supported (1518 B frames, both directions) |
| Independent chains run concurrently without interference | Refuted on the measured layout (shared IRQ CPU) |
| Ordinary Linux traffic coexists with XPM | Partially supported: functional, but 0.6 Gb/s with XPM idle and near zero at 0.9×PDR |
| Intentional filtering is measured separately from loss | Supported (E5) |
| XPM is stable under all tested NIC configurations | Refuted: two host freezes with a second queue/IRQ on an AF_XDP zero-copy port |

## 5. Limitations
- E3/E4 have one layout each; the split-IRQ / separate-queue variants are blocked by the freezes.
- Freeze cause unproven (no kdump/netconsole); kernel 6.8.0-149 was new at the time.
- E5 at 1518 B measures the AES NF's capacity (20 kpps), not XPM's.
- A2O vs O2A gap at 1518 B unexplained.

## 6. Next highest-priority experiment
Capture the freeze (kdump + panic-on-hang, needs admin approval) or repeat one split-IRQ
point on the older kernel 6.8.0-138, to tell a driver/kernel fault from an XPM fault.
