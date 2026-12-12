# PR #1 review response and remaining evaluation work

This file tracks the review submitted at `06f8f3d`. “Historical” means original
acquisition evidence; “new” means verification performed for this review.
Software fixes do not turn missing experiments into measured results.

## Release fixes

| Concern | Change / validation |
|---|---|
| B1: clean SDK build directory | Both README legacy-make commands now specify `O=x86_64-native-linuxapp-gcc`. Fresh SDK build on amma also exposed GCC 11 warnings-as-errors; `RTE_DEVEL_BUILD=n` fixes the old SDK's development warning policy. The [complete clean-container log](../results/validation/clean-container-build.log) records the tested revision, 19 passing regressions, result checks and shellcheck. |
| B2: scanner can pass without rg | Switched to GNU grep with explicit match/no-match/error handling. Missing scanner, missing input and failed `nm` stop the check. Regressions inject `rte_memcpy` in a temporary tree and test each failure mode with a PATH containing no rg. |
| B3: missing design | `zero-copy.md` covers memory, pinned mapping, routes, guard, debt refill, ring initialization, NF contract, shutdown, historical verification and trust; includes data-path and lifecycle diagrams. |
| Fresh-start README | Exact packages and libxdp build, host preparation/restoration, NUMA/core examples, bounded pktgen traffic, expected stats and troubleshooting. Commands are host-specific where marked. |
| Strongest results omitted | Retained all 24 original A/B JSON points plus digests, reproducing four summaries and the README table. Historical correctness and bidirectional observations are separate from the final 96-run matrix. |
| Python checks disappear under -O | Explicit `ValueError` checks; optimized-Python mutation regression proves packet-integrity failure is rejected. Normal formatting replaces semicolon-packed analysis/tests. |
| Source lock blocks future maintenance | Ordinary analysis/tests validate data, not current C/H identity. `make verify-release` is opt-in. A test edits a runtime source and proves ordinary analysis passes while release verification rejects it. Original measured hashes remain separately retained. |
| Only four IPC/KNI pairs checked | Checks all 12 size/repetition pairs; duplicates, missing repetitions and differing requested load/resources are errors. |
| Missing CI / formatting | Restored `.clang-format`, scalar/script CI, and a clean Ubuntu 22.04 SDK/build/test job. No hardware traffic runs on hosted CI. |
| `bench/common` misleading | Headers moved to `include/`; all C/Makefile references updated. Only relative includes and obsolete comments change runtime C/H; no packet-processing behavior changed. |
| Host configuration unclear | Host-specific values and a single-NUMA example are marked in `config/manager.env`. Worker base comes from the NIC's NUMA CPU list, not the EAL lcore list. |
| Build misses clang/zlib checks | Build preflight checks executable tools and pkg-config packages, including clang and zlib. |
| Harness/generator removed | `reproducing.md` pins archival `b9fc0be` and gives exact generator build, gate and point-run commands. Historical acquisition requires its recorded frozen inputs; there is no unsupported portable run-all claim. |
| DPDK personal-fork dependency | Exact one-patch diff and upstream parent are retained; source tree can be reconstructed from public upstream. No authority/account exists here to move the repository under a project organization. |
| Missing FLASH verification JSON | Recovered the original server file, confirmed its original SHA-256 and committed it under `results/verification/`; scalar analysis now checks its digest. |
| Raw data only on server | A local complete raw evidence bundle is prepared and checksum-verified. Public DOI deposit remains open: no connected deposit account or dataset publication metadata/license is available. The local bundle is not described as a DOI archive. |
| C helper test layout | Helper test moved to `tests/afxdp_helpers/main.c`; runner updated and rebuilt. |
| Split 4,493-line manager | Deliberately deferred per the review's instruction to do this in a later PR; a structural rewrite would enlarge the release fix and invalidate its unchanged-behavior scope. |
| No junk | Restored only evidence, tests, build/configuration and directly relevant docs. Logs are kept as explicit validation evidence; no binaries or captures are committed. |

## New hardware verification

The dedicated mlx5 DUT ports are separate from the management/default-route
interface. Hardware tests use the original single hardware lock and cleanup
logic. The release manager and both NF binaries are rebuilt from this revision.

