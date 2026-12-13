// SPDX-License-Identifier: BSD-3-Clause
/* Sequenced, rate-controlled generator/collector; no DUT processing lives here. */
#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <math.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <rte_cycles.h>
#include <rte_eal.h>
#include <rte_ethdev.h>
#include <rte_ether.h>
#include <rte_launch.h>
#include <rte_lcore.h>
#include <rte_mbuf.h>
#include "../../common/bench_packet.h"
#include "../../common/rx_series.h"

#define BURST 64
#define MAX_SAMPLES 1000000u

/* Extra identity preserves the existing 20-byte NF ABI and handles uint32 wrap. */
struct identity {
    uint64_t sequence;
    uint64_t run;
    uint8_t phase;
} __attribute__((packed));

static struct {
    const char *tx_device, *rx_device, *directory;
    struct rte_ether_addr destination, source, final_source;
    unsigned frame_size, duration, warmup, path, final_path, hops;
    unsigned tx_core, rx_core;
    double rate;
    bool recirculate;
} cfg = {.frame_size=64, .duration=30, .warmup=5, .tx_core=18, .rx_core=17};

static uint16_t tx_port, rx_port;
static struct rte_eth_stats hardware_before[2];
static uint64_t physical_tx_id, physical_tx_before, warmup_start, warmup_end;
static uint64_t hz, run_id, sequence_limit, sample_stride;
static uint8_t *seen;
static double *samples;
static uint64_t *sample_sequences;
static unsigned sample_count;
static uint64_t final_rx[2], recirculations[2], last_sequence[2];
static bool sequence_started[2];
static uint64_t duplicates, reordered[2], malformed, wrong_path, wrong_hops;
static uint64_t first_sequences[2][8], bad_previous[2], bad_current[2];
static unsigned first_count[2];
static uint64_t wrong_mac, bad_timestamps, recirculation_drops, sample_overflow;
static uint64_t ambient, tx_alloc_failures;
static _Atomic uint64_t sent[2];
static _Atomic bool warmup_done, measurement_requested, transmission_done;
static _Atomic uint64_t measurement_start, measurement_end;
static _Atomic bool stopping;
_Static_assert(ATOMIC_BOOL_LOCK_FREE == 2, "signal stop flag must be lock-free");
static struct rx_series series;         /* opt-in --rx-series; off by default */

static void handle_signal(int value) { (void)value; stopping=1; }

static bool parse_mac(const char *text, struct rte_ether_addr *address) {
    unsigned values[6]; char tail;
    if (sscanf(text, "%x:%x:%x:%x:%x:%x%c", &values[0], &values[1],
               &values[2], &values[3], &values[4], &values[5], &tail) != 6)
        return false;
    for (unsigned i=0; i<6; i++) {
        if (values[i]>255) return false;
        address->addr_bytes[i]=(uint8_t)values[i];
    }
    return true;
}

static unsigned integer(const char *text) {
    char *end; errno=0;
    unsigned long value=strtoul(text, &end, 10);
    if (errno || !*text || *end || *text=='-' || value>UINT32_MAX)
        rte_exit(EXIT_FAILURE, "invalid integer: %s\n", text);
    return (unsigned)value;
}

