// SPDX-License-Identifier: BSD-3-Clause
/* Multi-queue, multi-flow traffic source; no module datapath implementation. */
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
#include <rte_flow.h>
#include <rte_launch.h>
#include <rte_lcore.h>
#include <rte_mbuf.h>
#include <rte_prefetch.h>
#include "../../common/bench_packet.h"
#include "../../common/rx_series.h"
#include "ipv4_udp.h"

#define BURST 64
/* P2 arrival-burstiness intervention (opt-in, compile time): hold
 * transmission until at least BENCH_GEN_MIN_BURST packets are due, then send
 * them back to back, so the mean rate is unchanged but arrivals come in
 * trains of that size. Unset (the default) the pacing loop is unchanged. */
#if defined(BENCH_GEN_MIN_BURST) && (BENCH_GEN_MIN_BURST < 2 || BENCH_GEN_MIN_BURST > BURST)
#error "BENCH_GEN_MIN_BURST must be within 2..BURST"
#endif
#define MAX_QUEUES 11
#define MAX_FLOWS 56
#define MAX_SAMPLES 1000000u
struct identity { uint64_t sequence,run; uint8_t phase; } __attribute__((packed));
struct config {
    const char *tx_device,*rx_device,*directory;
    struct rte_ether_addr source,destination,final_source;
    unsigned frame_size,duration,warmup,path,final_path,hops,queues,flows;
    double rate;
    /* Opt-in lead-in: the warmup and the first lead_ms of the measurement use
     * lead_rate. The rest is paced so that the mean over the measurement is rate. */
    double lead_rate;
    unsigned lead_ms;
    bool recirculate, preserve_mac;
    /* P5 (opt-in): promiscuous 0=all ports (historical), 1=rx port only, 2=none;
     * IPv4/UDP traffic mode with per-flow payload policy (E5). */
    unsigned promiscuous;
    bool ipv4_udp;
    const char *payload_file,*blocked_payload_file,*expected_payload_file,*blocked_spec;
    const char *tx_core_spec,*rx_core_spec;
};
static struct config cfg={.frame_size=64,.duration=30,.warmup=5,.queues=11,.flows=56};
struct flow {
    struct rte_ether_addr source __rte_cache_aligned;
    uint64_t next __rte_cache_aligned;
    uint64_t sent[2];
    uint64_t received[2] __rte_cache_aligned;
    uint64_t last[2];
    bool started[2];
    uint64_t duplicates,reordered[2],reflections[2];
    uint8_t *seen;
    double *latency;
    uint64_t *sample_sequence;
    unsigned samples;
    /* IPv4/UDP mode only. */
    bool blocked;
    uint64_t blocked_delivered[2];
    uint64_t *tx_stamp;
};
struct worker {
    unsigned queue,tx_core,rx_core,flow_count,flow_ids[MAX_FLOWS];
    uint64_t malformed,wrong_path,wrong_hops,wrong_mac,bad_timestamps;
    uint64_t reflect_drops,allocation_failures,sample_overflow,ambient;
    uint64_t payload_mismatches;
};
static struct flow flows[MAX_FLOWS];
static struct worker workers[MAX_QUEUES];
static struct rte_mempool *tx_pools[MAX_QUEUES];
static uint16_t tx_port,rx_port,actual_rx_desc[2],actual_tx_desc[2];
static struct rte_eth_stats hardware_before[2];
static uint64_t hz,run_id,sequence_limit,sample_stride,physical_id,physical_before;
static uint64_t warmup_start,warmup_end,measurement_start,measurement_end;
static unsigned samples_per_flow;
static _Atomic bool stopping,launched,measurement_requested,measurement_active;
static _Atomic unsigned warmup_ready,tx_paused,tx_done;
_Static_assert(ATOMIC_BOOL_LOCK_FREE==2,"signal stop flag must be lock-free");
static unsigned tx_cores[MAX_QUEUES]={16,17,18,19,20,21,22,8,9,10,11};
static unsigned rx_cores[MAX_QUEUES]={1,2,3,4,5,6,7,12,13,14,15};
static uint8_t payload_plain[1518],payload_blocked[1518],payload_expected[1518];
static unsigned payload_length;
static uint16_t run_nonce;
static struct rx_series series; /* opt-in --rx-series; off by default */
static void handle_signal(int sig) {(void)sig; stopping=true;}