- Eight simultaneous-traffic correctness gates (`off`, `a2o`, `o2a`, `bidir`
  in both release and `VALIDATION=1` builds) passed with full two-native/two-ONVM
  boundaries. Zero payload-copy counters and illegal transitions, no ownership/path
  errors and final 65,536-frame conservation in every gate.
- Six sequenced 30-second low-load qualifications (native/ONVM/O2A × 64/1024 B,
  100 kpps, two/two/four NFs) received all 17,999,984 offered packets, with packet
  identity, zero-copy checks and restoration passing. They are retained under
  `results/hardware-review/`. Background build/packaging was active: these are
  correctness points, not controlled latency/resource results, an NDR search or
  a statistically repeated performance campaign. Preliminary one-NF native smoke
  checks and the first O2A generator-plan failure are preserved separately.
- FLASH copy-chain feasibility: exact upstream commit `5bb8c147...`, monitor
  route call path, and privileged host probe establish that even its copy
  fallback needs `/sys/kernel/flash`, absent here. See `flash-two-nf.md`.
  No two-NF FLASH performance number is invented.

Historical and new results do not establish correctness for arbitrary NFs,
drivers, kernels, live clones or malicious shared-memory participants.

## All 16 paper evaluation concerns

| # / priority | Status and evidence | Remaining work / reason it cannot be closed by this release correction |
|---|---|---|
| 1 P0: NDR/PDR, latency vs load | **Measured with limitations:** all 32 cases, 160 five-run summary groups and 64 latency CDF exports independently validated and published. | DPDK l2fwd at 512/1024 bytes is source-limited: selected passing rates do not establish maximum DUT capacity. Results are finite-duration bounds and generator round-trip latency, not RFC 2544 certification. |
| 2 P0: chain lengths | **Stopped by user:** 11/22 complete cases; endpoint qualification passed. User limited the sweep to four total NFs. | Remaining ONVM/mixed cases and full independent report pending; see the handover before any new acquisition. |
| 3 P0: controlled copy A/B | **Scalar evidence restored:** all 24 original points, four size summaries, cycles/cache misses and gains. | Per-function PMU attribution (where cycles go) remains open; aggregate cycles/cache misses do not provide that breakdown. |
| 4 P0: fair baselines | **Prepared matched stock-kernel subset; hardware pending.** Two-NF FLASH copy feasibility investigated separately. | Qualify stock ONVM and ONVM `net_af_xdp` at matched budgets/chains/queues. Real FLASH routing needs a different booted kernel; AF_XDP-US remains unqualified. Overall concern stays open. |
| 5 P0: 1/2/4/8 queue scaling | Single queue explicitly declared, softirq bottleneck discussed. **Open.** | Manager currently binds one XSK queue per port; multi-queue/RSS requires new socket/worker/ownership design and tests before measurements can exist. |
| 6 P0: crossing matrices | Four route correctness gates rerun; historical bidirectional handoffs and final O2A/KNI kept distinct. **Open.** | Full size/load A2O/O2A/bidir matrices, copy comparator qualification and memif/virtio-user/TAP implementations remain absent. Copy bidir attempts have ownership failures and cannot be used as valid throughput. |
| 7 P1: dual-port interference/isolation | Both ports carry traffic in new correctness gates. **Open.** | Simultaneous gate success is not a per-port saturation/interference/isolation matrix; needs paired alone/together measurements and overload of one chain. |
| 8 P1: realistic NFs/traces | NF compatibility contract documented. **Open.** | ACL/LB/NAT/DPI/AES and trace integrations need validated implementations/packet oracles and available trace data; current trivial NFs cannot substitute for them. |
| 9 P1: CPU/load, wasted work | Current cores/cycles disclosed and overload handoff drops explained. **Open.** | Full idle→saturation sweep and per-stage drop/wasted-work attribution remain; low-load correctness CPU samples are not this experiment. |
| 10 P1: ablations | Refill/cache/memzone invariants documented. **Open.** | Need controlled builds and measurements; unsafe alternatives (uncapped refill, nonzero caches) require validation before performance comparison. |
| 11 P1: crash/restart timeline | Historical six real-NF restarts and 30 prototype kills described with proper scope. **Partly addressed.** | Need repeated recovery-time distributions, per-event reclaim and throughput timelines in the paper dataset; historical pass/fail accounting is not a recovery latency measurement. |
| 12 P1: second NIC | **Hardware-blocked, explicitly accepted by the user.** Existing mlx5 hazard and exact stack documented. | No separately cabled ice/E810 topology is available on this server. Management NICs are not a substitute. |
| 13 P1: repeats/CIs/environment | **Partly addressed:** new selected groups use five independent repetitions and approximate 95% run-level intervals; platform/kernel disclosure is published with the checkpoint. | Apply the same protocol to the remaining new experiments. Historical three-run observations stay separate; these intervals do not estimate uncertainty in true NDR/PDR capacity. |
| 14 P2: kernel coexistence | Kernel-owned driver claim clarified. **Open.** | Current XDP program redirects queue traffic while its XSK is active. Kernel NIC ownership alone does not prove simultaneous ARP/SSH/TCP service on that queue; classification/pass rules and coexistence tests are needed. |
| 15 P2: isolation/trust | **Discussion added:** shared UMEM trusts all NFs; representation guards do not prevent malicious memory corruption. | A measured hardening mode remains open and would require new protection domains or copying. |
| 16 P2: memory/startup | 256 MiB UMEM plus metadata/EAL reservations documented. **Partly addressed.** | Need measured total footprint, setup time and NF attach/restart distributions. Historical prototype setup timing is not release startup evidence. |

