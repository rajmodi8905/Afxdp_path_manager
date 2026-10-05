# System-efficiency attribution

`collect.py` snapshots pinned process-thread runtime, per-CPU busy/system/IRQ/
softirq ticks, and NET_RX/NET_TX softirq counts across a bounded interval.
Component specifications make expected userspace and kernel ownership
explicit; missing runtime or softirq evidence fails collection.

`summarize.py` combines the existing DUT-wide `perf stat` counters with that
component-attribution artifact and successfully forwarded packet count. It
reports cycles and cache misses per packet, cache-miss rate, context switches
per second and per million packets, active-core equivalents, aggregate CPU
utilization, and userspace/kernel component records.

The summary fails closed if required components have no CPU-time or softirq
evidence. Combined B4 attribution must name the ONVM NFs, native NFs, RX/TX and
compatibility workers, and manager/control thread. KNI attribution additionally
requires KNI and kernel-networking/NAPI work; whole-DUT perf totals alone are
not presented as component attribution.

The KNI kernel component reports total kernel-domain CPU ticks on the declared
DUT CPU set together with explicit networking softirq counts. It is not
mislabelled as isolated `rte_kni` CPU time.
