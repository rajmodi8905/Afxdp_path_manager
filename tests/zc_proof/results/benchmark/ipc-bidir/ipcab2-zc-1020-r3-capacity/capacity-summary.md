# Combined Manager Capacity Test

- Run: `ipcab2-zc-1020-r3`
- Simultaneous generators: `enp193s0f0np0 -> enp129s0f0np0` and `enp193s0f1np1 -> enp129s0f1np1`
- Generator threads: 4 per link; zero delay; burst 32
- Cross-chain mode: `bidir` (A2O native 0 -> service 2; O2A service 1 -> native 1)
- Duration: 20s per frame size; manager: release, busy-wait, zero-copy

| Wire frame | P0 offered Mpps | P0 manager RX Mpps | P0 manager TX Mpps | P0 TX Gb/s* | P0 pipeline drops | P0 NIC out-of-buffer | P1 offered Mpps | P1 manager RX Mpps | P1 manager TX Mpps | P1 TX Gb/s* | P1 TX drops | P1 NIC out-of-buffer |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1024 | 5.871 | 0.800 | 1.790 | 14.605 | 1035897 | 101056392 | 5.335 | 2.971 | 0.742 | 6.054 | 0 | 46843682 |

\* Manager bit rate uses AF_XDP descriptor bytes and excludes Ethernet FCS/preamble/IFG.

- Port 0 maximum observed: 1.790 Mpps (1024-byte wire frames), 14.605 Gb/s (1024-byte wire frames).
- Port 1 maximum observed: 0.742 Mpps (1024-byte wire frames), 6.054 Gb/s (1024-byte wire frames).

A zero-drop row is a lower bound if the generator did not exceed manager capacity. A row with sustained offered traffic above manager TX and corresponding RX/TX/NF/kernel drops identifies saturation. Inspect the CSV and per-frame raw files before calling a value the absolute manager ceiling.
