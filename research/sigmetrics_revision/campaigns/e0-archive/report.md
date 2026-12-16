# E0 archive and anchor audit

The pin is `6dbdf3b587231445c0c00a5a56b5169ff7ce819d`. `verify_release.py --sources --archive` checked 39 release evidence files, 1,061 selected measurement/trace files and 71 runtime inputs plus the SDK gitlink. The single manifest mismatch was the input PDF, whose old digest referred to the 21-page predecessor. The digest now identifies the exact 20-page input. The unchanged exporters regenerated the original tables and figures from the pinned archive. The numeric CSV, provenance and TeX outputs matched byte-for-byte. The regenerated PDFs differ in bytes; their plotted inputs are identical.

The independent `audit_archive.py` reads and verifies the referenced point bytes, reconstructs rates from integer packet counts and duration, rejects failed audit gates or losses above PDR, and recomputes medians/ranges over five distinct repetitions. It covered 320 confirmation groups and 1,600 group-run references. Campaign indexes listed 4,967 attempts, including 14 source-censored entries in the main campaign. Source-censored DPDK l2fwd at 512/1024 B and XDP_TX at 1024 B give demonstrated rates and source-limited ceilings. The exact attempt counts are in [attempts.json](attempts.json). The legacy common-load summary records precede the outer verifier's final cleanup flag. Their matching commands and successful status are retained separately and the independent check does not infer a missing boolean.

| Historical anchor | 64 B median Mpps | 1024 B median Mpps | Provenance stage |
|---|---:|---:|---|
| Mixed O2A transfer, main | 3.650693 | 3.584593 | `01-loss-load` at `033c6009` |
| Mixed O2A transfer, same build as copy | 3.650712 | 3.566727 | `e1z-zero-crossing` at `91f0da23` |
| Mixed O2A copy | 3.758728 | 2.414687 | `e1-copy-crossing` at `91f0da23` |
| Native 2 NF | 3.952655 | 3.949480 | `01-loss-load` at `033c6009` |
| XPM ONVM 1 NF | 4.209482 | 4.233901 | `e2-xpm` at `91f0da23` |
| XPM ONVM 2 NF | 4.163840 | 4.187964 | `e2-xpm` at `91f0da23` |
| Corrected PMD 1 NF | 4.004052 | 4.050155 | `e2-pmd-fixed`, ONVM `61ce33a`, DPDK 20.05 with adaptation and TX patch |
| Corrected PMD 2 NF | 4.003708 | 4.073119 | `e2-pmd-fixed`, same patch |

`paper/generated/provenance.json` resolves Table 1 throughput, Table 2 loads and Figs. 5–7 to stage, run ID and SHA-256. `copy-provenance.json` binds Table 3 to distinct binary generations and separately profiled groups. `model-provenance.json`, the registered predictions and `model-test.csv` bind Table 4. `failure-provenance.json` binds 20 unique failure trials to their inputs and traces. The regenerators match the archived result numbers. The historical main/follow-up native 2 NF 64 B difference (3.953 vs 4.23 Mpps with stage/layout differences) precludes interpreting percent-level within-session differences as portable margins. In accordance with the revised one-day scope, the anchors were verified from existing raw acquisitions.

The [platform manifest](../../environment/platform.md) records nine allocated DUT CPUs for O2A/KNI and eight for standalone references. The benchmark uses FCS-inclusive wire frame classes and a further 20 B for Ethernet preamble and inter-frame gap. The generator reports its own measured window, exact controlled offered/received counts and timestamp samples. `active_core_equivalents` describes occupancy with polling, while packet-moving demand describes a different quantity. The local release build, no-NIC tests, recovery subprocess and MTU fixtures do not constitute fresh hardware anchors.
