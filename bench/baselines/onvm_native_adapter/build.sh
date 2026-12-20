#!/usr/bin/env bash
# Build the P4 adapter host NF against the stock OpenNetVM-over-AF_XDP build
# (bench/baselines/onvm_af_xdp/setup.sh), run its NIC-free tests, and write a
# build record pinning the source commit, every source digest and binary hash.
# Run as the repository user; it never touches NICs, hugepages or root state.
#
#   bash bench/baselines/onvm_native_adapter/build.sh
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
build_root=${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}
target=x86_64-afxdp-onvm-linuxapp-gcc
upstream="$build_root/upstream"
dpdk="$upstream/dpdk"
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
for required in "$build_root/build-manifest.json" "$dpdk/$target/.config" \
                "$upstream/onvm/onvm_nflib/$target/libonvm.a"; do
    [[ -f $required ]] || { echo "Stock baseline build incomplete ($required); run onvm_af_xdp/setup.sh first." >&2; exit 66; }
done
lock_file="$repo_dir/bench/results/.paper-hardware.lock"
mkdir -p "$(dirname "$lock_file")"
[[ -e $lock_file ]] || touch "$lock_file"
exec 9<"$lock_file"
flock -n 9 || { echo 'Hardware acquisition is active; wait for a clean build boundary.' >&2; exit 75; }

afxdp="$repo_dir/onvm/onvm_mgr/afxdp"
out="$script_dir/build"
mkdir -p "$out/xpm"
# XPM side: the manager's own flags for these sources (onvm/onvm_mgr/Makefile)
# plus -O3 -march=native as the SDK uses; XPM's registry and simple_forward
# are compiled from the repository unmodified.
xpm_cflags=(-O3 -march=native -Wall -Wextra -Werror -DUSE_COMBINED -DUSE_AFXDP -DALLOW_EXPERIMENTAL_API
            -fno-strict-aliasing -I"$afxdp" -I"$repo_dir/bench/common" $(pkg-config --cflags libxdp libbpf))
gcc "${xpm_cflags[@]}" -c "$script_dir/xpm_native_adapter.c" -o "$out/xpm/xpm_native_adapter.o"
gcc "${xpm_cflags[@]}" -c "$afxdp/onvm_afxdp_nf_registry.c" -o "$out/xpm/onvm_afxdp_nf_registry.o"
gcc "${xpm_cflags[@]}" -c "$afxdp/nfs/afxdp_simple_forward.c" -o "$out/xpm/afxdp_simple_forward.o"
gcc "${xpm_cflags[@]}" -c "$script_dir/test_probe_nf.c" -o "$out/xpm/test_probe_nf.o"
rm -f "$out/libxpm_native_adapter.a" "$out/libxpm_native_test_probe.a"
ar rcsD "$out/libxpm_native_adapter.a" "$out/xpm/xpm_native_adapter.o" \
    "$out/xpm/onvm_afxdp_nf_registry.o" "$out/xpm/afxdp_simple_forward.o"
ar rcsD "$out/libxpm_native_test_probe.a" "$out/xpm/test_probe_nf.o"

arguments=(RTE_SDK="$dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" USER_FLAGS=-fcommon
           REPO_DIR="$repo_dir" EXTRA_CFLAGS="-I$script_dir")
make -C "$script_dir" "${arguments[@]}" O="$out/nf" XPM_ADAPTER_LIBS="$out/libxpm_native_adapter.a"
make -C "$script_dir" "${arguments[@]}" O="$out/test" ADAPTER_TEST=1 \
    XPM_ADAPTER_LIBS="$out/libxpm_native_test_probe.a $out/libxpm_native_adapter.a"
cp "$out/nf/onvm_native_adapter_nf" "$out/onvm_native_adapter_nf"
nf="$out/onvm_native_adapter_nf"
test_log="$out/test_adapter.log"
"$out/test/test_adapter" | tee "$test_log"
grep -q 'ALL [0-9]* ADAPTER TESTS PASSED' "$test_log"
python3 "$script_dir/build_record.py" write --repo "$repo_dir" --build-root "$build_root" \
    --nf "$nf" --library "$out/libxpm_native_adapter.a" --test-log "$test_log"
echo "P4 adapter host built: $nf"
