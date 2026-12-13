# Local build-check image for the XPM (AF_XDP / ONVM path manager) repository.
# Reproduces README.md "Building" (paper-final 6013cfa) on Ubuntu 22.04 x86_64:
#   * toolchain from Ubuntu apt (GCC 11.4, Clang/LLVM 14, libbpf-dev 0.5.0)
#   * libxdp 1.6.3 from the xdp-tools v1.6.3 tag
#   * the manager's DPDK 20.05 SDK at the repo's pinned submodule commit,
#     built with legacy make exactly as the README says (cached here)
#   * the stock-ONVM-over-AF_XDP baseline's pristine DPDK 20.05 SDK with the
#     bench/baselines/onvm_af_xdp/setup.sh configuration (net_af_xdp + mlx5)
# Only official upstream sources are fetched: DPDK/dpdk tag v20.05, the pinned
# submodule commit from the submodule URL, and xdp-tools tag v1.6.3. Every
# fetched commit is verified against its expected hash.
#
# Build (from this directory, ~1 h under Rosetta, once):
#   docker build --platform linux/amd64 -t xpm-buildcheck:latest .
# Use: ./buildcheck.sh <worktree>   or   ./buildcheck.sh --baseline-dpdk <worktree>

FROM --platform=linux/amd64 ubuntu:22.04@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# README.md package list, minus host-only runtime tools (linux-headers/tools for
# the running kernel, ethtool, iproute2, ping, tcpdump), plus git/patch/ca-certs.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential ca-certificates git clang llvm pkg-config libelf-dev \
        zlib1g-dev libpcap-dev libbpf-dev libnuma-dev python3 m4 patch \
    && rm -rf /var/lib/apt/lists/*

# libxdp 1.6.3 (README: "Build libxdp 1.6.3 rather than relying on the older
# distribution package"; the system libbpf-dev 0.5.0 supplies libbpf).
ARG XDP_TOOLS_TAG=v1.6.3
ARG XDP_TOOLS_COMMIT=8fbad9f0af621a22aa87ff2520b3735915b1f0fd
RUN git clone -q --branch "$XDP_TOOLS_TAG" --depth 1 \
        https://github.com/xdp-project/xdp-tools.git /usr/src/xdp-tools \
    && test "$(git -C /usr/src/xdp-tools rev-parse HEAD)" = "$XDP_TOOLS_COMMIT" \
    && make -C /usr/src/xdp-tools -j"$(nproc)" libxdp PREFIX=/usr \
    && make -C /usr/src/xdp-tools libxdp_install PREFIX=/usr \
    && ldconfig \
    && test "$(pkg-config --modversion libxdp)" = 1.6.3 \
    && test "$(pkg-config --modversion libbpf)" = 0.5.0

# Builds run as an ordinary user, as the README requires.
RUN useradd --create-home --uid 1000 builder \
    && install -d -o builder -g builder /opt/xpm /work

# ---- Manager SDK: pinned submodule commit, README legacy-make build ---------
# The gitlink pins 51e8337 in https://github.com/HarshDhru23/dpdk.git; it is
# upstream v20.05 (e2a2344) plus docs/dpdk-sdk.patch (VFIO + lib/ldflags.txt).
ARG DPDK_UPSTREAM_URL=https://github.com/DPDK/dpdk.git
ARG DPDK_UPSTREAM_TAG=v20.05
ARG DPDK_UPSTREAM_COMMIT=e2a234488854fdeee267a2aa582aa082fce01d6e
ARG DPDK_SUBMODULE_URL=https://github.com/HarshDhru23/dpdk.git
ARG DPDK_PINNED_COMMIT=51e83370924aca9b912c521500a3e6f06e4b7f71
ARG SDK_TARGET=x86_64-native-linuxapp-gcc
USER builder
RUN git init -q /opt/xpm/dpdk-sdk \
    && cd /opt/xpm/dpdk-sdk \
    && git fetch -q --depth 2 "$DPDK_SUBMODULE_URL" "$DPDK_PINNED_COMMIT" \
    && git checkout -q --detach "$DPDK_PINNED_COMMIT" \
    && test "$(git rev-parse HEAD)" = "$DPDK_PINNED_COMMIT" \
    && test "$(git rev-parse HEAD^)" = "$DPDK_UPSTREAM_COMMIT" \
    && git remote add origin "$DPDK_SUBMODULE_URL"
WORKDIR /opt/xpm/dpdk-sdk
RUN make config T=x86_64-native-linuxapp-gcc O="$SDK_TARGET" \
    && make O="$SDK_TARGET" -j"$(nproc)" RTE_DEVEL_BUILD=n \
        CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
        CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n \
    && test -f "$SDK_TARGET/.config" -a -f "$SDK_TARGET/lib/librte_eal.a" \
    && test -z "$(git status --porcelain --untracked-files=no)"

# ---- Baseline SDK: pristine v20.05 with the setup.sh configuration ----------
# bench/baselines/onvm_af_xdp/setup.sh: dpdk_revision=e2a2344, target
# x86_64-afxdp-onvm-linuxapp-gcc, net_af_xdp=y, mlx5=y (needs rdma-core),
# built with RTE_DEVEL_BUILD=n EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error.
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libibverbs-dev \
    && rm -rf /var/lib/apt/lists/*
USER builder
ARG BASELINE_TARGET=x86_64-afxdp-onvm-linuxapp-gcc
RUN git init -q /opt/xpm/baseline-dpdk \
    && cd /opt/xpm/baseline-dpdk \
    && git fetch -q --depth 1 "$DPDK_UPSTREAM_URL" "refs/tags/$DPDK_UPSTREAM_TAG" \
    && git checkout -q --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "$DPDK_UPSTREAM_COMMIT" \
    && git remote add origin "$DPDK_UPSTREAM_URL" \
    && git config user.name buildcheck && git config user.email buildcheck@localhost
COPY --chown=builder:builder image/baseline_config.py /opt/xpm/bin/baseline_config.py
WORKDIR /opt/xpm/baseline-dpdk
RUN make config T=x86_64-native-linuxapp-gcc O="$BASELINE_TARGET" \
    && python3 /opt/xpm/bin/baseline_config.py "$BASELINE_TARGET/.config" \
    && RTE_DEVEL_BUILD=n make O="$BASELINE_TARGET" -j"$(nproc)" \
        EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error \
    && test -f "$BASELINE_TARGET/lib/librte_pmd_af_xdp.a" \
    && test -f "$BASELINE_TARGET/lib/librte_pmd_mlx5.a" \
    && test -z "$(git status --porcelain --untracked-files=no)"

# ---- Manifest and check runner (cheap layers; edit freely) ------------------
USER root
RUN { echo "image_built_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
      echo "base=ubuntu:22.04@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb (linux/amd64)"; \
      echo "gcc=$(gcc -dumpfullversion) clang=$(clang -dumpversion) make=$(make --version | head -1 | awk '{print $3}')"; \
      echo "libbpf=$(pkg-config --modversion libbpf) ($(dpkg-query -W -f='${Version}' libbpf-dev)) libxdp=$(pkg-config --modversion libxdp) (xdp-tools $XDP_TOOLS_TAG $XDP_TOOLS_COMMIT)"; \
      echo "linux-libc-dev=$(dpkg-query -W -f='${Version}' linux-libc-dev) libibverbs-dev=$(dpkg-query -W -f='${Version}' libibverbs-dev)"; \
      echo "manager_sdk=/opt/xpm/dpdk-sdk $DPDK_PINNED_COMMIT target=$SDK_TARGET"; \
      echo "baseline_sdk=/opt/xpm/baseline-dpdk $DPDK_UPSTREAM_COMMIT target=$BASELINE_TARGET"; \
      echo "machine_cflags=-march=native => $(gcc -march=native -Q --help=target | awk '$1=="-march="{print $2}') (emulated CPU; server is AMD EPYC 7302/znver2)"; \
    } > /opt/xpm/MANIFEST
ENV XPM_SDK=/opt/xpm/dpdk-sdk XPM_SDK_TARGET=x86_64-native-linuxapp-gcc \
    XPM_SDK_COMMIT=51e83370924aca9b912c521500a3e6f06e4b7f71 \
    XPM_BASELINE_SDK=/opt/xpm/baseline-dpdk \
    XPM_BASELINE_TARGET=x86_64-afxdp-onvm-linuxapp-gcc \
    XPM_BASELINE_COMMIT=e2a234488854fdeee267a2aa582aa082fce01d6e
COPY --chmod=755 image/xpm-check /opt/xpm/bin/xpm-check
LABEL org.opencontainers.image.title="xpm-buildcheck" \
      org.opencontainers.image.description="Ubuntu 22.04 + libxdp 1.6.3 + cached DPDK 20.05 SDKs for XPM build checks"
USER builder
WORKDIR /work
ENTRYPOINT ["/opt/xpm/bin/xpm-check"]
