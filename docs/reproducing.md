# Reproducing the evidence

The maintained release separates scalar reanalysis from acquisition. The
historical harness and sequenced generator remain pinned in Git at
`b9fc0be` (`cross-chain-communication`); this document gives exact entry points
rather than implying the 96-row CSV can regenerate missing hardware evidence.
Use a separate checkout so it cannot switch or overwrite your release tree.

## Local reanalysis

```bash
make analysis                     # final matrix, A/B, new hardware records
make test                         # C ownership tests, Python regressions
make verify-release               # opt-in frozen release source manifest
python3 -O analysis/results.py --check
python3 -O analysis/ab_results.py --check
```

`results/runs.csv` and `results/final_results.csv` retain the original matrix.
`results/ab/` contains the original 24 JSON scalar points with source paths and
SHA-256 digests in its manifest; `results/ab_results.csv` is computed from them.
This addition does not retrospectively make A/B points part of the final 96-run
campaign. Historical bidirectional CSVs, frame audits and failed copy-build
outcomes are retained separately under `results/bidirectional/`.

The previously missing FLASH verification file is now tracked at
`results/verification/flash-one-queue-20261202.json`. Its SHA-256 must match
`0d26c6624c47ceb76f19d2c965c21ed1677074e3770c00e9ce4241ef06b0fd6c`;
`make analysis` verifies that. It is a scalar acquisition verification record,
not the full packet identities/latency samples it originally audited.

## Pinned SDK without relying on a personal fork

The gitlink is `51e83370924aca9b912c521500a3e6f06e4b7f71` in the public
`HarshDhru23/dpdk` fork. It has exactly one patch over upstream DPDK 20.05
`e2a234488854fdeee267a2aa582aa082fce01d6e`: enable VFIO and export legacy
application linker flags as `lib/ldflags.txt`. The exact patch is retained as
[dpdk-sdk.patch](dpdk-sdk.patch). If the fork disappears, reconstruct its tree:

```bash
git clone https://github.com/DPDK/dpdk.git /tmp/dpdk-reconstructed
git -C /tmp/dpdk-reconstructed checkout --detach e2a234488854fdeee267a2aa582aa082fce01d6e
git -C /tmp/dpdk-reconstructed apply "$PWD/docs/dpdk-sdk.patch"
# Run the README SDK build commands with -C /tmp/dpdk-reconstructed.
# Then: RTE_SDK=/tmp/dpdk-reconstructed make build
```

Applying the patch reproduces the source tree, not its commit identity. Moving
the remote under a project organization requires that organization's ownership;
this PR documents the dependency and removes that availability dependency from
source reconstruction without inventing an organization-owned fork.

## Fresh container build

The Dockerfile installs dependencies in Ubuntu 22.04, builds libxdp v1.6.3,
clones the repository recursively, selects `SOURCE_REF`, builds a fresh SDK
with the README output directory/options, then runs build, tests, analysis,
optimized-Python checks and shellcheck. It builds as an ordinary container
user. It needs no NIC, hugepage mount or privileged container:

```bash
docker build --progress plain --build-arg SOURCE_REF=final-manager-release \
  -f scripts/ci/Dockerfile . 2>&1 | tee /tmp/afxdp-clean-build.log
```

Use `set -o pipefail` before piping to tee if using the command's exit status.
CI supplies the exact event commit as `SOURCE_REF` so future fixes are tested
without enforcing the frozen release hash check.

## Historical hardware harness and generator

```bash
git clone https://github.com/rajmodi8905/Afxdp_path_manager.git /tmp/afxdp-eval
cd /tmp/afxdp-eval
git checkout --detach b9fc0be
# The archival .gitmodules still names upstream; use the fork containing its patch.
git config submodule.dpdk-1.8.0.url https://github.com/HarshDhru23/dpdk.git
git submodule update --init --recursive
# Install libxdp/libbpf and build the manager SDK as in the release README.
make -C dpdk config T=x86_64-native-linuxapp-gcc O=x86_64-native-linuxapp-gcc
make -C dpdk O=x86_64-native-linuxapp-gcc -j2 RTE_DEVEL_BUILD=n \
  CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
  CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
./scripts/build_combined_release.sh
# A separate SDK target enables mlx5 on the GENERATOR only; needs rdma-core.
sudo apt-get install -y libibverbs-dev libmlx5-dev
GENERATOR_DPDK_ONLY=1 JOBS=2 ./bench/generator/build_pktgen.sh
make -e -C bench/generator/capacitygen \
  RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-generator-linuxapp-gcc \
  CONFIG_RTE_LIBRTE_MLX5_PMD=y
```

