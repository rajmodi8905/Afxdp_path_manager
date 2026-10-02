# DPDK 20.05 KNI compatibility baseline

This baseline builds the pristine DPDK v20.05 KNI kernel source at
`e2a234488854fdeee267a2aa582aa082fce01d6e` against the running kernel.
It never installs a package, library, module, or kernel. The source snapshot,
compatibility patch, module, smoke app, checksums, kernel release, and vermagic
are recorded in `bench/.build/kni_bridge/build-manifest.json`.

The patch is limited to kernel API compatibility:

- `get_user_pages_remote()` signatures through Linux 6.5 and removal of the
  redundant private `FOLL_TOUCH` flag;
- dedicated netdev MAC helpers required by const `dev_addr`;
- the Linux 5.18 `netif_rx_ni()` removal; and
- the Linux 6.8 `strlcpy()` removal.

It does not change KNI queues, copies, batching, threading, or packet logic.

Build as an ordinary user:

```bash
bench/baselines/kni_bridge/setup.sh
```

Run the transactional acceptance gate as root:

```bash
sudo bench/baselines/kni_bridge/run.sh \
  --output bench/results/stage13-kni-accepted
```

The gate refuses a pre-existing `rte_kni` module or `amma_kni0` interface,
loads only its checksummed module, creates one software-only KNI interface,
and enqueues one controlled Ethernet frame with `rte_kni_tx_burst()`.
Acceptance requires the Linux netdev RX packet and byte counters to advance.
The compatibility gate records the KNI drop counter but does not turn it into
a performance claim; Stage 14 evaluates loss on the complete baseline. The app
then releases the netdev and the trap unloads only the module loaded by this
run. No physical interface or route is modified.
