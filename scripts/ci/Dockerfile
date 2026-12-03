FROM ubuntu:22.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates git clang llvm pkg-config libelf-dev \
    zlib1g-dev libpcap-dev libbpf-dev libnuma-dev python3 m4 shellcheck \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --branch v1.6.3 --depth 1 https://github.com/xdp-project/xdp-tools.git /tmp/xdp-tools \
    && make -C /tmp/xdp-tools -j2 libxdp PREFIX=/usr \
    && make -C /tmp/xdp-tools libxdp_install PREFIX=/usr \
    && ldconfig
RUN useradd --create-home builder
USER builder
WORKDIR /home/builder
ARG SOURCE_REF=final-manager-release
RUN git clone --recursive --branch final-manager-release https://github.com/rajmodi8905/Afxdp_path_manager.git source \
    && git -C source fetch origin "$SOURCE_REF" \
    && git -C source checkout --detach FETCH_HEAD \
    && git -C source submodule update --init --recursive
WORKDIR /home/builder/source
RUN make -C dpdk config T=x86_64-native-linuxapp-gcc O=x86_64-native-linuxapp-gcc \
    && make -C dpdk O=x86_64-native-linuxapp-gcc -j4 RTE_DEVEL_BUILD=n \
       CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
       CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n \
    && make build && make test && make analysis
RUN python3 -O analysis/results.py --check \
    && python3 -O analysis/ab_results.py --check \
    && shellcheck -x -P SCRIPTDIR scripts/*.sh
