#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -Eeuo pipefail
[[ $# == 3 ]] || { echo "Usage: $0 generator|xdpsock|modern|socket-audit DPDK_SDK BUILD_ROOT"; exit 64; }
mode=$1 sdk=$(realpath "$2") build=$(realpath -m "$3")
repo=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$build"
case "$mode" in
    socket-audit)
        gcc -shared -fPIC -O2 -Wall -Wextra -Werror -o "$build/socket-audit.so" "$repo/bench/baselines/hardware_reference/socket_audit.c" -ldl
        sha256sum "$build/socket-audit.so"
        ;;
    generator)
        make -j2 -C "$repo/bench/generator/capacitygen" RTE_SDK="$sdk" RTE_TARGET=x86_64-generator-linuxapp-gcc
        sha256sum "$repo/bench/generator/capacitygen/build/bench_capacitygen" "$sdk/x86_64-generator-linuxapp-gcc/app/testpmd"
        ;;
    xdpsock)
        mkdir -p "$build/xdpsock"
        cd "$build/xdpsock"
        curl -fsSL --retry 3 --max-time 60 https://raw.githubusercontent.com/torvalds/linux/v5.15/samples/bpf/xdpsock_user.c -o xdpsock_user.c
        curl -fsSL --retry 3 --max-time 60 https://raw.githubusercontent.com/torvalds/linux/v5.15/samples/bpf/xdpsock.h -o xdpsock.h
        sha256sum -c <<'HASHES'
e72bfe689d5861484924d8d3d6f259db8e015693fab131ab85fa53ae7574035e  xdpsock_user.c
900677563589e1bfc1a277a5f80ed34e8c4b687eb7d9a73b6e06702ba6fb1aa5  xdpsock.h
HASHES
        if [[ ! -f /usr/include/sys/capability.h && ! -f /usr/include/$(gcc -dumpmachine)/sys/capability.h ]]; then
            apt-get download libcap-dev=1:2.44-1ubuntu0.22.04.3
            dpkg-deb -x libcap-dev_*_amd64.deb libcap-dev
        fi
        gcc -O2 -g -Wno-deprecated-declarations -Ilibcap-dev/usr/include -Ilibcap-dev/usr/include/$(gcc -dumpmachine) \
            xdpsock_user.c -o xdpsock -lbpf -lelf -lz -lpthread -l:libcap.so.2
        sha256sum xdpsock
        ;;
    modern)
        cd "$build"
        if [[ ! -d dpdk-24.11/.git ]]; then git clone --depth 1 --branch v24.11 https://github.com/DPDK/dpdk.git dpdk-24.11; fi
        cd dpdk-24.11
        [[ $(git rev-parse HEAD) == 1b3bf1128d9bda5595861814792f74b8f57160c8 ]]
        git rev-parse HEAD
        if [[ ! -f build/build.ninja ]]; then
            meson setup build -Dplatform=generic -Denable_drivers=net/af_xdp -Dtests=false -Dexamples= -Ddefault_library=static -Dbuildtype=release
        fi
        ninja -C build -j2 app/dpdk-testpmd
        sha256sum build/app/dpdk-testpmd
        ;;
    *) exit 64;;
esac
