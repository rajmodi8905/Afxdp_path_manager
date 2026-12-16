# Draft wording note: KNI as historical reference only (do not edit paper sources)

Proposed replacement for the KNI comparison framing (Sec. 7 and Discussion). For the authors to edit:

> As a historical reference we also measured the exception path that ONVM deployments used before DPDK 23.11: KNI from DPDK 20.05, with kernel forwarding and physical recirculation into the native chain. KNI was removed in DPDK 23.11 [DPDK 23.11 release notes, "Removed Items"], so this result describes that legacy deployment only and is not a comparison with a maintained exception path. Its modern replacement (virtio-user with vhost-net) was not measured. [The measured ratio] applies to this KNI layout, where one DPDK worker runs two logical steps, and should not be generalised to current DPDK.

Notes for the authors:
- Keep the KNI numbers, but drop "outperforms the conventional approach" phrasing. Name the legacy layout explicitly.
- Contemporary references in this revision: vanilla single-NF FLASH (measured), DPDK 24.11 net_af_xdp testpmd (prepared, blocked on the amma libbpf install, see `dpdk2411-reference.md`), and FLASH multi-NF (blocked for vanilla FLASH, see `flash-chain-feasibility.md`). Do not cite the blocked ones as results.
- Source for the removal: https://doc.dpdk.org/guides-23.11/rel_notes/release_23_11.html#removed-items
