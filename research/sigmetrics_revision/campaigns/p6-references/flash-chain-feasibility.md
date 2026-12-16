# P6-A · Equivalent-chain FLASH on a stock kernel

Status: **blocked for vanilla FLASH**. A patched, clearly labelled AF_XDP-US variant is prepared but not run (needs hardware and an authors' decision on whether a non-vanilla FLASH variant may be reported at all).

Sources: FLASH `5bb8c147ea2be0977bc830c597f095b04291c4b0` (upstream HEAD on 2026-12-16; `git log 5bb8c14..origin/HEAD` is empty), SoCC 2025 paper, archived runs `~/Afxdp_path_manager/bench/results/stage08-afxdp-us-{smoke-20260928,pass-20260929,final-20260929}` on amma (read only).

## 1. What FLASH supports for multi-NF chains

| Mechanism | Stock kernel? | Usable here? |
|---|---|---|
| Kernel routing via `/sys/kernel/flash/<nf>/next` (same-UMEM transfer, cross-UMEM copy) | No: companion kernel ([doc/flash_kernel/flash_kernel.md](https://github.com/networkedsystemsIITB/flash/blob/5bb8c147ea2be0977bc830c597f095b04291c4b0/doc/flash_kernel/flash_kernel.md)) | Excluded (no kernel changes) |
| `route` section in the monitor JSON | Only selects next NFs for the kernel route; without the sysfs interface an NF's TX goes to the wire | No chain |
| AF_XDP-US: `examples/unit-tests/userspace-chain.c` + `lib/flash/nf/flash_txrx_dev.c` ("Experimental data path for userspace AF_XDP chaining") | Yes: one process, one thread and one XSK per stage on queues 0..N-1 of one shared UMEM, lockless owner/guest rings between stages | Only with source fixes (§2) |
| Chaining separate FLASH NFs over veths with our own XDP devmap redirects | Kernel-wise yes | Not a FLASH mechanism; veth AF_XDP is copy mode, so it would add copies FLASH never makes. Rejected as unfair to FLASH and not "FLASH-supported". |

## 2. Why the archived two-NF AF_XDP-US probes delivered 0/100

All three archived runs show the same sequence (host log clock, e.g. final run): `Control Plane Setup Done` 14:00:17, `SOCKET_ID: 0/1` 14:00:19, and in the same second the monitor logs `Received unknown command: 24932` and exits. Probe: `packets_seen: 0`. The other runs log 24217 and 25684.

Root cause (defect F1): `userspace-chain.c` allocates `cfg` with `calloc` (line 531) and never sets `cfg->done`; every other example does (`examples/l2fwd/main.c:193`). After starting the stage threads, `main` calls `flash__wait(cfg)` (line 599), whose first statement is `while (!*cfg->done)` (`lib/flash/nf/flash_nf.c:41`), a NULL dereference. The NF process dies about 2 s after setup (the owner rings sleep 1 s each, line 283). The monitor then reads EOF from the NF's UDS socket; `flash__recv_cmd` returns its uninitialised `cmd` on a 0-byte read (`lib/flash/uds/flash_uds.c:19-24`), hence a different "unknown command" value every run, and the monitor exits (`monitor/main.c:129`). The archived builds (patch tags 963064b7, a2fc3b56, 414eadaf, read on amma) had added the hop counter and, in two of them, `calloc` rings, but none set `cfg->done`. The readiness check passed because `processes-ready.txt` was taken at `Control Plane Setup Done`, before the crash.

Defects that would have prevented a correct chain even without the crash (source analysis, not measured):

| ID | Defect (5bb8c14) | Effect |
|---|---|---|
| F2 | Owner ring header allocated with `malloc` (line 261): `producer`, `consumer`, `producer_head` indeterminate | Stage hand-off can spin forever in `guest_move_prod_tail` or miscount free entries |
| F3 | `static __u32 nb_frags` (line 427) shared by all stage threads | Data race on the per-packet rewrite decision |
| F4 | Every stage swaps MACs (line 470); upstream has no per-NF benchmark work | An even-length chain re-emits the original addresses (dst = DUT MAC) and the validating generator discards everything; per-NF work differs from XPM's native NF (one hop increment each, L2 rewrite at egress) |
| F5 | Zero-copy TX on the egress socket is never kicked: `__complete_tx_rx_first__us` kicks only in `XDP_COPY` mode (`flash_txrx_dev.c:38-42`), `__reserve_tx_us` only when the TX ring is full (lines 95-104). Only 4,096 frames circulate (`flash_nf.c:379`) against an 8,192-entry TX ring, so the ring never fills | The egress queue receives no traffic, so no NAPI poll runs on it; mlx5 processes XSK TX only inside NAPI. Packets stay in the TX ring and the chain stalls once 4,096 frames are queued. (An RSS layout that also sends traffic to the last queue would drive NAPI there as a side effect, but those packets sit unread in the last socket's RX ring and are lost.) |
| Topology | Only stage 0 polls an RX ring; frames that RSS delivers to queue k>0 are never read | All ingress must be steered to queue 0 (stock `ethtool -N` rules; done by the harness) |

Conclusion: at upstream HEAD there is no FLASH-provided multi-NF chain that runs correctly on the stock 6.8 kernel without modifying FLASH source. The only supported routing is the companion kernel, which is excluded. Status for vanilla FLASH: **blocked**. The single-NF vanilla FLASH comparison stays as is.

## 3. Prepared (not run): patched AF_XDP-US reference

`bench/baselines/flash_vanilla/afxdp-us-fixes.patch` (SHA-256 pinned as `FLASH_US_FIX_PATCH_SHA256`) changes only `examples/unit-tests/userspace-chain.c`. The library, monitor and kernel are untouched, and it applies on top of the existing benchmark patch:

- F1: `cfg->done = &done;` before `flash__wait`.
- F2: `calloc` for the owner ring.
- F3: `static __thread nb_frags`.
- F4: each stage increments the benchmark hop (same helper as the FLASH l2fwd benchmark patch and XPM's `afxdp_bench_increment_hop`); the MAC swap happens once, in the last stage, as in FLASH l2fwd.
- F5: after each egress submit, `sendto(MSG_DONTWAIT)` on the egress socket unless need-wakeup is in use and not requested (the libxdp `xdpsock` rule).
- Per-stage packet counters (one cache line each) and XSK drop statistics printed at exit.

Build: `setup_afxdp_us.sh` (separate build root `bench/.build/flash_afxdp_us`, manifest `"vanilla_flash": false`). Only a syntax check of the patched file has been run: `gcc -fsyntax-only -Wall -Wextra` against the FLASH headers on amma, clean. The full build was deferred because amma was reserved for measurements.

Runner: `FLASH_BENCH_KIND=afxdp-us-fixed FLASH_US_STAGES={2,4}` (`run_us2.sh`, `run_us4.sh`), harness variants `flash_afxdp_us_fixed_2/4`. Settings: same UMEM, ring, batch and wait settings as the one-NF reference (64K frames of 4 KiB, 8,192-entry rings, batch 256, mode `m`, zero-copy, driver XDP). N combined channels; all 56 generator flows steered to queue 0 by n-tuple rules with readback. Queue IRQs on CPU 31, stage threads on CPUs 26..25+N (userspace-chain pins thread i to `cpu_start+i`), monitor on 24, idle stats thread on 25: within the DUT budget 24-31.

Reporting rule if it is ever run: label it "FLASH AF_XDP-US design with five application-level fixes (not vanilla FLASH)". It must not replace or be merged with the vanilla FLASH result. Under the current paper scope (vanilla FLASH only), the default is to keep it out of the paper and use it, if at all, only as an internal check of the in-process chain design.