static FILE *output_file(const char *name) {
    char path[4096];
    if (snprintf(path,sizeof(path),"%s/%s",cfg.directory,name)>=(int)sizeof(path))
        rte_exit(EXIT_FAILURE,"output path too long\n");
    FILE *file=fopen(path,"w");
    if (!file) rte_exit(EXIT_FAILURE,"cannot write %s: %s\n",path,strerror(errno));
    return file;
}
static unsigned integer(const char *text) {
    char *end; errno=0; unsigned long n=strtoul(text,&end,10);
    if (errno || !*text || *end || *text=='-' || n>UINT32_MAX)
        rte_exit(EXIT_FAILURE,"invalid integer: %s\n",text);
    return (unsigned)n;
}
static bool mac(const char *text,struct rte_ether_addr *address) {
    unsigned n[6];char extra;
    if (sscanf(text,"%x:%x:%x:%x:%x:%x%c",&n[0],&n[1],&n[2],&n[3],&n[4],&n[5],&extra)!=6) return false;
    for (unsigned i=0;i<6;i++) {if(n[i]>255)return false;address->addr_bytes[i]=(uint8_t)n[i];}
    return true;
}
/* "a,b,c" -> up to max unsigned values; returns the count or -1. */
static int parse_list(const char *text,unsigned *values,unsigned max) {
    unsigned count=0;const char *item=text;
    if(!text||!*text)return -1;
    for(;;){
        char *end;if(*item<'0'||*item>'9')return -1;
        errno=0;unsigned long n=strtoul(item,&end,10);
        if(errno||n>UINT32_MAX||count>=max||(*end&&*end!=','))return -1;
        values[count++]=(unsigned)n;
        if(!*end)return (int)count;
        item=end+1;
    }
}
static void read_payload(const char *path,uint8_t *buffer) {
    FILE *file=fopen(path,"rb");
    if(!file)rte_exit(EXIT_FAILURE,"cannot read payload %s: %s\n",path,strerror(errno));
    size_t n=fread(buffer,1,payload_length+1,file);fclose(file);
    if(n!=payload_length)rte_exit(EXIT_FAILURE,"payload %s has %zu bytes, frame needs %u\n",path,n,payload_length);
}
/* Rate after the lead-in, from the requested mean. */
static double settled_rate(void) {
    double lead_s=cfg.lead_ms/1000.0;
    return (cfg.rate*cfg.duration-cfg.lead_rate*lead_s)/(cfg.duration-lead_s);
}
static int parse_args(int argc,char **argv) {
    enum {TX=1000,RX,OUT,SRC,DST,FINAL,RATE,FRAME,DURATION,WARMUP,PATH,FPATH,HOPS,RECIRC,QUEUES,FLOWS,SERIES,SERIES_MS,
          PROMISC,IPV4,PAYLOAD,BPAYLOAD,EPAYLOAD,BLOCKED,TXCORES,RXCORES,PRESERVE_MAC,LEAD_RATE,LEAD_MS};
    const struct option options[]={
        {"tx-device",1,0,TX},{"rx-device",1,0,RX},{"output",1,0,OUT},
        {"source",1,0,SRC},{"destination",1,0,DST},{"final-source",1,0,FINAL},
        {"rate-pps",1,0,RATE},{"frame-size",1,0,FRAME},{"duration",1,0,DURATION},
        {"warmup",1,0,WARMUP},{"path",1,0,PATH},{"final-path",1,0,FPATH},
        {"hops",1,0,HOPS},{"recirculate",0,0,RECIRC},{"preserve-mac",0,0,PRESERVE_MAC},
        {"queues",1,0,QUEUES},{"flows",1,0,FLOWS},
        {"rx-series",1,0,SERIES},{"rx-series-interval-ms",1,0,SERIES_MS},
        {"promiscuous",1,0,PROMISC},{"ipv4-udp",0,0,IPV4},{"payload",1,0,PAYLOAD},
        {"blocked-payload",1,0,BPAYLOAD},{"expected-payload",1,0,EPAYLOAD},{"blocked-flows",1,0,BLOCKED},
        {"tx-cores",1,0,TXCORES},{"rx-cores",1,0,RXCORES},
        {"lead-rate-pps",1,0,LEAD_RATE},{"lead-ms",1,0,LEAD_MS},{0,0,0,0}};
    bool src=false,dst=false,final=false;optind=1;int c;
    while ((c=getopt_long(argc,argv,"",options,NULL))!=-1) switch(c) {
    case TX:cfg.tx_device=optarg;break;case RX:cfg.rx_device=optarg;break;
    case OUT:cfg.directory=optarg;break;case SRC:src=mac(optarg,&cfg.source);break;
    case DST:dst=mac(optarg,&cfg.destination);break;case FINAL:final=mac(optarg,&cfg.final_source);break;
    case FRAME:cfg.frame_size=integer(optarg);break;case DURATION:cfg.duration=integer(optarg);break;
    case WARMUP:cfg.warmup=integer(optarg);break;case PATH:cfg.path=integer(optarg);break;
    case FPATH:cfg.final_path=integer(optarg);break;case HOPS:cfg.hops=integer(optarg);break;
    case QUEUES:cfg.queues=integer(optarg);break;case FLOWS:cfg.flows=integer(optarg);break;
    case RECIRC:cfg.recirculate=true;break;
    case PRESERVE_MAC:cfg.preserve_mac=true;break;
    case SERIES:series.path=optarg;break;case SERIES_MS:series.interval_ms=integer(optarg);break;
    case PROMISC:
        if(!strcmp(optarg,"all")){cfg.promiscuous=0;}
        else if(!strcmp(optarg,"rx")){cfg.promiscuous=1;}
        else if(!strcmp(optarg,"none")){cfg.promiscuous=2;}
        else{return -1;}
        break;
    case IPV4:cfg.ipv4_udp=true;break;case PAYLOAD:cfg.payload_file=optarg;break;
    case BPAYLOAD:cfg.blocked_payload_file=optarg;break;case EPAYLOAD:cfg.expected_payload_file=optarg;break;
    case BLOCKED:cfg.blocked_spec=optarg;break;
    case TXCORES:cfg.tx_core_spec=optarg;break;case RXCORES:cfg.rx_core_spec=optarg;break;
    case LEAD_MS:cfg.lead_ms=integer(optarg);break;
    case LEAD_RATE:{char *end;cfg.lead_rate=strtod(optarg,&end);if(!*optarg||*end||!isfinite(cfg.lead_rate)||cfg.lead_rate<=0)return -1;break;}
    case RATE:{char *end;cfg.rate=strtod(optarg,&end);if(!*optarg||*end||!isfinite(cfg.rate))return -1;break;}
    default:return -1;
    }
    if(!cfg.final_path)cfg.final_path=cfg.path;
    if(cfg.preserve_mac&&(cfg.ipv4_udp||cfg.recirculate||cfg.hops))return -1;
    if(!src||!dst||!final||!cfg.tx_device||!cfg.rx_device||!cfg.directory||
       !cfg.queues||cfg.queues>MAX_QUEUES||cfg.flows<cfg.queues||cfg.flows>MAX_FLOWS||
       cfg.frame_size<64||cfg.frame_size>1518||!cfg.duration||cfg.duration>300||cfg.warmup>60||
       cfg.rate<=0||cfg.rate>1e11/((cfg.frame_size+20)*8)||cfg.path>65535||cfg.final_path>65535||cfg.hops>65535)
        return -1;
    if(cfg.lead_rate>0||cfg.lead_ms){
        double lead_s=cfg.lead_ms/1000.0;
        if(cfg.lead_rate<=0||!cfg.lead_ms||lead_s>=cfg.duration||cfg.lead_rate>1e11/((cfg.frame_size+20)*8)||
           settled_rate()<=0||settled_rate()>1e11/((cfg.frame_size+20)*8))return -1;
    }
    if(series.interval_ms&&(!series.path||series.interval_ms<10||series.interval_ms>1000))return -1;
    if(cfg.ipv4_udp){
        /* All three payloads are required; blocked flows are optional. */
        payload_length=e5_payload_length(cfg.frame_size);
        if(!payload_length||!cfg.payload_file||!cfg.blocked_payload_file||!cfg.expected_payload_file||cfg.flows>253)return -1;
    } else if(cfg.payload_file||cfg.blocked_payload_file||cfg.expected_payload_file||cfg.blocked_spec)return -1;
    if(cfg.blocked_spec){
        unsigned ids[MAX_FLOWS];int n=parse_list(cfg.blocked_spec,ids,MAX_FLOWS);if(n<1)return -1;
        for(int i=0;i<n;i++){if(ids[i]>=cfg.flows||flows[ids[i]].blocked)return -1;flows[ids[i]].blocked=true;}
    }
    /* Explicit core lists (two concurrent generators need disjoint cores). */
    if(cfg.tx_core_spec||cfg.rx_core_spec){
        if(!cfg.tx_core_spec||!cfg.rx_core_spec)return -1;
        if(parse_list(cfg.tx_core_spec,tx_cores,MAX_QUEUES)<(int)cfg.queues||
           parse_list(cfg.rx_core_spec,rx_cores,MAX_QUEUES)<(int)cfg.queues)return -1;
    } else if(rte_get_master_lcore()==22&&cfg.queues<=10) {
        /* The nine-core DUT reserves CPU23. Keep paired-test EAL allocation on
         * generator-local CPU22, moving its TX worker to unused CPU11 (10 queues). */
        tx_cores[6]=11;
    }
    for(unsigned q=0;q<cfg.queues;q++)
        if(!rte_lcore_is_enabled(tx_cores[q])||!rte_lcore_is_enabled(rx_cores[q])||
           tx_cores[q]==rte_get_master_lcore()||rx_cores[q]==rte_get_master_lcore())return -1;
    return 0;
}
static int find_port(const char *wanted,uint16_t *result) {
    uint16_t p;RTE_ETH_FOREACH_DEV(p) {
        char name[RTE_ETH_NAME_MAX_LEN];
        if(!rte_eth_dev_get_name_by_port(p,name)&&!strcmp(wanted,name)){*result=p;return 0;}
    }return -1;
}
static int port_initialize(uint16_t port,unsigned slot) {
    struct rte_eth_dev_info info;struct rte_eth_conf conf={0};
    if(rte_eth_dev_info_get(port,&info))return -1;
    unsigned rx_queues=port==rx_port?cfg.queues:1;
    if(info.max_rx_queues<rx_queues||info.max_tx_queues<cfg.queues)return -1;
    if(info.tx_offload_capa&DEV_TX_OFFLOAD_MBUF_FAST_FREE)conf.txmode.offloads=DEV_TX_OFFLOAD_MBUF_FAST_FREE;
    if(rte_eth_dev_configure(port,rx_queues,cfg.queues,&conf))return -1;
    uint16_t rd=32768,td=4096;
    if(rte_eth_dev_adjust_nb_rx_tx_desc(port,&rd,&td))return -1;
    actual_rx_desc[slot]=rd;actual_tx_desc[slot]=td;
    for(unsigned q=0;q<cfg.queues;q++) {
        char name[64];snprintf(name,sizeof(name),"capacity_%u_%u",port,q);
        unsigned count=q<rx_queues?65535:8191;
        struct rte_mempool *pool=rte_pktmbuf_pool_create(name,count,256,0,
            RTE_MBUF_DEFAULT_BUF_SIZE,rte_eth_dev_socket_id(port));
        if(!pool)return -1;
        struct rte_eth_rxconf rc=info.default_rxconf;
        struct rte_eth_txconf tc=info.default_txconf;tc.offloads=conf.txmode.offloads;
        if((q<rx_queues&&rte_eth_rx_queue_setup(port,q,rd,rte_eth_dev_socket_id(port),&rc,pool))||
           rte_eth_tx_queue_setup(port,q,td,rte_eth_dev_socket_id(port),&tc))return -1;
        if(port==tx_port)tx_pools[q]=pool;
    }
    if(rte_eth_dev_start(port))return -1;
    /* Historical: every port promiscuous. rx: leave the transmit-only port's
     * L2 filter alone so a kernel netdev sharing it keeps its traffic (E4). */
    bool promiscuous=cfg.promiscuous==0||(cfg.promiscuous==1&&port==rx_port);
    if(promiscuous&&rte_eth_promiscuous_enable(port))return -1;
    return 0;
}
static void receive_steering(unsigned f) {
    struct rte_flow_attr attr={.ingress=1};
    struct rte_flow_item_eth spec={0},mask={0};
    if(cfg.preserve_mac){
        spec.src=flows[f].source;
        memset(&mask.src,255,sizeof(mask.src));
    }else{
        spec.dst=flows[f].source;
        memset(&mask.dst,255,sizeof(mask.dst));
    }
    spec.type=htons(cfg.ipv4_udp?E5_ETHERTYPE_IPV4:BENCH_ETHERTYPE);mask.type=UINT16_MAX;
    struct rte_flow_item pattern[]={
        {.type=RTE_FLOW_ITEM_TYPE_ETH,.spec=&spec,.mask=&mask},
        {.type=RTE_FLOW_ITEM_TYPE_END}};
    struct rte_flow_action_queue queue={.index=f%cfg.queues};
    struct rte_flow_action actions[]={
        {.type=RTE_FLOW_ACTION_TYPE_QUEUE,.conf=&queue},{.type=RTE_FLOW_ACTION_TYPE_END}};
    struct rte_flow_error error={0};
    if(rte_flow_validate(rx_port,&attr,pattern,actions,&error)||
       !rte_flow_create(rx_port,&attr,pattern,actions,&error))
        rte_exit(EXIT_FAILURE,"flow %u steering failed: %s\n",f,error.message?error.message:"unknown");
}
static uint64_t physical_tx(void) {
    uint64_t value;
    if(rte_eth_xstats_get_by_id(tx_port,&physical_id,&value,1)!=1)
        rte_exit(EXIT_FAILURE,"physical TX counter unavailable\n");
    return value;
}
static void transmit_phase(struct worker *w,unsigned phase,uint64_t start,uint64_t end) {
    uint64_t accepted=0;unsigned cursor=0;
    long double share=(long double)w->flow_count/cfg.flows,rate=cfg.rate*share;
    /* Packets due by time t are rate*t+shift. The lead-in has its own line. */
    long double lead_rate=0,shift=0;uint64_t lead_cycles=0;
    if(cfg.lead_ms) {
        lead_rate=cfg.lead_rate*share;
        if(!phase)rate=lead_rate;
        else {
            lead_cycles=(uint64_t)((long double)cfg.lead_ms*hz/1000);
            rate=settled_rate()*share;
            shift=(lead_rate-rate)*lead_cycles/hz;
        }
    }
    bool notified=false;
    while(!stopping) {
        uint64_t now=rte_get_timer_cycles();
        if(now<start){rte_pause();continue;}
        if(!phase) {
            if(!notified&&now>=end){atomic_fetch_add(&warmup_ready,1);notified=true;}
            if(atomic_load(&measurement_requested))break;
        } else if(now>=end)break;
        uint64_t due=now-start<lead_cycles?(uint64_t)((long double)(now-start)*lead_rate/hz):
            (uint64_t)((long double)(now-start)*rate/hz+shift);
        if(due<=accepted){rte_pause();continue;}
#ifdef BENCH_GEN_MIN_BURST
        if(due-accepted<BENCH_GEN_MIN_BURST){rte_pause();continue;}
#endif
        uint16_t count=(uint16_t)((due-accepted)>BURST?BURST:due-accepted);
        struct rte_mbuf *packets[BURST];unsigned ids[BURST];uint64_t sequences[BURST];
        unsigned staged[MAX_FLOWS]={0};
        if(rte_pktmbuf_alloc_bulk(tx_pools[w->queue],packets,count)){w->allocation_failures++;continue;}
        unsigned position=cursor;
        for(unsigned i=0;i<count;i++) {
            unsigned f=w->flow_ids[position++];if(position==w->flow_count)position=0;ids[i]=f;
            uint64_t sequence=flows[f].next+staged[f]++;
            sequences[i]=sequence;
            if(sequence>=sequence_limit)rte_exit(EXIT_FAILURE,"flow identity capacity exceeded\n");
            uint8_t *data=(uint8_t*)rte_pktmbuf_append(packets[i],cfg.frame_size-4);
            if(!data)rte_exit(EXIT_FAILURE,"generator mbuf too small\n");
            memset(data,0,cfg.frame_size-4);
            struct rte_ether_hdr *eth=(struct rte_ether_hdr*)data;
            eth->s_addr=flows[f].source;eth->d_addr=cfg.destination;
            if(cfg.ipv4_udp){
                if(!e5_write_headers(data,cfg.frame_size,f,sequence,phase,run_nonce))
                    rte_exit(EXIT_FAILURE,"IPv4/UDP sequence space exceeded\n");
                memcpy(data+E5_L4_PAYLOAD_OFFSET,flows[f].blocked?payload_blocked:payload_plain,payload_length);
                continue;
            }
            eth->ether_type=htons(BENCH_ETHERTYPE);
            struct bench_hdr *header=(struct bench_hdr*)(eth+1);
            bench_hdr_init(header,(uint32_t)sequence,(uint16_t)cfg.path,0);
            struct identity id={bench_hton64(sequence),bench_hton64(run_id),(uint8_t)phase};
            memcpy(header+1,&id,sizeof(id));
        }
        uint64_t stamp=rte_get_timer_cycles();
        if(cfg.ipv4_udp){
            /* The payload is rewritten by the DUT: keep sampled TX stamps here. */
            for(unsigned i=0;i<count;i++)
                if(sequences[i]%sample_stride==0)
                    __atomic_store_n(&flows[ids[i]].tx_stamp[sequences[i]/sample_stride],stamp,__ATOMIC_RELEASE);
        } else for(unsigned i=0;i<count;i++) {
            struct rte_ether_hdr *eth=rte_pktmbuf_mtod(packets[i],struct rte_ether_hdr*);
            ((struct bench_hdr*)(eth+1))->tx_timestamp=bench_hton64(stamp);
        }
        uint16_t sent=rte_eth_tx_burst(tx_port,w->queue,packets,count);
        for(unsigned i=0;i<sent;i++){flows[ids[i]].next++;flows[ids[i]].sent[phase]++;}
        for(unsigned i=sent;i<count;i++)rte_pktmbuf_free(packets[i]);
        cursor=(cursor+sent)%w->flow_count;accepted+=sent;
    }
}
static int transmit(void *arg) {
    struct worker *w=arg;
    while(!stopping&&!atomic_load(&launched))rte_pause();
    transmit_phase(w,0,warmup_start,warmup_start+cfg.warmup*hz);
    atomic_fetch_add(&tx_paused,1);
    while(!stopping&&!atomic_load(&measurement_active))rte_pause();
    if(!stopping)transmit_phase(w,1,measurement_start,measurement_end);
    atomic_fetch_add(&tx_done,1);return 0;
}
static void receive_ipv4_udp(struct worker *w,struct rte_mbuf *packet,uint64_t observed) {
    const uint8_t *data=rte_pktmbuf_mtod(packet,const uint8_t*);unsigned length=rte_pktmbuf_data_len(packet);
    if(length<E5_ETH_LEN||rte_pktmbuf_pkt_len(packet)!=length){w->ambient++;goto release;}
    unsigned f=data[5];uint64_t sequence=0;unsigned phase=0;
    enum e5_parse_result kind=e5_parse(data,length,cfg.frame_size,run_nonce,f,&sequence,&phase);
    if(kind==E5_AMBIENT){w->ambient++;goto release;}
    const struct rte_ether_hdr *eth=(const struct rte_ether_hdr*)data;
    if(f>=cfg.flows||memcmp(&eth->d_addr,&flows[f].source,sizeof(eth->d_addr))){w->wrong_mac++;goto release;}
    if(kind==E5_MALFORMED||f%cfg.queues!=w->queue||sequence>=sequence_limit){w->malformed++;goto release;}
    if(memcmp(&eth->s_addr,&cfg.final_source,sizeof(eth->s_addr))){w->wrong_mac++;goto release;}
    struct flow *flow=&flows[f];
    /* A delivered frame of a policy-blocked flow is a filter failure. */
    if(flow->blocked){flow->blocked_delivered[phase]++;goto release;}
    if(memcmp(data+E5_L4_PAYLOAD_OFFSET,payload_expected,payload_length)){w->payload_mismatches++;goto release;}
    uint8_t mask=(uint8_t)(1u<<(sequence&7));
    if(flow->seen[sequence>>3]&mask){flow->duplicates++;goto release;}
    flow->seen[sequence>>3]|=mask;
    if(flow->started[phase]&&sequence<flow->last[phase])flow->reordered[phase]++;
    flow->started[phase]=true;flow->last[phase]=sequence;flow->received[phase]++;
    if(phase==1&&sequence%sample_stride==0){
        uint64_t stamp=__atomic_load_n(&flow->tx_stamp[sequence/sample_stride],__ATOMIC_ACQUIRE);
        if(!stamp||observed<stamp)w->bad_timestamps++;
        else if(flow->samples>=samples_per_flow)w->sample_overflow++;
        else{unsigned n=flow->samples++;flow->sample_sequence[n]=sequence;flow->latency[n]=(double)(observed-stamp)*1e6/hz;}
    }
release:rte_pktmbuf_free(packet);
}
static void receive_packet(struct worker *w,struct rte_mbuf *packet,uint64_t observed) {
    if(cfg.ipv4_udp){receive_ipv4_udp(w,packet,observed);return;}
    if(rte_pktmbuf_data_len(packet)<sizeof(struct rte_ether_hdr)+sizeof(struct bench_hdr)+sizeof(struct identity)){
        w->ambient++;goto release;
    }
    struct rte_ether_hdr *eth=rte_pktmbuf_mtod(packet,struct rte_ether_hdr*);
    if(ntohs(eth->ether_type)!=BENCH_ETHERTYPE){w->ambient++;goto release;}
    struct bench_hdr *header=(struct bench_hdr*)(eth+1);struct identity id;
    memcpy(&id,header+1,sizeof(id));
    if(bench_ntoh64(id.run)!=run_id){w->ambient++;goto release;}
    const struct rte_ether_addr *flow_mac=cfg.preserve_mac?&eth->s_addr:&eth->d_addr;
    const struct rte_ether_addr *peer_mac=cfg.preserve_mac?&eth->d_addr:&eth->s_addr;
    const struct rte_ether_addr *expected_peer=cfg.preserve_mac?&cfg.destination:&cfg.final_source;
    unsigned f=flow_mac->addr_bytes[5];
    if(f>=cfg.flows||memcmp(flow_mac,&flows[f].source,sizeof(*flow_mac))){w->wrong_mac++;goto release;}
    if(f%cfg.queues!=w->queue){w->malformed++;goto release;}
    struct flow *flow=&flows[f];uint64_t sequence=bench_ntoh64(id.sequence);unsigned phase=id.phase;
    if(ntohl(header->magic)!=BENCH_MAGIC||phase>1||sequence>=sequence_limit||
       bench_hdr_sequence(header)!=(uint32_t)sequence||rte_pktmbuf_pkt_len(packet)!=cfg.frame_size-4){w->malformed++;goto release;}
    if(memcmp(peer_mac,expected_peer,sizeof(*peer_mac))){w->wrong_mac++;goto release;}
    if(cfg.recirculate&&bench_hdr_path(header)==10&&bench_hdr_hops(header)==2){
        header->path_id=htons(11);struct rte_ether_addr tmp=eth->s_addr;eth->s_addr=eth->d_addr;eth->d_addr=tmp;
        flow->reflections[phase]++;
        if(rte_eth_tx_burst(rx_port,w->queue,&packet,1)!=1){w->reflect_drops++;goto release;}
        return;
    }
    if(bench_hdr_path(header)!=cfg.final_path){w->wrong_path++;goto release;}
    if(bench_hdr_hops(header)!=cfg.hops){w->wrong_hops++;goto release;}
    uint8_t mask=(uint8_t)(1u<<(sequence&7));
    if(flow->seen[sequence>>3]&mask){flow->duplicates++;goto release;}
    flow->seen[sequence>>3]|=mask;
    if(flow->started[phase]&&sequence<flow->last[phase])flow->reordered[phase]++;
    flow->started[phase]=true;flow->last[phase]=sequence;flow->received[phase]++;
    if(phase==1&&sequence%sample_stride==0){
        uint64_t stamp=bench_hdr_timestamp(header);
        if(observed<stamp)w->bad_timestamps++;
        else if(flow->samples>=samples_per_flow)w->sample_overflow++;
        else{unsigned n=flow->samples++;flow->sample_sequence[n]=sequence;flow->latency[n]=(double)(observed-stamp)*1e6/hz;}
    }
release:rte_pktmbuf_free(packet);
}
/* Sampler-thread view of the per-flow counters the workers already keep. */
static void read_series(struct rx_series_counts *counts) {
    for(unsigned f=0;f<cfg.flows;f++)for(unsigned p=0;p<2;p++){
        counts->offered[p]+=__atomic_load_n(&flows[f].sent[p],__ATOMIC_RELAXED);
        counts->received[p]+=__atomic_load_n(&flows[f].received[p],__ATOMIC_RELAXED);
    }
}
static int receive_loop(void *arg) {
    struct worker *w=arg;
    while(!stopping){
        struct rte_mbuf *packets[BURST];uint16_t count=rte_eth_rx_burst(rx_port,w->queue,packets,BURST);
        uint64_t stamp=rte_get_timer_cycles();
        for(unsigned i=0;i<count&&i<8;i++)rte_prefetch0(rte_pktmbuf_mtod(packets[i],void*));
        for(unsigned i=0;i<count;i++){
            if(i+8<count)rte_prefetch0(rte_pktmbuf_mtod(packets[i+8],void*));
            receive_packet(w,packets[i],stamp);
        }
    }return 0;
}
static int write_results(void) {
    uint64_t offered[2]={0},received[2]={0},reflections[2]={0},duplicates=0,reordered=0;
    uint64_t malformed=0,wrong_path=0,wrong_hops=0,wrong_mac=0,bad_stamp=0,reflect_drops=0,alloc=0,ambient=0,overflow=0;
    uint64_t blocked_offered[2]={0},blocked_delivered[2]={0},payload_mismatches=0;unsigned blocked_flows=0;
    unsigned samples=0;FILE *raw=output_file("latency-us.txt"),*identities=output_file("latency-samples.csv");
    fprintf(identities,"flow,sequence,latency_us\n");FILE *details=output_file("flow-results.json");fprintf(details,"[\n");
    for(unsigned f=0;f<cfg.flows;f++){
        struct flow *flow=&flows[f];
        for(unsigned p=0;p<2;p++){offered[p]+=flow->sent[p];received[p]+=flow->received[p];reflections[p]+=flow->reflections[p];}
        duplicates+=flow->duplicates;reordered+=flow->reordered[1];samples+=flow->samples;
        if(flow->blocked){blocked_flows++;for(unsigned p=0;p<2;p++){blocked_offered[p]+=flow->sent[p];blocked_delivered[p]+=flow->blocked_delivered[p];}}
        uint64_t count=flow->sent[0]+flow->sent[1];size_t bytes=(size_t)((count+7)/8);
        if(count>sequence_limit)return -1;
        char filename[64];snprintf(filename,sizeof(filename),"flow-%02u.bitset",f);FILE *bitmap=output_file(filename);
        if(fwrite(flow->seen,1,bytes,bitmap)!=bytes||fclose(bitmap))return -1;
        for(unsigned i=0;i<flow->samples;i++){
            fprintf(raw,"%.9f\n",flow->latency[i]);fprintf(identities,"%u,%"PRIu64",%.9f\n",f,flow->sample_sequence[i],flow->latency[i]);
        }
        fprintf(details,"%s{\"flow\":%u,\"generator_queue\":%u,\"source_mac\":\"%02x:%02x:%02x:%02x:%02x:%02x\","
            "\"offered_packets\":%"PRIu64",\"received_packets\":%"PRIu64",\"warmup_offered_packets\":%"PRIu64","
            "\"warmup_received_packets\":%"PRIu64",\"latency_samples\":%u,\"warmup_out_of_order\":%"PRIu64",\"bitmap\":\"%s\","
            "\"blocked\":%s,\"blocked_delivered_packets\":%"PRIu64",\"warmup_blocked_delivered_packets\":%"PRIu64"}",
            f?",\n":"",f,f%cfg.queues,flow->source.addr_bytes[0],flow->source.addr_bytes[1],flow->source.addr_bytes[2],
            flow->source.addr_bytes[3],flow->source.addr_bytes[4],flow->source.addr_bytes[5],
            flow->sent[1],flow->received[1],flow->sent[0],flow->received[0],flow->samples,flow->reordered[0],filename,
            flow->blocked?"true":"false",flow->blocked_delivered[1],flow->blocked_delivered[0]);
    }
    fprintf(details,"\n]\n");if(fclose(raw)||fclose(identities)||fclose(details))return -1;
    for(unsigned q=0;q<cfg.queues;q++){
        struct worker *w=&workers[q];malformed+=w->malformed;wrong_path+=w->wrong_path;wrong_hops+=w->wrong_hops;
        wrong_mac+=w->wrong_mac;bad_stamp+=w->bad_timestamps;reflect_drops+=w->reflect_drops;
        alloc+=w->allocation_failures;ambient+=w->ambient;overflow+=w->sample_overflow;payload_mismatches+=w->payload_mismatches;
    }
    uint64_t missed=0,nombuf=0,ierrors=0,oerrors=0,primary_tx=0;
    FILE *hardware=output_file("hardware-accounting.json");fprintf(hardware,"{\"ports\":[");
    uint16_t ports[2]={tx_port,rx_port};unsigned count=tx_port==rx_port?1:2;
    for(unsigned i=0;i<count;i++){
        struct rte_eth_stats stats;if(rte_eth_stats_get(ports[i],&stats))return -1;
        struct rte_eth_stats *before=&hardware_before[i];
        if(stats.imissed<before->imissed||stats.rx_nombuf<before->rx_nombuf||stats.ierrors<before->ierrors||stats.oerrors<before->oerrors)return -1;
        missed+=stats.imissed-before->imissed;nombuf+=stats.rx_nombuf-before->rx_nombuf;
        ierrors+=stats.ierrors-before->ierrors;oerrors+=stats.oerrors-before->oerrors;
        if(ports[i]==tx_port)primary_tx=stats.opackets;
        fprintf(hardware,"%s{\"port\":%u,\"rx_descriptors\":%u,\"tx_descriptors\":%u,\"queues\":[",
            i?",":"",ports[i],actual_rx_desc[i],actual_tx_desc[i]);
        for(unsigned q=0;q<cfg.queues;q++)fprintf(hardware,"%s{\"queue\":%u,\"rx_packets\":%"PRIu64",\"tx_packets\":%"PRIu64"}",
            q?",":"",q,stats.q_ipackets[q]-before->q_ipackets[q],stats.q_opackets[q]-before->q_opackets[q]);
        fprintf(hardware,"]}");
    }
    fprintf(hardware,"],\"primary_dpdk_tx_packets\":%"PRIu64"}\n",primary_tx);if(fclose(hardware))return -1;
    uint64_t phy=physical_tx();if(phy<physical_before)return -1;phy-=physical_before;
    uint64_t shortfall=offered[1]>phy?offered[1]-phy:0;
    double elapsed=(double)(measurement_end-measurement_start)/hz;
    FILE *result=output_file("result.json");
    fprintf(result,"{\n\"schema_version\":1,\"generator\":\"multi-queue-sequenced-capacitygen\","
        "\"frame_size\":%u,\"duration_seconds\":%.9f,\"target_offered_pps\":%.9f,\"queues\":%u,\"flows\":%u,"
        "\"warmup_duration_seconds\":%.9f,\"physical_tx_packets_measured\":%"PRIu64",\"generator_physical_tx_shortfall\":%"PRIu64","
        "\"offered_packets\":%"PRIu64",\"received_packets\":%"PRIu64",\"warmup_offered_packets\":%"PRIu64",\"warmup_received_packets\":%"PRIu64","
        "\"recirculation_transitions\":%"PRIu64",\"warmup_recirculation_transitions\":%"PRIu64","
        "\"duplicates\":%"PRIu64",\"out_of_order_packets\":%"PRIu64",\"malformed_packets\":%"PRIu64","
        "\"wrong_path_id\":%"PRIu64",\"wrong_hop_count\":%"PRIu64",\"wrong_mac\":%"PRIu64",\"bad_timestamps\":%"PRIu64","
        "\"recirculation_tx_drops\":%"PRIu64",\"generator_rx_missed\":%"PRIu64",\"generator_rx_nombuf\":%"PRIu64","
        "\"generator_rx_errors\":%"PRIu64",\"generator_tx_errors\":%"PRIu64",\"tx_allocation_failures\":%"PRIu64","
        "\"ambient_packets\":%"PRIu64",\"latency_samples\":%u,\"sample_stride\":%"PRIu64",\"sample_overflow\":%"PRIu64","
        "\"latency_definition\":\"generator timestamp before TX burst to final generator RX burst observation\","
        "\"timer_hz\":%"PRIu64",\"run_id\":%"PRIu64",\"traffic_mode\":\"%s\",\"promiscuous\":\"%s\","
        "\"blocked_flows\":%u,\"blocked_offered_packets\":%"PRIu64",\"warmup_blocked_offered_packets\":%"PRIu64","
        "\"blocked_delivered_packets\":%"PRIu64",\"warmup_blocked_delivered_packets\":%"PRIu64","
        "\"payload_mismatches\":%"PRIu64",\"udp_run_nonce\":%u\n}\n",
        cfg.frame_size,elapsed,cfg.rate,cfg.queues,cfg.flows,(double)(warmup_end-warmup_start)/hz,phy,shortfall,
        offered[1],received[1],offered[0],received[0],reflections[1],reflections[0],duplicates,reordered,malformed,
        wrong_path,wrong_hops,wrong_mac,bad_stamp,reflect_drops,missed,nombuf,ierrors,oerrors,alloc,ambient,samples,sample_stride,overflow,hz,run_id,
        cfg.ipv4_udp?"ipv4-udp":"benchmark-ethertype",cfg.promiscuous==0?"all":(cfg.promiscuous==1?"rx":"none"),
        blocked_flows,blocked_offered[1],blocked_offered[0],blocked_delivered[1],blocked_delivered[0],payload_mismatches,
        cfg.ipv4_udp?run_nonce:0);
    return fclose(result);
}
int main(int argc,char **argv) {
    int consumed=rte_eal_init(argc,argv);if(consumed<0)return 1;
    argc-=consumed;argv+=consumed;
    if(parse_args(argc,argv))rte_exit(EXIT_FAILURE,"invalid capacitygen settings or CPU plan\n");
    signal(SIGINT,handle_signal);signal(SIGTERM,handle_signal);
    hz=rte_get_timer_hz();run_id=rte_get_timer_cycles()^((uint64_t)getpid()<<32);
    run_nonce=e5_run_nonce(run_id);
    if(cfg.ipv4_udp){read_payload(cfg.payload_file,payload_plain);read_payload(cfg.blocked_payload_file,payload_blocked);
        read_payload(cfg.expected_payload_file,payload_expected);}
    double fastest=cfg.lead_rate>cfg.rate?cfg.lead_rate:cfg.rate;
    if(cfg.lead_ms&&settled_rate()>fastest)fastest=settled_rate();
    sequence_limit=(uint64_t)ceil(fastest/cfg.flows*(cfg.duration+cfg.warmup+32))+4096;
    sample_stride=(uint64_t)ceil(cfg.rate*cfg.duration/(MAX_SAMPLES/2));if(!sample_stride)sample_stride=1;
    samples_per_flow=MAX_SAMPLES/cfg.flows;
    size_t bytes=(size_t)((sequence_limit+7)/8);
    for(unsigned q=0;q<cfg.queues;q++)workers[q]=(struct worker){.queue=q,.tx_core=tx_cores[q],.rx_core=rx_cores[q]};
    for(unsigned f=0;f<cfg.flows;f++){
        struct flow *flow=&flows[f];flow->source=cfg.source;flow->source.addr_bytes[0]|=2;
        flow->source.addr_bytes[4]=0xc0;flow->source.addr_bytes[5]=(uint8_t)f;
        flow->seen=calloc(bytes,1);flow->latency=calloc(samples_per_flow,sizeof(double));
        flow->sample_sequence=calloc(samples_per_flow,sizeof(uint64_t));
        if(!flow->seen||!flow->latency||!flow->sample_sequence)rte_exit(EXIT_FAILURE,"flow bookkeeping allocation failed\n");
        if(cfg.ipv4_udp){
            if(sequence_limit>E5_MAX_SEQUENCE)rte_exit(EXIT_FAILURE,"IPv4/UDP mode carries 31-bit sequences\n");
            flow->tx_stamp=calloc(sequence_limit/sample_stride+1,sizeof(uint64_t));
            if(!flow->tx_stamp)rte_exit(EXIT_FAILURE,"flow TX stamp allocation failed\n");
        }
        for(size_t i=0;i<bytes;i+=4096)((volatile uint8_t*)flow->seen)[i]=0;
        for(size_t i=0;i<samples_per_flow*sizeof(double);i+=4096)((volatile uint8_t*)flow->latency)[i]=0;
        for(size_t i=0;i<samples_per_flow*sizeof(uint64_t);i+=4096)((volatile uint8_t*)flow->sample_sequence)[i]=0;
        struct worker *w=&workers[f%cfg.queues];w->flow_ids[w->flow_count++]=f;
    }
    if(find_port(cfg.tx_device,&tx_port)||find_port(cfg.rx_device,&rx_port))rte_exit(EXIT_FAILURE,"generator ports missing\n");
    if(cfg.recirculate&&tx_port==rx_port)rte_exit(EXIT_FAILURE,"physical recirculation requires distinct ports\n");
    if(port_initialize(tx_port,0)||(rx_port!=tx_port&&port_initialize(rx_port,1)))rte_exit(EXIT_FAILURE,"generator queue initialization failed\n");
    for(unsigned f=0;f<cfg.flows;f++)receive_steering(f);
    if(rte_eth_xstats_get_id_by_name(tx_port,"tx_packets_phy",&physical_id))rte_exit(EXIT_FAILURE,"physical TX counter unavailable\n");
    series.read=read_series;
    if(rx_series_start(&series))rte_exit(EXIT_FAILURE,"cannot start receive series %s: %s\n",series.path,strerror(errno));
    for(unsigned q=0;q<cfg.queues;q++){
        if(rte_eal_remote_launch(receive_loop,&workers[q],workers[q].rx_core)||
           rte_eal_remote_launch(transmit,&workers[q],workers[q].tx_core))rte_exit(EXIT_FAILURE,"generator worker launch failed\n");
    }
    warmup_start=rte_get_timer_cycles()+hz/1000;atomic_store(&launched,true);
    while(!stopping&&atomic_load(&warmup_ready)<cfg.queues)usleep(1000);
    FILE *file=output_file("ready");fprintf(file,"all generator queues warmed\n");fclose(file);
    char start_path[4096];
    if(snprintf(start_path,sizeof(start_path),"%s/start",cfg.directory)>=(int)sizeof(start_path))rte_exit(EXIT_FAILURE,"start path too long\n");
    uint64_t timeout=rte_get_timer_cycles()+30*hz;
    while(!stopping&&access(start_path,F_OK)){if(rte_get_timer_cycles()>timeout){stopping=true;break;}usleep(1000);}
    atomic_store(&measurement_requested,true);
    while(!stopping&&atomic_load(&tx_paused)<cfg.queues)usleep(50);
    warmup_end=rte_get_timer_cycles();rte_delay_us_block(100);
    uint16_t ports[2]={tx_port,rx_port};
    for(unsigned i=0;i<(tx_port==rx_port?1u:2u);i++)if(rte_eth_stats_get(ports[i],&hardware_before[i]))rte_exit(EXIT_FAILURE,"hardware baseline unavailable\n");
    physical_before=physical_tx();measurement_start=rte_get_timer_cycles()+hz/1000;
    measurement_end=measurement_start+cfg.duration*hz;atomic_store(&measurement_active,true);
    while(!stopping&&atomic_load(&tx_done)<cfg.queues)usleep(1000);
    bool complete=!stopping&&atomic_load(&tx_done)==cfg.queues;
    if(complete){file=output_file("measurement-complete");fprintf(file,"%"PRIu64"\n",measurement_end);fclose(file);usleep(2000000);}
    stopping=true;
    if(rx_series_stop(&series))fprintf(stderr,"receive series %s incomplete\n",series.path);
    for(unsigned q=0;q<cfg.queues;q++){rte_eal_wait_lcore(workers[q].tx_core);rte_eal_wait_lcore(workers[q].rx_core);}
    int result=complete?write_results():-1;
    rte_eth_dev_stop(tx_port);rte_eth_dev_close(tx_port);
    if(rx_port!=tx_port){rte_eth_dev_stop(rx_port);rte_eth_dev_close(rx_port);}
    for(unsigned f=0;f<cfg.flows;f++){free(flows[f].seen);free(flows[f].latency);free(flows[f].sample_sequence);free(flows[f].tx_stamp);}
    rte_eal_cleanup();return result?1:0;
}