static int parse_args(int argc, char **argv) {
    enum {TX_DEV=1000, RX_DEV, DEST, SOURCE, FINAL_SOURCE, DIRECTORY, RATE,
          FRAME, DURATION, WARMUP, PATH, FINAL_PATH, HOPS, RECIRC, TX_CORE, RX_CORE,
          SERIES, SERIES_MS};
    const struct option options[] = {
        {"tx-device",1,0,TX_DEV}, {"rx-device",1,0,RX_DEV},
        {"destination",1,0,DEST}, {"source",1,0,SOURCE},
        {"final-source",1,0,FINAL_SOURCE}, {"output",1,0,DIRECTORY},
        {"rate-pps",1,0,RATE}, {"frame-size",1,0,FRAME},
        {"duration",1,0,DURATION}, {"warmup",1,0,WARMUP},
        {"path",1,0,PATH}, {"final-path",1,0,FINAL_PATH},
        {"hops",1,0,HOPS}, {"recirculate",0,0,RECIRC},
        {"tx-core",1,0,TX_CORE}, {"rx-core",1,0,RX_CORE},
        {"rx-series",1,0,SERIES}, {"rx-series-interval-ms",1,0,SERIES_MS}, {0,0,0,0}};
    int option; bool destination=false, source=false, final_source=false;
    optind=1;
    while ((option=getopt_long(argc,argv,"",options,NULL))!=-1) {
        switch (option) {
        case TX_DEV: cfg.tx_device=optarg; break;
        case RX_DEV: cfg.rx_device=optarg; break;
        case DIRECTORY: cfg.directory=optarg; break;
        case DEST: destination=parse_mac(optarg,&cfg.destination); break;
        case SOURCE: source=parse_mac(optarg,&cfg.source); break;
        case FINAL_SOURCE: final_source=parse_mac(optarg,&cfg.final_source); break;
        case RATE: {char *end; cfg.rate=strtod(optarg,&end);
            if (!*optarg || *end || !isfinite(cfg.rate)) return -1;
            break;}
        case FRAME: cfg.frame_size=integer(optarg); break;
        case DURATION: cfg.duration=integer(optarg); break;
        case WARMUP: cfg.warmup=integer(optarg); break;
        case PATH: cfg.path=integer(optarg); break;
        case FINAL_PATH: cfg.final_path=integer(optarg); break;
        case HOPS: cfg.hops=integer(optarg); break;
        case TX_CORE: cfg.tx_core=integer(optarg); break;
        case RX_CORE: cfg.rx_core=integer(optarg); break;
        case RECIRC: cfg.recirculate=true; break;
        case SERIES: series.path=optarg; break;
        case SERIES_MS: series.interval_ms=integer(optarg); break;
        default: return -1;
        }
    }
    if (!cfg.final_path) cfg.final_path=cfg.path;
    if (!cfg.tx_device || !cfg.rx_device || !cfg.directory || !destination ||
        !source || !final_source || cfg.frame_size<64 || cfg.frame_size>1518 ||
        !cfg.duration || cfg.duration>300 || cfg.warmup>60 || cfg.rate<=0 ||
        cfg.rate>100000000000.0/((cfg.frame_size+20)*8) ||
        cfg.path>UINT16_MAX || cfg.final_path>UINT16_MAX || cfg.hops>UINT16_MAX ||
        cfg.tx_core>=RTE_MAX_LCORE || cfg.rx_core>=RTE_MAX_LCORE ||
        cfg.tx_core==cfg.rx_core || cfg.tx_core==rte_get_master_lcore() ||
        cfg.rx_core==rte_get_master_lcore() || !rte_lcore_is_enabled(cfg.tx_core) ||
        !rte_lcore_is_enabled(cfg.rx_core)) return -1;
    if (series.interval_ms && (!series.path || series.interval_ms<10 || series.interval_ms>1000))
        return -1;
    return 0;
}

static FILE *output_file(const char *name) {
    char path[4096];
    if (snprintf(path,sizeof(path),"%s/%s",cfg.directory,name)>=(int)sizeof(path))
        rte_exit(EXIT_FAILURE,"output path too long\n");
    FILE *file=fopen(path,"w");
    if (!file) rte_exit(EXIT_FAILURE,"cannot write %s: %s\n",path,strerror(errno));
    return file;
}

static int port_initialize(uint16_t port) {
    struct rte_eth_dev_info info;
    struct rte_eth_conf conf={0};
    if (rte_eth_dev_info_get(port,&info)) return -1;
    if (info.tx_offload_capa & DEV_TX_OFFLOAD_MBUF_FAST_FREE)
        conf.txmode.offloads=DEV_TX_OFFLOAD_MBUF_FAST_FREE;
    if (rte_eth_dev_configure(port,1,1,&conf)) return -1;
    /* Absorb collector scheduling jitter without changing the DUT queues. */
    uint16_t rx_desc=32768,tx_desc=4096;
    if (rte_eth_dev_adjust_nb_rx_tx_desc(port,&rx_desc,&tx_desc)) return -1;
    char name[32]; snprintf(name,sizeof(name),"pointgen_%u",port);
    struct rte_mempool *pool=rte_pktmbuf_pool_create(name,65535,256,0,
        RTE_MBUF_DEFAULT_BUF_SIZE,rte_eth_dev_socket_id(port));
    if (!pool) return -1;
    struct rte_eth_rxconf rxconf=info.default_rxconf;
    struct rte_eth_txconf txconf=info.default_txconf;
    txconf.offloads=conf.txmode.offloads;
    if (rte_eth_rx_queue_setup(port,0,rx_desc,rte_eth_dev_socket_id(port),&rxconf,pool) ||
        rte_eth_tx_queue_setup(port,0,tx_desc,rte_eth_dev_socket_id(port),&txconf) ||
        rte_eth_dev_start(port)) return -1;
    return rte_eth_promiscuous_enable(port);
}

