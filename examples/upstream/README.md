# Unmodified upstream openNetVM NFs (experiment E5)

Three NFs from upstream openNetVM, vendored without source changes, so that a
combined XPM chain can run ONVM NFs that do real per-packet work instead of
the stock forwarders (`examples/simple_forward`, `examples/bridge`).

- Upstream: <https://github.com/sdnfv/openNetVM>, commit
  `61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d` (2020-10-16). This is the
  DPDK 20.05-era commit pinned in `bench/third_party/versions.lock` and
  `bench/baselines/onvm_af_xdp/setup.sh`.
- The `.c` and `.h` files below are byte-identical to that commit,
  upstream license headers included. `tests/test_e5_real_nfs.py` checks
  these hashes.

| File | Upstream path | SHA-256 | Git blob |
|---|---|---|---|
| `payload_scan/payload_scan.c` | `examples/payload_scan/payload_scan.c` | `5886cf0831de3576079da974dcf0658bf15ba5a534fb4c03d66f6f7ca0b7142d` | `ff98c56dc5c290d339bbb1f2090c301059db6faf` |
| `aes_encrypt/aesencrypt.c` | `examples/aes_encrypt/aesencrypt.c` | `c9c513de0cc25df6ecc1b5fc9212f8cac9ed9fa8b24a776b1eb19d2cb55a309b` | `6b8241cfefc2310ce633c48d10eaa9547e87f891` |
| `aes_encrypt/aes.c` | `examples/aes_encrypt/aes.c` | `b7ed7d84ee04655f0d6f729b0b6921d916b0056830511c280ae1bfedbaa29704` | `4b9c99ac1369893bdd88f878120c7d33075fc55a` |
| `aes_encrypt/aes.h` | `examples/aes_encrypt/aes.h` | `331b30c84dfd006c5a38f649a078d8f1bcb193ccac9ae52826608e6109fc6065` | `4d4df3ab6296ad4e5fb85d8e4cf771e51c8205ca` |
| `nf_router/nf_router.c` | `examples/nf_router/nf_router.c` | `fbbae3d082b31e55ad0c88e24543f5b916d5921ad890cce3808690151d788850` | `d5ffde61a7805a8852cfd709092eb00128dcbba5` |

Everything else in this directory is new build glue:

- `*/Makefile`: the upstream Makefiles with this repository's library paths
  (`onvm/*/build/lib/*.a`) and `-fcommon`, as in `examples/simple_forward`.
- `onvm_nf_exec.sh`, `*/<nf>.sh`: launchers that add NF arguments (below).

## The chain

| ONVM service | NF | Arguments | Work per packet |
|---|---|---|---|
| 1 | `payload_scan` | `-i -s E5-BLOCK` | `strstr` over the UDP payload; a hit drops the packet (IPS-style signature drop) |
| 2 | `aes_encrypt` | `-d 3` | AES-256-CTR over the whole UDP payload, in place |

`BENCH_E5_SECOND_NF=nf_router` replaces the encryption with upstream's router
(`-f nf_router/route.conf`), which looks up the destination address in a list
and names the next service. That chain has no expensive NF, and the payload
stays cleartext. Both chains end in two native flow monitors.

The scan runs first, on cleartext; then the payload is encrypted. Both NFs
need only the NF start, ready and stop control messages, which XPM's
manager serves.

## Upstream NFs that cannot run unmodified on XPM

`firewall`, `flow_tracker` and `load_balancer` compile and link against
this repository's ONVM library, but they cannot run on the XPM manager:

- `firewall` calls `onvm_nflib_request_lpm()`, which sends
  `MSG_REQUEST_LPM_REGION` (7) and waits in a `sleep(1)` loop until the
  manager has created the LPM table.
- `flow_tracker` and `load_balancer` call `onvm_ft_create()`. In a
  secondary process this calls `onvm_nflib_request_ft()`, which sends
  `MSG_REQUEST_FT` and waits the same way.

`process_messages()` in `onvm/onvm_mgr/afxdp/onvm_combined_control.c`
handles only `MSG_NF_STARTING`, `MSG_NF_READY` and `MSG_NF_STOPPING`. For
any other message it logs `unsupported ONVM control message` and returns
the message to the pool. The NF then waits forever and the manager's
readiness wait times out. Running these NFs needs those two handlers in
the manager. That is a manager change, not an NF change, and E5 does not
make it.

