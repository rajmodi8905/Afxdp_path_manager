#!/usr/bin/env bash
# Freeze the existing paced generator with a matched two-IRQ CPU budget.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
source_tree="$repo/reproduce/inputs/e3-generator/bench"
campaign=${XPM_CAMPAIGN:-"$repo/bench/results/sigmetrics2027-remaining"}
build_tree="$campaign/e3/generator-build"
mkdir -p "$(dirname "$build_tree")"
mkdir "$build_tree"
mkdir -p "$build_tree/bench/generator/capacitygen" "$build_tree/bench/common"
cp "$source_tree/generator/capacitygen/"{Makefile,main.c} "$build_tree/bench/generator/capacitygen/"
cp "$source_tree/common/"{bench_packet.h,rx_series.h} "$build_tree/bench/common/"
src="$build_tree/bench/generator/capacitygen"
cp "$src/main.c" "$build_tree/original-main.c"
python3 - "$src/main.c" <<'PY'
import sys
from pathlib import Path

source = Path(sys.argv[1])
text = source.read_text()
changes = {
    "if(rte_get_master_lcore()==22&&cfg.queues<=10)":
        """if(rte_get_master_lcore()==21&&cfg.queues<=10){tx_cores[5]=15;tx_cores[6]=11;}
    else if(rte_get_master_lcore()==22&&cfg.queues<=10)""",
    "    uint64_t reflect_drops,allocation_failures,sample_overflow,ambient;":
        """    uint64_t reflect_drops,allocation_failures,sample_overflow,ambient;
#ifdef XPM_RECORD_TX_SHAPE
    uint64_t tx_batch_count, last_tx_stamp, tx_batch_samples[BURST+1], tx_gap_samples[65];
#endif""",
    "        uint16_t sent=rte_eth_tx_burst(tx_port,w->queue,packets,count);":
        """        uint16_t sent=rte_eth_tx_burst(tx_port,w->queue,packets,count);
#ifdef XPM_RECORD_TX_SHAPE
        if(phase && sent){
            if((w->tx_batch_count++ & 1023u)==0 && w->last_tx_stamp){
                uint64_t gap_half_us=(stamp-w->last_tx_stamp)*2000000u/hz;
                w->tx_batch_samples[sent]++;
                w->tx_gap_samples[gap_half_us<64 ? gap_half_us : 64]++;
            }
            w->last_tx_stamp=stamp;
        }
#endif""",
    '    FILE *result=output_file("result.json");':
        """#ifdef XPM_RECORD_TX_SHAPE
    FILE *shape=output_file("tx-shape.csv");
    fprintf(shape,"queue,kind,bucket,count\\n");
    for(unsigned q=0;q<cfg.queues;q++){
        for(unsigned j=1;j<=BURST;j++)
            fprintf(shape,"%u,accepted_batch_packets,%u,%"PRIu64"\\n",q,j,workers[q].tx_batch_samples[j]);
        for(unsigned j=0;j<=64;j++)
            fprintf(shape,"%u,preceding_enqueue_gap_half_us,%u,%"PRIu64"\\n",q,j,workers[q].tx_gap_samples[j]);
    }
    if(fclose(shape))return -1;
#endif
    FILE *result=output_file("result.json");""",
}
for old, new in changes.items():
    if text.count(old) != 1:
        raise ValueError(f"Archived generator layout changed at {old}")
    text = text.replace(old, new)
source.write_text(text)
PY
make_generator() {
    local name=$1 flags=$2
    make -j1 -C "$src" RTE_SDK="${RTE_SDK:-$repo/dpdk}" RTE_TARGET="${XPM_GENERATOR_TARGET:-x86_64-generator-linuxapp-gcc}" \
        O="$build_tree/$name" EXTRA_CFLAGS="$flags"
}
make_generator regular-control ""
make_generator regular "-DXPM_RECORD_TX_SHAPE"
for burst in 4 8 16 32; do
    make_generator "burst$burst" "-DXPM_RECORD_TX_SHAPE -DBENCH_GEN_MIN_BURST=$burst"
done
sha256sum "$build_tree/original-main.c" "$src/main.c" "$build_tree/"*/bench_capacitygen >"$build_tree/sha256.txt"