The custom sequenced source is `bench/generator/capacitygen/main.c`, not stock
Pktgen. Its header ABI is `bench/common/bench_packet.h` in the archive. All
build/run commands below refer to this detached archival checkout; adjust
`bench/config/amma.env` and copy a published configuration before running on
another host. Inspect the archived preflight and README first. The harness
changes dedicated NIC/IRQ/hugepage/governor/PAUSE state and verifies restoration.
Never use the management interface. Hold the single hardware lock across a run.

Correctness gates for all four routes, with full two-plus-two NF boundaries:

```bash
for mode in off a2o o2a bidir; do
  sudo flock -n bench/results/.paper-hardware.lock env \
    AFXDP_CORE_LIST=23-31 AFXDP_EAL_MASTER_CORE=24 AFXDP_MANAGER_CORE=23 \
    AFXDP_NATIVE_NF_CORES=26,27 AFXDP_ONVM_NF_CORES=30,31 \
    AFXDP_NATIVE_CHAIN=simple_forward,simple_forward AFXDP_CROSSCHAIN_MODE="$mode" \
    AFXDP_A2O_AFTER_NATIVE=1 AFXDP_A2O_TARGET_SERVICE=1 \
    AFXDP_O2A_AFTER_SERVICE=2 AFXDP_O2A_TARGET_NATIVE=0 \
    ./scripts/run_combined_traffic_gate.sh
done
```

To measure the CURRENT release rather than archival binaries, point the runner
at the release's built executables with `BENCH_MANAGER_BINARY`, `BENCH_BPF_OBJECT`
and `BENCH_IMPLEMENTATION_ROOT`. The implementation root also locates the
unchanged NF binaries and records executable provenance. Example ONVM point
using the historical one-queue configuration:

```bash
release=/absolute/path/to/maintained-release
config="$PWD/bench/published/capacity-2026-12-01/preparation/single-queue-limit.env"
sudo flock -n bench/results/.paper-hardware.lock env BENCH_CAPACITY_MODE=1 BENCH_NATIVE_NFS=2 \
  BENCH_CONFIG="$config" BENCH_IMPLEMENTATION_ROOT="$release" \
  BENCH_MANAGER_BINARY="$release/onvm/onvm_mgr/build/onvm_mgr_combined" \
  BENCH_BPF_OBJECT="$release/onvm/onvm_mgr/afxdp/af_xdp_kern.o" \
  python3 bench/paper/run_point.py --variant combined_manager_onvm_only \
  --frame-size 64 --offered-pps 100000 --duration 30 --repetition 1 \
  --output bench/results/reproduction/onvm-64-low-r1
```

`combined_manager_native_only` selects the native isolated path. For
`zero_copy_ipc_o2a`, use the paired configuration (nine DUT cores 23–31,
ten generator queues, master 22, reassigned TX worker) retained in the
acquisition inputs. It is NOT equivalent to the standalone source layout.
`bench/zerocopy/campaign.py` records that protocol and its required frozen
inputs; it is an amma-specific acquisition runner, not a portable `run-all`
script. Re-running a whole campaign needs preparation of those inputs and the
historical baseline builds. The complete earlier acquisition state is not
tracked, so the release makes no claim that a single command reproduces all
96 observations on an arbitrary host.

The A/B protocol is pinned at `tests/zc_proof/bench/zc_ab_run.sh`, the
bidirectional protocol at `tests/zc_proof/bench/zc_ipc_ab.sh`. These scripts
contain historical absolute checkout paths. Recreate the exact two revisions
(`cc8b53a`, `be49d2e`) and edit those paths in a COPY of the scripts; do not
run them blindly against occupied output paths. Their rates, repetitions,
size sets, generator and chain boundaries are documented in archival
`results.md` §§7–8. Copy-build bidirectional attempts fail ownership checks;
they must remain failed evidence rather than performance baselines.

## Raw data publication

`results/provenance.json` records the server directories and verification hashes.
The server has the original raw generator bitmaps, latency samples, perf and
restoration records; selected points and compact archival snapshots exist in
Git. The three complete campaign directories and the full raw A/B runs have been
packaged locally, zstd-integrity checked and SHA-256 recorded in
`results/raw-artifact-bundles.json`. The bundles are staged under
`/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-review-artifact/`
(ignored by Git). A third bundle retains all new hardware records, including
preliminary and failed attempts, frozen inputs and eight gate logs.
A DOI archive has **not** been published. A Zenodo deposit requires an
account, dataset license/metadata and an immutable deposit; no DOI is fabricated
and no scalar-only archive is presented as the full artifact. Until a complete
raw bundle is uploaded, verified and linked, paper artifact reproducibility
remains incomplete. See the review status for the acquisition/publication gaps.