## Why E5 needs IPv4/UDP traffic

The benchmark frames (`include/bench_packet.h`, EtherType `0x88b5`) carry no
IP header. Upstream `onvm_pkt_ipv4_hdr()` checks only the version nibble of
the byte after the Ethernet header. The first byte of the benchmark magic,
`0x41`, therefore parses as an IPv4 header with IHL 1. Its "protocol" is
the low byte of the hop count and its "addresses" are timestamp bits. On
these frames `payload_scan` would drop everything, and `aes_encrypt` would
forward everything untouched. E5 therefore sends IPv4/UDP frames from
`bench/manager/combined/e5_check.py`. pointgen and capacitygen have no
IPv4 mode, so E5 is a correctness run (AF_PACKET, low rate). A throughput
E5 needs an IPv4/UDP mode in the DPDK generator first.

## Upstream behaviour the E5 traffic accounts for

- `payload_scan` copies `-s` with `malloc(strlen(s))` + `strcpy`, which
  writes one byte past the allocation. glibc's smallest chunk (24 usable
  bytes) absorbs this for signatures of up to 23 characters, and the
  harness enforces that limit.
- `strstr` reads up to the first NUL, so every E5 payload is printable
  ASCII ending in exactly one NUL. Without that NUL the scan could read
  past the frame into stale UMEM bytes.
- `aes_encrypt` resets the IV for every packet, so every payload is XORed
  with the same keystream. It also leaves the UDP checksum unchanged, so
  E5 sends checksum 0.

## Build

As the repository user, after `make build`:

```sh
export RTE_SDK=$PWD/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc
make -C examples/upstream/payload_scan CONFIG_RTE_LIBRTE_MLX5_PMD=n
make -C examples/upstream/aes_encrypt CONFIG_RTE_LIBRTE_MLX5_PMD=n
```

`make test` (`tests/test_e5_real_nfs.py`) builds both out of tree whenever
the SDK and the ONVM libraries are present.

## Manager and launcher interface

- `AFXDP_ONVM_NF_BINARIES="1=/abs/a,2=/abs/b"` selects the executable for
  each ONVM service id. Unlisted ids, and an unset or empty variable, keep
  the stock forwarders. A malformed list, an id outside `1..L`, a repeated
  id, or a relative path fails manager start-up. The manager logs each
  override as `ONVM service <id> NF binary override: <path>`.
- The manager's argv for an NF is fixed: `-- -r <id> -- [-d <id+1>] -p
  4294967295`, with no `-d` on the last stage. `onvm_nf_exec.sh` (reached
  through `payload_scan/payload_scan.sh` and `aes_encrypt/aes_encrypt.sh`)
  appends the words of `AFXDP_ONVM_NF_ARGS_<id>` and then `exec`s the
  unmodified binary. The NF keeps the manager's PID and its log
  descriptors. getopt keeps the last value of a repeated option.

## Running E5

On the DUT/generator host, as root, with the NFs built:

```sh
BENCH_E5_REAL_NFS=1 bench/manager/combined/run.sh \
    --duration 10 --rate-pps 100 --frame-size 64 --warmup 0
```

This sets the two variables above for the 2 + 2 combined o2a chain
(ingress, `payload_scan`, `aes_encrypt`, then two native `simple_forward`
stages, egress). It sends 8
round-robin flows (source `198.18.0.1`-`.8`, destination `0.0.0.1`, a
martian that Linux never routes); flows 2 and 5 carry the signature. It
writes `e5/` (manifest, captured frames) and `e5-summary.json`.
`BENCH_E5_SIGNATURE` changes the signature. The run passes only if all of
the following hold:

- every frame of flows 0, 1, 3, 4, 6 and 7 arrives exactly once;
- no frame of flows 2 or 5 arrives;
- IPv4/UDP headers are unchanged, and only the MAC reflection on egress
  differs;
- each payload equals the plaintext XORed with the upstream AES-256-CTR
  keystream (computed by an independent Python AES);
- the manager log shows both overrides and both services READY.