static int find_port(const char *name, uint16_t *port) {
    uint16_t candidate;
    RTE_ETH_FOREACH_DEV(candidate) {
        char actual[RTE_ETH_NAME_MAX_LEN];
        if (!rte_eth_dev_get_name_by_port(candidate,actual) && !strcmp(actual,name)) {
            *port=candidate; return 0;
        }
    }
    return -1;
}

static uint64_t physical_tx_value(void) {
    uint64_t value;
    if (rte_eth_xstats_get_by_id(tx_port,&physical_tx_id,&value,1)!=1)
        rte_exit(EXIT_FAILURE,"cannot read physical generator TX counter\n");
    return value;
}

static int transmit(void *argument) {
    struct rte_mempool *pool=argument;
    uint64_t next=0;
    for (unsigned phase=0; phase<2 && !stopping; phase++) {
        if (phase==1) {
            /* Drain the last bounded warmup TX burst before the wire baseline. */
            rte_delay_us_block(100);
            uint16_t ports[2]={tx_port,rx_port};
            for (unsigned i=0;i<(tx_port==rx_port?1u:2u);i++)
                if (rte_eth_stats_get(ports[i],&hardware_before[i]))
                    rte_exit(EXIT_FAILURE,"cannot snapshot generator hardware counters\n");
            physical_tx_before=physical_tx_value();
            atomic_store(&measurement_start,rte_get_timer_cycles());
        }
        uint64_t start=phase ? atomic_load(&measurement_start) : rte_get_timer_cycles();
        if (!phase) warmup_start=start;
        unsigned seconds=phase ? cfg.duration : cfg.warmup;
        uint64_t deadline=start+hz*seconds, accepted=0;
        while (!stopping) {
            uint64_t now=rte_get_timer_cycles();
            if (!phase) {
                if (now>=deadline) atomic_store_explicit(&warmup_done,true,memory_order_release);
                if (atomic_load_explicit(&measurement_requested,memory_order_acquire)) break;
            } else if (now>=deadline) break;
            uint64_t due=(uint64_t)((long double)(now-start)*cfg.rate/hz);
            if (due<=accepted) {rte_pause(); continue;}
            uint16_t count=(uint16_t)((due-accepted)>BURST ? BURST : due-accepted);
            if (next+count>sequence_limit)
                rte_exit(EXIT_FAILURE,"bounded generator identity capacity exceeded\n");
            struct rte_mbuf *packets[BURST];
            if (rte_pktmbuf_alloc_bulk(pool,packets,count)) {tx_alloc_failures++; continue;}
            for (unsigned i=0; i<count; i++) {
                uint8_t *data=(uint8_t *)rte_pktmbuf_append(packets[i],cfg.frame_size-4);
                if (!data) rte_exit(EXIT_FAILURE,"generator mbuf too small\n");
                memset(data,0,cfg.frame_size-4);
                struct rte_ether_hdr *eth=(struct rte_ether_hdr *)data;
                eth->s_addr=cfg.source; eth->d_addr=cfg.destination;
                eth->ether_type=htons(BENCH_ETHERTYPE);
                struct bench_hdr *header=(struct bench_hdr *)(eth+1);
                bench_hdr_init(header,(uint32_t)(next+i),(uint16_t)cfg.path,0);
                struct identity id={bench_hton64(next+i),bench_hton64(run_id),(uint8_t)phase};
                memcpy(header+1,&id,sizeof(id));
            }
            uint64_t submitted=rte_get_timer_cycles();
            for (unsigned i=0;i<count;i++) {
                struct rte_ether_hdr *eth=rte_pktmbuf_mtod(packets[i],struct rte_ether_hdr *);
                ((struct bench_hdr *)(eth+1))->tx_timestamp=bench_hton64(submitted);
            }
            uint16_t count_sent=rte_eth_tx_burst(tx_port,0,packets,count);
            for (unsigned i=count_sent;i<count;i++) rte_pktmbuf_free(packets[i]);
            next+=count_sent; accepted+=count_sent;
            atomic_store_explicit(&sent[phase],accepted,memory_order_relaxed);
        }
        if (!phase) warmup_end=rte_get_timer_cycles();
        if (phase==1) atomic_store(&measurement_end,rte_get_timer_cycles());
    }
    atomic_store_explicit(&transmission_done,true,memory_order_release);
    return 0;
}

