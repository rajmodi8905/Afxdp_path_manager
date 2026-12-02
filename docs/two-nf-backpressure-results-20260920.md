# Two-NF Native Backpressure Verification (2026-09-20)

## Scope and conclusion

Only the requested two-NF case was tested. No four-NF result is used here.
The native path is now the requested manager-routed, holder-only topology and
passes ownership/backpressure validation. It does **not**, however, match the
simultaneous two-NF ONVM throughput. The final 10-second 64-byte run measured
0.418 Mpps on native Port 0 versus 1.821 Mpps on ONVM Port 1. Therefore the
current two-NF native result is not a satisfactory throughput result, even
though its packet ownership and internal-drop behavior are correct.

## Verified topology

The native Port 0 path is:

```text
AF_XDP RX ring
  -> manager RX thread allocates/fills afxdp_pkt_holder
  -> NF0 RX rte_ring
  -> NF0 simple_forward handler
  -> NF0 TX rte_ring
  -> manager TX thread (bulk holder routing)
  -> NF1 RX rte_ring
  -> NF1 simple_forward handler
  -> NF1 TX rte_ring
  -> manager TX thread
  -> AF_XDP TX ring
  -> Completion ring / UMEM allocator
```

Only `afxdp_pkt_holder *` values cross the four NF transport rings. The packet
payload stays in the original UMEM frame and the UMEM address is preserved.
There is no payload copy call on the native path. Port 1 remains the existing
ONVM-compatible two-NF chain (`simple_forward` then `bridge`).

Worker placement on NUMA node 3 was:

- Port 0 AF_XDP RX: CPU 24
- Port 0 manager TX/routing: CPU 25
- Native NF0 and NF1: CPUs 26 and 27
- Port 1 compatibility RX/TX: CPUs 28 and 29
- ONVM NF1 and NF2: CPUs 30 and 31

## Backpressure corrections

The initial implementation consumed packets even when a downstream ring was
full. A two-second diagnostic recorded 4,174,412 NF0 RX-ring enqueue failures,
1,345,168 NF0 TX-ring enqueue failures, and both rings at their usable depth
of 8,191. That was real congestive collapse inside the native chain.

The corrected implementation:

1. limits AF_XDP RX consumption to free entries in NF0's RX `rte_ring`;
2. limits each NF RX dequeue to free entries in that NF's TX `rte_ring`;
3. limits manager dequeue by the next NF RX ring or AF_XDP TX capacity;
4. drains manager stages from downstream to upstream;
5. keeps unpaid Fill-ring refill debt and retries it after TX completions;
6. bulk-routes the registered linear `simple_forward` chain without copying
   packet data; and
7. records ring-full failures, ring high-water marks, and average burst sizes.

The refill-debt mechanism is important. Refilling only after a successful RX
burst can deadlock after the software pipeline temporarily retains most UMEM
frames. Conversely, refilling from raw Fill-ring space is unsafe because mlx5
can prefetch Fill descriptors before packets arrive. Debt adds exactly one
replacement obligation per consumed RX descriptor.

## Final validation run

Evidence:
`logs/stage-9/two-nf-final-ownership-validation-20260920-capacity/`

The validation manager ran both links simultaneously for one second with
64-byte wire frames. Native NF0 and NF1 each processed 406,016 packets.

| Native validation counter | Result |
|---|---:|
| NF0 / NF1 drops | 0 / 0 |
| RX-ring-full failures | 0 |
| TX-ring-full failures | 0 |
| RX/TX high-water | up to 8,191 / 8,191 |
| AF_XDP RX/TX drops | 0 / 0 |
| Fill/allocator/holder exhaustion | 0 / 0 / 0 |
| Invalid/duplicate/wrong-slice returns | 0 / 0 / 0 |
| Illegal frame transitions | 0 |
| Native payload-copy counters | 0 |

The full rings combined with zero ring-full enqueue failures demonstrate that
backpressure was exercised and propagated rather than converted into internal
packet loss.

## Final release throughput run

Evidence:
`logs/stage-9/two-nf-final-release-10s-20260920-capacity/`

Test command (run as root through `sudo`; credential intentionally omitted):

```bash
env AFXDP_CAPACITY_CONFIRM=YES \
    AFXDP_CAP_DURATION=10 AFXDP_CAP_SETTLE=2 \
    AFXDP_CAP_PACKET_SIZES=60 \
    RUN_ID=two-nf-final-release-10s-20260920 \
    AFXDP_CORE_LIST=0,1,2,3,8,9,24,25,26,27,28,29,30,31 \
    AFXDP_EAL_MASTER_CORE=24 AFXDP_MANAGER_CORE=1 \
    AFXDP_NATIVE_NF_CORES=26,27 \
    AFXDP_ONVM_NF_CORES=30,31 \
    AFXDP_NATIVE_CHAIN=simple_forward,simple_forward \
    AFXDP_ONVM_CHAIN_LENGTH=2 \
    scripts/run_combined_capacity_test.sh
```

Four kernel-pktgen threads per generator link transmitted concurrently with
zero delay and burst 32. The reported offered rates are pktgen's measured
rates, not nominal line rate.

| Metric, 64-byte wire frames | Port 0: native AF_XDP, 2 NF | Port 1: ONVM, 2 NF |
|---|---:|---:|
| Test duration | 10 s | 10 s |
| Pktgen packets | 58,608,704 | 36,589,536 |
| Offered pktgen rate | 5.872 Mpps / 2.818 Gb/s | 3.665 Mpps / 1.759 Gb/s |
| Manager RX packets | 4,176,960 | 18,177,984 |
| Manager TX packets | 4,176,960 | 18,177,984 |
| Manager throughput | **0.418 Mpps / 0.201 Gb/s** | **1.821 Mpps / 0.874 Gb/s** |
| Internal pipeline/NF drops | 0 | 0 |
| NIC out-of-buffer increase | 54,331,329 | 18,359,565 |
| Offered packets accepted and transmitted | 7.13% | 49.68% |

Port 0's two-NF throughput was 22.98% of Port 1's two-NF throughput. Native
NF0 and NF1 each processed exactly 4,176,960 test packets with no drops. Their
manager dequeue bursts averaged about 254.7 and 250.8 packets respectively,
so the result is not caused by one-packet ring operations.

## Assessment

The fix changes where overload is handled: the old code lost millions of
holders inside NF rings; the corrected code has zero internal drops and lets
pressure reach AF_XDP/NIC admission. This is correct backpressure behavior.

Throughput remains bad relative to ONVM. Zero payload copying alone does not
guarantee higher packet rate: in this required topology one manager-TX core
services both `NF0 TX -> NF1 RX` and `NF1 TX -> AF_XDP TX`, including AF_XDP
completion work. All native worker and routing cores were saturated. The
remaining limitation is therefore the centralized inter-NF routing design,
not payload copying, small bursts, holder exhaustion, or an ownership fault.

Experimental changes that did not improve sustained performance (1,024-entry
NF rings, cache-line-padded holders, frame-indexed holders, and reduced TX
kicks) were rejected and are not in the final build. The 3-NF and 4-NF data
from interrupted earlier sweeps is excluded from this report.

The final installed binary is a release build with SHA-256:
`7ad64080e35f335d0ffd060ead6a3e8b8de57290de231b18af31e2a3710eb36c`.
