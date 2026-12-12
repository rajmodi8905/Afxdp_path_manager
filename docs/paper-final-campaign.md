# Final paper campaign

This is the measurement campaign behind the paper in `paper/`. It reruns three
of the review experiments on one build of this branch, with the fixes the
end-to-end review asked for, on an isolated host.

| Stage | Driver | Cases | What it measures |
|---|---|---|---|
| `matched` | `bench/review/matched_baselines.py` | 32 | Our manager (native and ONVM chains) against stock OpenNetVM over DPDK's mlx5 driver and over DPDK's AF_XDP driver, chain lengths 1–4, 64 and 1024 B, same eight DUT CPUs and one queue |
| `loss-load` | `bench/review/ndrpdr.py` | 32 | Eight systems (ours native, ours ONVM, ours O2A crossing, KNI crossing, stock OpenNetVM, FLASH one-NF, XDP_TX, DPDK l2fwd) at 64, 128, 512 and 1024 B |
| `chains` | `bench/review/chains.py` | 22 | Native, ONVM and mixed (crossing) chains of 1–4 NFs at 64 and 1024 B |

Each case is an RFC 2544-style search for NDR (zero loss) and PDR
(≤0.1% loss): 5 s survey runs, then five fresh 30 s confirmation runs at 98%
of the survey rate. Latency is measured in five more 30 s runs at 10%, 50%
and 90% of the confirmed PDR. Reports give the median of the five runs and
their min–max range (for five runs that range covers the median with
probability 93.75%); nothing is labelled a 95% confidence interval.

## What changed since the review campaign

- **Generator e-switch learning (F1).** The BlueField cards forward through an
  OVS bridge that ages MAC addresses after 300 s. Paths that return on a
  different port than they enter (O2A and KNI) were flooded through the
  card's ARM cores at about 0.19 Mpps. `bench/common/dpu_mac_learning.py`
  now sends three rounds of learning frames (ethertype 0x88b6) from every
  generator and DUT port before each point, for every system.
- **Latency anchors.** Latency is anchored to the confirmed PDR, not the NDR,
  whose search was unstable at 64 B.
- **Host isolation (F6).** See below.
- **NF restart race.** The manager now waits until both port-1 datapath
  threads have passed two loop epochs before freeing a stopped NF's rings
  (`onvm_combined_control.c`). The earlier build crashed once in six NF kills.
- **Stock OpenNetVM over AF_XDP** needs two adapter changes on this host
  (`bench/baselines/onvm_af_xdp/initialization.c`): requested checksum
  offloads are masked to what the AF_XDP driver supports, and ONVM's packet
  pool uses page-aligned 4 KiB objects so no fill buffer crosses an IOMMU page.

## Host isolation

Applied once for the whole campaign by `bench/common/host_isolation.py apply
--measure 1-31 --housekeeping 0` and undone by the campaign unit's
`ExecStopPost` (`host_isolation.py restore`):

- frequency boost off, `performance` governor and no C-state deeper than C1
  on CPUs 1–31;
- `system.slice`, `user.slice` and `init.scope` confined to CPU 0 at runtime
  (`systemctl set-property --runtime`, so nothing survives a reboot);
- per point, `capacity_support.prepare` also pauses irqbalance, moves every
  movable interrupt that is not a DUT NIC queue off the benchmark CPUs, and
  restores all of it afterwards.

No kernel parameter, boot option or service was changed. Desktop and other
users' services keep running, on CPU 0.

To restore the host by hand if the unit was killed without its stop hook:

```bash
sudo python3 -I /var/lib/pr1-final/host_isolation.py restore --state /var/lib/pr1-final/host-isolation.json
```

## Running it

`bench/review/paper_final.py` runs the stages in order as root, each
qualified first. A stage stops the sequence if it does not complete. If a
driver stops on its own (not on a stop request), the sequencer resumes it up
to twice (`--retries`). Point directories the driver attempted but never
recorded are kept unchanged under `unrecorded-attempts/`; they are never
measurement data. Every retry, with the driver's error and the moved
directories, is logged in `sequence-status.json`.

```bash
sudo systemd-run --unit=pr1-paper-final --slice=afxdpbench.slice \
  -E SUDO_UID=$(id -u) -E PYTHONDONTWRITEBYTECODE=1 -p TimeoutStopSec=900 \
  -p "ExecStopPost=/usr/bin/python3 -I /var/lib/pr1-final/host_isolation.py restore --state /var/lib/pr1-final/host-isolation.json" \
  --working-directory="$PWD" /usr/bin/python3 bench/review/paper_final.py \
  --base "$PWD/bench/results/<campaign>" --generator <inputs>/bench_capacitygen \
  --baseline bench/.build/onvm_af_xdp --sdk <dpdk-20.05>
```

`SUDO_UID` lets root git read this user-owned checkout. To stop at the next
point boundary: `sudo systemctl kill --kill-who=main -s TERM pr1-paper-final`.

## Turning records into the paper's numbers

```bash
python3 paper/analysis/make_paper_data.py bench/results/<campaign> paper/generated
```

Only points that pass correctness, cleanup and error checks are used.