static void receive_packet(struct rte_mbuf *packet, uint64_t observed) {
    if (rte_pktmbuf_data_len(packet)<sizeof(struct rte_ether_hdr)+sizeof(struct bench_hdr)+sizeof(struct identity)) {
        ambient++; rte_pktmbuf_free(packet); return;
    }
    struct rte_ether_hdr *eth=rte_pktmbuf_mtod(packet,struct rte_ether_hdr *);
    struct bench_hdr *header=(struct bench_hdr *)(eth+1);
    if (ntohs(eth->ether_type)!=BENCH_ETHERTYPE) {
        ambient++; rte_pktmbuf_free(packet); return;
    }
    struct identity id; memcpy(&id,header+1,sizeof(id));
    if (bench_ntoh64(id.run)!=run_id) {ambient++; rte_pktmbuf_free(packet); return;}
    uint64_t sequence=bench_ntoh64(id.sequence);
    if (ntohl(header->magic)!=BENCH_MAGIC || id.phase>1 || sequence>=sequence_limit || bench_hdr_sequence(header)!=(uint32_t)sequence ||
        rte_pktmbuf_pkt_len(packet)!=cfg.frame_size-4) {
        malformed++; rte_pktmbuf_free(packet); return;
    }
    unsigned phase=id.phase;
    if (cfg.recirculate && bench_hdr_path(header)==10 && bench_hdr_hops(header)==2) {
        if (memcmp(&eth->d_addr,&cfg.source,sizeof(cfg.source)) ||
            memcmp(&eth->s_addr,&cfg.final_source,sizeof(cfg.final_source))) {
            wrong_mac++; rte_pktmbuf_free(packet); return;
        }
        header->path_id=htons(11);
        struct rte_ether_addr temporary=eth->s_addr;
        eth->s_addr=eth->d_addr; eth->d_addr=temporary;
        recirculations[phase]++;
        if (rte_eth_tx_burst(rx_port,0,&packet,1)!=1) {
            recirculation_drops++; rte_pktmbuf_free(packet);
        }
        return;
    }
    bool valid=true;
    if (bench_hdr_path(header)!=cfg.final_path) {wrong_path++; valid=false;}
    if (bench_hdr_hops(header)!=cfg.hops) {wrong_hops++; valid=false;}
    if (memcmp(&eth->d_addr,&cfg.source,sizeof(cfg.source)) ||
        memcmp(&eth->s_addr,&cfg.final_source,sizeof(cfg.final_source))) {wrong_mac++; valid=false;}
    if (!valid) {rte_pktmbuf_free(packet); return;}
    uint8_t mask=(uint8_t)(1u<<(sequence&7));
    if (seen[sequence>>3]&mask) {duplicates++; rte_pktmbuf_free(packet); return;}
    seen[sequence>>3]|=mask;
    if (first_count[phase]<8) first_sequences[phase][first_count[phase]++]=sequence;
    if (sequence_started[phase] && sequence<last_sequence[phase]) {
        if (!reordered[phase]) {bad_previous[phase]=last_sequence[phase]; bad_current[phase]=sequence;}
        reordered[phase]++;
    }
    sequence_started[phase]=true; last_sequence[phase]=sequence; final_rx[phase]++;
    if (phase==1 && sequence%sample_stride==0) {
        uint64_t now=observed,stamp=bench_hdr_timestamp(header);
        if (now<stamp) bad_timestamps++;
        else if (sample_count>=MAX_SAMPLES) sample_overflow++;
        else {
            sample_sequences[sample_count]=sequence;
            samples[sample_count++]=(double)(now-stamp)*1000000.0/hz;
        }
    }
    rte_pktmbuf_free(packet);
}