The final [host restoration record](../results/hardware-review/restoration.json)
checks all 11 preliminary/failed/qualified point attempts after the eight gates.
Both DUT ports have no remaining XDP attachment, and the management route is
unchanged. [SDK reconstruction](../results/validation/dpdk-reconstruction.log)
records the identical upstream-plus-patch Git tree.

The release correction resolves packaging, documentation and scalar evidence
issues. It does not claim the full top-tier paper campaign is complete. Each
open row needs the specified experiment or implementation, not a fabricated
result or an overload latency number relabeled as low-load latency.


## Ongoing acquisition and published source (11 December 2026)

The new loss/load campaign completed all 32 variant/size cases. Each case has
five independent 30-second NDR and PDR confirmations and five latency runs at
each of 10/50/90% of confirmed NDR. Independent validation exported all 160
summary rows, 64 CDF figures (SVG/PDF) and 32 CDF CSVs. These are finite-duration
observed bounds. A latency group can still lose packets; its losses remain
explicit and its percentiles describe delivered generator round trips. DPDK
l2fwd at 512/1024 bytes reached a generator ceiling during search; its valid
passing observations must not be presented as maximum DUT NDR/PDR.

The [validated campaign export](../results/review-progress/README.md) publishes
800 selected point records and 160 five-run summaries for these 32 cases,
including approximate 95% intervals, explicit latency-group losses and all
CDF exports. The earlier immutable 29-case checkpoint is retained at `5006ef7`.
`make analysis-review` independently validates the selected evidence and
recomputes the summaries. Full raw latency/sequence data remains on the server;
this export is not a complete raw-data artifact or DOI deposit.

The 128-byte KNI survey stopped at the existing 1% collector-window gate
(5.052-second collector against a 5-second generator interval). That attempt
is retained as ineligible acquisition evidence. All 2,007 preceding evidence
digests and host restoration were checked before resuming with unchanged
sources, interval, placement and timing tolerance. The fresh same-identity
survey passed, and collection continued. The timing failure's cause is not
established.

The completed source work is now published separately from the measured
release runtime:

- [NDR/PDR controller, independent reporting, chain preparation and scoped runtime cleanup](https://github.com/rajmodi8905/Afxdp_path_manager/tree/fed9db83c72dc66ec50e5857aa44d409f82cd9d6/bench/review).
- [Copy profiling acquisition and attribution tools](https://github.com/rajmodi8905/Afxdp_path_manager/tree/3d63b6f1ebd159dbf3b57705be14664d43766181/bench/review).
- [Matched baseline preparation and independent audits](https://github.com/rajmodi8905/Afxdp_path_manager/tree/14a2f9773d1344c79f7ad85669c39108f7e89390/bench/review).
- [Archival harness teardown fix and process-lifecycle regressions](https://github.com/rajmodi8905/Afxdp_path_manager/commit/c94cf96).

The preparation branches pass their software tests; pending hardware stages
are not claimed complete. Chain length remains limited to 1–4 total NFs by
the user's instruction. The rebuilt chain endpoint qualifications passed
and the sweep reached 11/22 complete cases before the user's stop request.
Copy profiling and matched stock-kernel baselines have not acquired hardware
data; their waiting controllers are stopped, with no automatic handoffs queued.
Real FLASH chaining still needs its kernel extension; this is separate from
the measured single-NF vanilla-kernel baseline. The second NIC remains
hardware-blocked as explicitly accepted by the user. Other open rows above
remain open until acquired and independently validated.

Runtime cleanup now checks available space before a point and reclaims only
proven inactive benchmark EAL state after restoration, outside measurement.
The recorded cleanup reclaimed 24,946,900,992 bytes from 2,578 inactive runtime
directories. Active or locked directories, symlinks, unproven prefixes and
benchmark results are preserved. Nine regressions cover scope, KNI namespace provenance, active state,
both lock types, symlinks and insufficient space. The teardown fix separately
passes five process-lifecycle regressions and nine measurement-integrity tests.


A follow-up found that KNI's `stage14_native_` and `stage14_kni_` runtime
namespaces were missing from the first cleanup allowlist. Exact KNI
benchmark/variant/point metadata is now required for those names, including
startup failure before an EAL socket log. Unrelated or mismatched names remain
ineligible. At a clean point boundary, all 2,023 recorded evidence digests and
host restoration passed before the housekeeping-only source amendment.
[The cleanup receipt](../results/validation/kni-runtime-prefix-verification.json)
records 244 inactive directories reclaimed (1,606,074,368 bytes). The three
prepared checkouts pass 45, 53 and 76 review tests respectively, and their
handoff drivers have been restarted with the new exact commit pins.
[The first fresh integration point](../results/validation/kni-runtime-prefix-integration.json)
passed correctness/source/restoration and removed all three of its runtime
directories. It is a five-second survey, not a confirmed NDR/PDR result.
The ongoing measurements use unchanged packet-processing sources, generator,
placement, intervals and thresholds.

## Follow-up review of the O2A/KNI comparison

The [recent review](https://github.com/rajmodi8905/Afxdp_path_manager/pull/1#pullrequestreview-6295316820)
is checked separately in [the investigation](o2a-kni-investigation.md).

| Finding | Current disposition |
|---|---|
| F1: O2A loss-bound below KNI | Confirmed as recorded end-to-end observations. Offline reconstruction adds a physical/stage-counter versus collector mismatch; the manager-loss location and root cause remain open. Focused synchronized counters and header/receiver qualification are required. |
| F2: throughput/CPU/latency framing | README now explicitly separates overload and loss-bounded comparisons. Pipeline costs and unequal NDR-relative loads cannot establish a matched-load latency or isolated IPC-cost win. |
| F3: rare-loss NDR / extra reference loads | NDR remains a finite-duration observed bound. Supplemental PDR-relative and common-absolute-rate latency acquisitions remain open; no old load label is silently changed. |
| F4: omitted search history | All 2,193 attempt identities, per-run losses/classes and complete rejected confirmation lists are now published in `results/review-progress/search-history.json`, with source evidence hashes verified. |
| F5: interval coverage at five runs | Open: existing approximate bootstrap outputs do not have a proven exact 95% coverage guarantee. The requested interval/reporting correction must be made consistently across scalar and CDF exports at an offline reporting boundary. |
| F6: boost/C-states/IRQs/services | Open: settings are disclosed; historical unrelated services are not assumed idle. No active measurement source or machine-wide setting was changed during this investigation. Controlled sensitivity/isolation checks are required. |
| F7: missing loss-bound README comparison | Added the four-size O2A/KNI PDR table and explicitly qualified the historical 4.5–13.8-times overload ratio. |

## Final user-stop checkpoint

All benchmark processes and handoff controllers stopped at the user's explicit
request. Restoration was verified at 11:25 UTC / 16:55 IST on 11 December 2026.
The [handover](handover-2026-12-11.md) and [stopped 11-case export](../results/chain-sweep-handover/README.md)
preserve 267 attempted chain points, complete case/search state and exact source
pins. All 117 frozen chain inputs and all 267 point hashes were verified.
Existing acquisition continued until sudo was refreshed and the stop signal
was delivered; the in-flight point then completed normally. No benchmark was
manually launched after the stop instruction. Automatic continuation is disabled.