/* Sampler-thread view of the counters the workers already maintain. */
static void read_series(struct rx_series_counts *counts) {
    for (unsigned phase=0; phase<2; phase++) {
        counts->offered[phase]=atomic_load_explicit(&sent[phase],memory_order_relaxed);
        counts->received[phase]=__atomic_load_n(&final_rx[phase],__ATOMIC_RELAXED);
    }
}

static int receive_loop(void *unused) {
    (void)unused;
    while (!stopping) {
        struct rte_mbuf *packets[BURST];
        uint16_t count=rte_eth_rx_burst(rx_port,0,packets,BURST);
        uint64_t observed=rte_get_timer_cycles();
        for (unsigned i=0;i<count;i++) receive_packet(packets[i],observed);
    }
    return 0;
}

static int write_results(void) {
    uint64_t actual_sequences=atomic_load(&sent[0])+atomic_load(&sent[1]);
    if (actual_sequences>sequence_limit) return -1;
    size_t sequence_bytes=(size_t)((actual_sequences+7)/8);
    FILE *bitmap=output_file("received-sequences.bitset");
    if (fwrite(seen,1,sequence_bytes,bitmap)!=sequence_bytes) {fclose(bitmap); return -1;}
    if (fclose(bitmap)) return -1;
    FILE *file=output_file("latency-us.txt");
    for (unsigned i=0;i<sample_count;i++) fprintf(file,"%.9f\n",samples[i]);
    if (fclose(file)) return -1;
    file=output_file("latency-samples.csv");
    fprintf(file,"sequence,latency_us\n");
    for (unsigned i=0;i<sample_count;i++)
        fprintf(file,"%"PRIu64",%.9f\n",sample_sequences[i],samples[i]);
    if (fclose(file)) return -1;
    uint64_t missed=0,nombuf=0,ierrors=0,oerrors=0,primary_hw_tx=0;
    uint64_t warmup_missed=0,warmup_nombuf=0,warmup_ierrors=0,warmup_oerrors=0;
    uint16_t ports[2]={tx_port,rx_port};
    for (unsigned i=0;i<(tx_port==rx_port?1u:2u);i++) {
        struct rte_eth_stats stats;
        if (rte_eth_stats_get(ports[i],&stats)) return -1;
        const struct rte_eth_stats *before=&hardware_before[i];
        if (stats.imissed<before->imissed || stats.rx_nombuf<before->rx_nombuf ||
            stats.ierrors<before->ierrors || stats.oerrors<before->oerrors) return -1;
        missed+=stats.imissed-before->imissed; nombuf+=stats.rx_nombuf-before->rx_nombuf;
        ierrors+=stats.ierrors-before->ierrors; oerrors+=stats.oerrors-before->oerrors;
        warmup_missed+=before->imissed; warmup_nombuf+=before->rx_nombuf;
        warmup_ierrors+=before->ierrors; warmup_oerrors+=before->oerrors;
        if (ports[i]==tx_port) primary_hw_tx=stats.opackets;
    }
    double elapsed=(double)(atomic_load(&measurement_end)-atomic_load(&measurement_start))/hz;
    uint64_t physical_after=physical_tx_value();
    if (physical_after<physical_tx_before) return -1;
    uint64_t physical_measured=physical_after-physical_tx_before;
    uint64_t physical_shortfall=atomic_load(&sent[1])>physical_measured ?
        atomic_load(&sent[1])-physical_measured : 0;
    file=output_file("result.json");
    fprintf(file,"{\n\"schema_version\":1,\"generator\":\"sequenced-dpdk-pointgen\","
        "\"frame_size\":%u,\"duration_seconds\":%.9f,\"target_offered_pps\":%.9f,"
        "\"warmup_duration_seconds\":%.9f,\"physical_tx_packets_measured\":%"PRIu64","
        "\"generator_physical_tx_shortfall\":%"PRIu64","
        "\"offered_packets\":%"PRIu64",\"received_packets\":%"PRIu64","
        "\"warmup_offered_packets\":%"PRIu64",\"warmup_received_packets\":%"PRIu64","
        "\"recirculation_transitions\":%"PRIu64",\"warmup_recirculation_transitions\":%"PRIu64","
        "\"duplicates\":%"PRIu64",\"out_of_order_packets\":%"PRIu64","
        "\"malformed_packets\":%"PRIu64",\"wrong_path_id\":%"PRIu64","
        "\"wrong_hop_count\":%"PRIu64",\"wrong_mac\":%"PRIu64","
        "\"bad_timestamps\":%"PRIu64",\"recirculation_tx_drops\":%"PRIu64","
        "\"generator_rx_missed\":%"PRIu64",\"generator_rx_nombuf\":%"PRIu64","
        "\"generator_rx_errors\":%"PRIu64",\"generator_tx_errors\":%"PRIu64","
        "\"tx_allocation_failures\":%"PRIu64",\"ambient_packets\":%"PRIu64","
        "\"latency_samples\":%u,\"sample_stride\":%"PRIu64",\"sample_overflow\":%"PRIu64","
        "\"latency_definition\":\"generator timestamp before TX burst to final generator RX burst observation\","
        "\"recirculation_location\":\"%s\",\"timestamp_unit\":\"generator timer ticks\","
        "\"timer_hz\":%"PRIu64",\"run_id\":%"PRIu64"\n}\n",
        cfg.frame_size,elapsed,cfg.rate,(double)(warmup_end-warmup_start)/hz,
        physical_measured,physical_shortfall,atomic_load(&sent[1]),final_rx[1],
        atomic_load(&sent[0]),final_rx[0],recirculations[1],recirculations[0],
        duplicates,reordered[1],malformed,wrong_path,wrong_hops,wrong_mac,bad_timestamps,
        recirculation_drops,missed,nombuf,ierrors,oerrors,tx_alloc_failures,ambient,
        sample_count,sample_stride,sample_overflow,
        cfg.recirculate?"generator DPDK collector; outside DUT":"none",hz,run_id);
    int status=fclose(file);
    file=output_file("hardware-accounting.json");
    fprintf(file,"{\"primary_dpdk_tx_packets\":%"PRIu64",\"warmup_out_of_order_packets\":%"PRIu64","
            "\"warmup_generator_rx_missed\":%"PRIu64",\"warmup_generator_rx_nombuf\":%"PRIu64","
            "\"warmup_generator_rx_errors\":%"PRIu64",\"warmup_generator_tx_errors\":%"PRIu64"}\n",
            primary_hw_tx,reordered[0],warmup_missed,warmup_nombuf,warmup_ierrors,warmup_oerrors);
    if (fclose(file)) status=-1;
    file=output_file("ordering-diagnostics.json");
    fprintf(file,"{\"warmup_out_of_order\":%"PRIu64",\"measured_out_of_order\":%"PRIu64",\"first_sequences\":[",
            reordered[0],reordered[1]);
    for (unsigned phase=0;phase<2;phase++) {
        fprintf(file,"%s[",phase?",":"");
        for (unsigned i=0;i<first_count[phase];i++)
            fprintf(file,"%s%"PRIu64,i?",":"",first_sequences[phase][i]);
        fprintf(file,"]");
    }
    fprintf(file,"],\"first_warmup_inversion\":[%"PRIu64",%"PRIu64"],\"first_measured_inversion\":[%"PRIu64",%"PRIu64"]}\n",
            bad_previous[0],bad_current[0],bad_previous[1],bad_current[1]);
    return fclose(file) || status ? -1 : 0;
}

int main(int argc,char **argv) {
    int consumed=rte_eal_init(argc,argv);
    if (consumed<0) return 1;
    argc-=consumed; argv+=consumed;
    if (parse_args(argc,argv)) rte_exit(EXIT_FAILURE,"invalid pointgen arguments\n");
    signal(SIGINT,handle_signal); signal(SIGTERM,handle_signal);
    hz=rte_get_timer_hz(); run_id=rte_get_timer_cycles() ^ ((uint64_t)getpid()<<32);
    sequence_limit=(uint64_t)ceil(cfg.rate*(cfg.duration+cfg.warmup+32))+BURST;
    size_t bitmap_size=(size_t)((sequence_limit+7)/8);
    seen=calloc(bitmap_size,1); samples=calloc(MAX_SAMPLES,sizeof(*samples));
    sample_sequences=calloc(MAX_SAMPLES,sizeof(*sample_sequences));
    if (!seen || !samples || !sample_sequences) rte_exit(EXIT_FAILURE,"generator bookkeeping allocation failed\n");
    /* Populate ordinary pages before any timed traffic. */
    for (size_t i=0;i<bitmap_size;i+=4096) ((volatile uint8_t *)seen)[i]=0;
    for (size_t i=0;i<MAX_SAMPLES*sizeof(*samples);i+=4096)
        ((volatile uint8_t *)samples)[i]=0;
    for (size_t i=0;i<MAX_SAMPLES*sizeof(*sample_sequences);i+=4096)
        ((volatile uint8_t *)sample_sequences)[i]=0;
    sample_stride=(uint64_t)ceil(cfg.rate*cfg.duration/(MAX_SAMPLES/2));
    if (!sample_stride) sample_stride=1;
    if (find_port(cfg.tx_device,&tx_port) || find_port(cfg.rx_device,&rx_port))
        rte_exit(EXIT_FAILURE,"configured generator ports not found\n");
    if (cfg.recirculate && tx_port==rx_port)
        rte_exit(EXIT_FAILURE,"physical recirculation requires distinct generator ports\n");
    if (port_initialize(tx_port) || (rx_port!=tx_port && port_initialize(rx_port)))
        rte_exit(EXIT_FAILURE,"generator port setup failed\n");
    if (rte_eth_xstats_get_id_by_name(tx_port,"tx_packets_phy",&physical_tx_id))
        rte_exit(EXIT_FAILURE,"physical TX counter unavailable on generator port\n");
    char name[32]; snprintf(name,sizeof(name),"pointgen_%u",tx_port);
    struct rte_mempool *pool=rte_mempool_lookup(name);
    series.read=read_series;
    if (rx_series_start(&series))
        rte_exit(EXIT_FAILURE,"cannot start receive series %s: %s\n",series.path,strerror(errno));
    if (!pool || rte_eal_remote_launch(receive_loop,NULL,cfg.rx_core) ||
        rte_eal_remote_launch(transmit,pool,cfg.tx_core))
        rte_exit(EXIT_FAILURE,"generator workers failed to launch\n");
    while (!stopping && !atomic_load_explicit(&warmup_done,memory_order_acquire)) usleep(1000);
    FILE *file=output_file("ready"); fprintf(file,"warmup complete\n"); fclose(file);
    char start_path[4096];
    if (snprintf(start_path,sizeof(start_path),"%s/start",cfg.directory)>=(int)sizeof(start_path))
        rte_exit(EXIT_FAILURE,"start path too long\n");
    uint64_t timeout=rte_get_timer_cycles()+30*hz;
    while (!stopping && access(start_path,F_OK)) {
        if (rte_get_timer_cycles()>timeout) {stopping=1; break;}
        usleep(1000);
    }
    atomic_store_explicit(&measurement_requested,true,memory_order_release);
    while (!stopping && !atomic_load_explicit(&transmission_done,memory_order_acquire)) usleep(1000);
    if (!stopping) {
        file=output_file("measurement-complete");
        fprintf(file,"%"PRIu64"\n",atomic_load(&measurement_end)); fclose(file);
        usleep(2000000);
    }
    stopping=1;
    if (rx_series_stop(&series)) fprintf(stderr,"receive series %s incomplete\n",series.path);
    rte_eal_wait_lcore(cfg.tx_core); rte_eal_wait_lcore(cfg.rx_core);
    bool complete=atomic_load(&transmission_done) && atomic_load(&measurement_end)>atomic_load(&measurement_start);
    int result=complete ? write_results() : -1;
    rte_eth_dev_stop(tx_port); rte_eth_dev_close(tx_port);
    if (rx_port!=tx_port) {rte_eth_dev_stop(rx_port); rte_eth_dev_close(rx_port);}
    free(seen); free(samples); free(sample_sequences); rte_eal_cleanup();
    return result ? 1 : 0;
}
