/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 *   Copyright(c)
 *            2015-2019 George Washington University
 *            2015-2019 University of California Riverside
 *   All rights reserved.
 *
 *   Redistribution and use in source and binary forms, with or without
 *   modification, are permitted provided that the following conditions
 *   are met:
 *
 *     * Redistributions of source code must retain the above copyright
 *       notice, this list of conditions and the following disclaimer.
 *     * Redistributions in binary form must reproduce the above copyright
 *       notice, this list of conditions and the following disclaimer in
 *       the documentation and/or other materials provided with the
 *       distribution.
 *     * The name of the author may not be used to endorse or promote
 *       products derived from this software without specific prior
 *       written permission.
 *
 *   THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 *   "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 *   LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 *   A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 *   OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 *   SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 *   LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 *   DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 *   THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 *   (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 *   OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 *
 ********************************************************************/

/******************************************************************************

                              onvm_afxdp.c

    Implementation of the AF_XDP-based NF Manager datapath.

    The manager IS the only NF: it receives packets from the NIC via
    an AF_XDP socket and immediately sends them back out to the NIC.
    This is the simplest useful datapath — a zero-copy bounce:

        NIC RX → XDP redirect → AF_XDP RX ring → TX ring → NIC TX

    It implements:
      - UMEM allocation and frame management (stack-based free-list)
      - XSK socket creation and ring initialization
      - XDP kernel program loading and XSKMAP population
      - RX polling loop: receive → bounce to TX → refill Fill ring
      - TX completion handling (reclaim UMEM frames)
      - Statistics display thread
      - Graceful shutdown and resource cleanup

    Reference: xdp-project/xdp-tutorial advanced03-AF_XDP

******************************************************************************/

#include "onvm_afxdp.h"
#include "onvm_afxdp_core_plan.h"
#include "onvm_afxdp_chain.h"
#include "onvm_afxdp_pkt_helper.h"
#include "onvm_afxdp_pass_rules.h"
#include "nfs/afxdp_simple_forward.h"
#include "nfs/afxdp_flow_monitor.h"

#include "onvm_combined_dpdk.h"
#include "onvm_combined_control.h"
#include "onvm_crosschain_ipc.h"

#include <rte_ring.h>
#include <rte_mempool.h>
#include <rte_mbuf.h>
#include <rte_memzone.h>
#include <rte_errno.h>
#include <rte_version.h>
#include <rte_cycles.h>

#include <sys/mman.h>    /* mmap, munmap, MAP_HUGETLB, MAP_ANONYMOUS */
#include <sys/syscall.h> /* syscall, __NR_mbind                        */
#include <sys/utsname.h> /* uname                                      */
#include <dirent.h>      /* opendir, readdir, closedir                  */
#include <stdarg.h>

#include "../../../include/bench_packet.h"

/* MAP_HUGE_2MB: request 2 MiB pages when combined with MAP_HUGETLB.
 * Defined in <linux/mman.h> on modern kernels; provide fallback. */
#ifndef MAP_HUGE_2MB
#define MAP_HUGE_2MB  (21 << 26)
#endif

/****************************Forward Declarations*****************************/

static int afxdp_preflight_checks(struct afxdp_config *cfg);
static void afxdp_parse_args(struct afxdp_config *cfg, int argc, char **argv);

/*
 * AFXDP_NEED_WAKEUP=1 (opt-in, default off): bind with XDP_USE_NEED_WAKEUP and
 * kick the kernel only when it asks. Without it every published TX burst costs a
 * sendto(), and on mlx5 each such wakeup schedules NAPI on the queue's IRQ CPU,
 * the same CPU that refills the RX hardware queue (P2/P4: that softirq core is the
 * O2A bottleneck). The default keeps the earlier campaigns' behaviour unchanged.
 */
static bool afxdp_need_wakeup = false;
static unsigned afxdp_chain_spec_count(const char *spec);
static struct afxdp_umem_info *afxdp_configure_umem(void *buffer, uint64_t size);
static struct afxdp_socket_info *afxdp_configure_socket(struct afxdp_manager_ctx *ctx,
                       const char *ifname, int xsk_map_fd,
                       uint32_t slice_start, uint32_t slice_frames,
                       bool port1, bool shared);
void afxdp_complete_tx(struct afxdp_socket_info *xsk);
static void afxdp_handle_receive(struct afxdp_manager_ctx *ctx);
static void afxdp_rx_and_process(struct afxdp_manager_ctx *ctx);

/* Worker threads */
static void *afxdp_rx_thread_main(void *arg);
static void *afxdp_tx_thread_main(void *arg);
static void *afxdp_native_nf_thread(void *arg);
static void *afxdp_mgr_thread_main(void *arg);
static void *afxdp_wakeup_thread_main(void *arg);

/* UMEM frame allocator */
uint64_t afxdp_alloc_umem_frame(struct afxdp_socket_info *xsk);
void afxdp_free_umem_frame(struct afxdp_socket_info *xsk, uint64_t frame);

/* libbpf 0.5 labels its successful fallback from optional map-BTF attachment
 * as an error. Preserve every other libbpf diagnostic, but report this known
 * compatibility path accurately once instead of emitting a false error. */
static int
afxdp_libbpf_print(enum libbpf_print_level level, const char *format,
                   va_list args) {
        static bool btf_fallback_reported;

        /* The validation build needs lifecycle and error diagnostics, not the
         * per-section/per-relocation loader trace from libbpf. */
        if (level == LIBBPF_DEBUG)
                return 0;
        if (strstr(format, "skipping unrecognized data section")) {
                va_list copy;
                char message[512];

                va_copy(copy, args);
                (void)vsnprintf(message, sizeof(message), format, copy);
                va_end(copy);
                if (strstr(message, "xdp_metadata"))
                        return 0;
        }
        if (strstr(format, "Retrying without BTF.")) {
                if (!btf_fallback_reported) {
                        fprintf(stderr,
                                "[AFXDP INFO] libbpf created maps without "
                                "optional kernel map-BTF attachment\n");
                        btf_fallback_reported = true;
                }
                return 0;
        }
        return vfprintf(stderr, format, args);
}

/* Timing utility */
static uint64_t afxdp_gettime(void);

/* Hugepage UMEM buffer management */
static int  afxdp_get_nic_numa_node(const char *ifname);
static int afxdp_bind_numa(void *addr, uint64_t size, int numa_node);
static int  afxdp_alloc_hugepage_buffer(struct afxdp_manager_ctx *ctx, const char *ifname);

/***********************Signal Handler (module-level)*************************/

/*
 * Pointer to the active manager context, used by the signal handler
 * to set global_exit. Set once during afxdp_init().
 */
static struct afxdp_manager_ctx *g_ctx = NULL;

/* Kept in the executable so launch scripts can reject an accidental
 * validation build without having to start the privileged dataplane. */
static const char afxdp_build_mode_marker[] __attribute__((used)) =
#ifdef AFXDP_VALIDATION
        "AFXDP_BUILD_MODE=validation";
#else
        "AFXDP_BUILD_MODE=release";
#endif
#ifdef AFXDP_PROFILE_DEMAND
/* Lets the harness record that a measured binary carries demand counters. */
static const char afxdp_profile_marker[] __attribute__((used)) =
        "AFXDP_PROFILE_DEMAND=1";
#endif
#ifdef AFXDP_PROFILE_INGRESS
/* Lets the harness record that a measured binary carries the ingress
 * profile (and therefore also the demand counters it turns on). */
static const char afxdp_ingress_profile_marker[] __attribute__((used)) =
        "AFXDP_PROFILE_INGRESS=1";
#endif

void
afxdp_print_build_info(const struct afxdp_manager_ctx *ctx) {
        const char *build_mode =
#ifdef AFXDP_VALIDATION
                "validation";
#else
                "release";
#endif

        printf("AFXDP_BUILD_INFO_BEGIN\n");
        printf("commit=%s\n", AFXDP_BUILD_COMMIT);
        printf("tree_state=%s\n", AFXDP_BUILD_TREE_STATE);
        printf("build_mode=%s\n", build_mode);
        printf("dpdk_version=%s\n", rte_version());
        printf("libxdp_version=%s\n", AFXDP_BUILD_LIBXDP);
        printf("libbpf_version=%s\n", AFXDP_BUILD_LIBBPF);
        printf("frame_size=%u\n", AFXDP_FRAME_SIZE);
        printf("frame_count=%u\n", AFXDP_NUM_FRAMES);
        printf("slice_a_start=%u\n", AFXDP_SLICE_A_START);
        printf("slice_a_frames=%u\n", AFXDP_SLICE_A_FRAMES);
        printf("slice_b_start=%u\n", AFXDP_SLICE_B_START);
        printf("slice_b_frames=%u\n", AFXDP_SLICE_B_FRAMES);
        printf("rx_ring_size=%u\n", AFXDP_RX_RING_SIZE);
        printf("tx_ring_size=%u\n", AFXDP_TX_RING_SIZE);
        printf("fill_ring_size=%u\n", AFXDP_FILL_RING_SIZE);
        printf("completion_ring_size=%u\n", AFXDP_COMP_RING_SIZE);
        printf("rx_batch_size=%u\n", AFXDP_RX_BATCH_SIZE);
#if AFXDP_FILL_REFILL_BATCH != AFXDP_RX_BATCH_SIZE || AFXDP_FILL_REFILL_MIN > 1
        printf("fill_refill_batch=%u\n", (unsigned)AFXDP_FILL_REFILL_BATCH);
        printf("fill_refill_min=%u\n", (unsigned)AFXDP_FILL_REFILL_MIN);
#endif
        printf("tx_batch_size=%u\n", AFXDP_TX_BATCH_SIZE);
        printf("nf_ring_size=%u\n", AFXDP_NF_RING_SIZE);
        printf("nf_ring_burst=%u\n", AFXDP_NF_RING_BURST);
        printf("onvm_nf_ring_size=%u\n", COMBINED_NF_QUEUE_RINGSIZE);
        printf("port0=%s\n",
               ctx->cfg.bench_onvm_only ? "disabled" : ctx->cfg.ifname);
        printf("port1=%s\n", ctx->cfg.combined_mode ? ctx->cfg.dpdk_ifname : "disabled");
        printf("benchmark_mode=%s\n",
               ctx->cfg.bench_native_only ? "native-only" :
               ctx->cfg.bench_onvm_only ? "onvm-only" :
               (ctx->cfg.combined_mode ? "combined" : "standard"));
        printf("queue=%d\n", ctx->cfg.xsk_if_queue);
        printf("wait_mode=%s\n", ctx->cfg.xsk_poll_mode ? "poll" : "busy-wait");
        printf("base_core=%d\n", ctx->core_base);
        printf("native_chain_length=%u\n",
               ctx->cfg.bench_onvm_only ? 0 :
               afxdp_chain_spec_count(ctx->cfg.nf_chain_spec));
        printf("onvm_chain_length=%u\n",
               ctx->cfg.combined_mode ? ctx->cfg.onvm_chain_length : 0);
#ifdef AFXDP_PROFILE_DEMAND
        printf("profile_demand=1\n");
#endif
#ifdef AFXDP_PROFILE_INGRESS
        printf("profile_ingress=1\n");
        printf("profile_ingress_residence_shift=%u\n",
               (unsigned)AFXDP_INGRESS_RESIDENCE_SHIFT);
#endif
        printf("AFXDP_BUILD_INFO_END\n");
}

static void
afxdp_signal_handler(int signum) {
        (void)signum;
        if (g_ctx) {
                g_ctx->global_exit = true;
        }
}

/****************************************************************************
 *
 *                        ARGUMENT PARSING
 *
 ****************************************************************************/

static void
afxdp_print_usage(const char *prog) {
        fprintf(stderr,
                "Usage: %s [options]\n"
                "  -d <ifname>     Network interface to bind (required)\n"
                "  -D <ifname>     DPDK port interface (combined mode, Port 1)\n"
                "  -Q <queue_id>   RX queue index (default: %d)\n"
                "  -S              SKB (generic) XDP mode\n"
                "  -N              Native XDP mode\n"
                "  -c              Force copy mode\n"
                "  -z              Force zero-copy mode\n"
                "  -p              Use poll() instead of busy-wait\n"
                "  -f <file.o>     Custom XDP kernel object file\n"
                "  -P <progname>   XDP program section name\n"
                "  -C <chain>      NF chain spec (comma-separated, e.g. \"simple_forward,simple_forward\")\n"
                "  --bench-native-only  Run Port 0 native chain with all ONVM/Port 1 work disabled\n"
                "  --bench-onvm-only    Run Port 1 ONVM chain with all native/Port 0 work disabled\n"
                "  -L <count>      Number of supervised ONVM NFs (1..8, default: 2)\n"
                "  -W              Diagnostic mode: wait without launching ONVM NFs\n"
                "  -R <seconds>    ONVM NF readiness timeout (default: 10)\n"
                "  -v              Verbose output (enable stats)\n"
                "  -t <seconds>    Time to live (auto-shutdown)\n"
                "  -l <packets>    Packet limit (auto-shutdown)\n"
                "  -h              Show this help\n",
                prog, AFXDP_DEFAULT_QUEUE_ID);
}

static void
afxdp_parse_args(struct afxdp_config *cfg, int argc, char **argv) {
        int opt;
        bool onvm_option_seen = false;
        bool native_option_seen = false;
        static const struct option long_options[] = {
                { "bench-native-only", no_argument, NULL, 1000 },
                { "bench-onvm-only", no_argument, NULL, 1001 },
                { NULL, 0, NULL, 0 },
        };

        /* Set defaults */
        memset(cfg, 0, sizeof(*cfg));
        strncpy(cfg->ifname, AFXDP_DEFAULT_IFNAME, IF_NAMESIZE - 1);
        cfg->ifindex = -1;
        cfg->attach_mode = XDP_MODE_UNSPEC;
        cfg->xdp_flags = 0;
        cfg->xsk_bind_flags = 0;
        cfg->xsk_if_queue = AFXDP_DEFAULT_QUEUE_ID;
        cfg->xsk_poll_mode = false;
        cfg->custom_xdp_prog = false;
        cfg->xdp_obj_file[0] = '\0';
        cfg->xdp_prog_name[0] = '\0';
        cfg->stats_interval = AFXDP_STATS_INTERVAL;
        cfg->verbose = false;
        cfg->time_to_live = 0;
        cfg->pkt_limit = 0;
        cfg->nf_chain_spec[0] = '\0';
        cfg->use_real_nfs = false;
        cfg->onvm_diagnostic_wait = false;
        cfg->onvm_readiness_timeout = 10;
        cfg->onvm_chain_length = 2;

        cfg->combined_mode = false;
        cfg->bench_native_only = false;
        cfg->bench_onvm_only = false;
        cfg->dpdk_ifname[0] = '\0';
        cfg->dpdk_ifindex = -1;

        /* Reset getopt for re-entrant parsing (manager already parsed EAL args) */
        optind = 1;

        while ((opt = getopt_long(argc, argv, "d:D:Q:SNczpf:P:vt:l:C:L:WR:h",
                                  long_options, NULL)) != -1) {
                switch (opt) {
                case 1000:
                        cfg->bench_native_only = true;
                        break;
                case 1001:
                        cfg->bench_onvm_only = true;
                        break;
                case 'd':
                        strncpy(cfg->ifname, optarg, IF_NAMESIZE - 1);
                        cfg->ifname[IF_NAMESIZE - 1] = '\0';
                        break;
                case 'Q':
                        cfg->xsk_if_queue = atoi(optarg);
                        break;
                case 'S':
                        cfg->attach_mode = XDP_MODE_SKB;
                        cfg->xsk_bind_flags |= XDP_COPY;
                        break;
                case 'N':
                        cfg->attach_mode = XDP_MODE_NATIVE;
                        break;
                case 'c':
                        cfg->xsk_bind_flags |= XDP_COPY;
                        break;
                case 'z':
                        cfg->xsk_bind_flags |= XDP_ZEROCOPY;
                        break;
                case 'p':
                        cfg->xsk_poll_mode = true;
                        break;
                case 'f':
                        strncpy(cfg->xdp_obj_file, optarg, sizeof(cfg->xdp_obj_file) - 1);
                        cfg->custom_xdp_prog = true;
                        break;
                case 'P':
                        strncpy(cfg->xdp_prog_name, optarg, sizeof(cfg->xdp_prog_name) - 1);
                        break;
                case 'v':
                        cfg->verbose = true;
                        break;
                case 't':
                        cfg->time_to_live = (uint32_t)atoi(optarg);
                        break;
                case 'l':
                        cfg->pkt_limit = (uint64_t)atoll(optarg);
                        break;
                case 'C':
                        strncpy(cfg->nf_chain_spec, optarg,
                                sizeof(cfg->nf_chain_spec) - 1);
                        cfg->nf_chain_spec[sizeof(cfg->nf_chain_spec) - 1] = '\0';
                        cfg->use_real_nfs = true;
                        native_option_seen = true;
                        break;
                case 'L': {
                        char *end = NULL;
                        unsigned long count = strtoul(optarg, &end, 10);
                        if (!optarg[0] || !end || *end != '\0' ||
                            count < 1 || count > AFXDP_MAX_CHAIN_LENGTH) {
                                AFXDP_LOG_ERR("ONVM chain length must be 1..8");
                                exit(EXIT_FAILURE);
                        }
                        cfg->onvm_chain_length = (uint16_t)count;
                        onvm_option_seen = true;
                        break;
                }
                case 'D':
                        strncpy(cfg->dpdk_ifname, optarg, IF_NAMESIZE - 1);
                        cfg->dpdk_ifname[IF_NAMESIZE - 1] = '\0';
                        cfg->combined_mode = true;
                        break;
                case 'W':
                        cfg->onvm_diagnostic_wait = true;
                        onvm_option_seen = true;
                        break;
                case 'R':
                        cfg->onvm_readiness_timeout = (uint32_t)atoi(optarg);
                        if (cfg->onvm_readiness_timeout == 0)
                                cfg->onvm_readiness_timeout = 10;
                        onvm_option_seen = true;
                        break;
                case 'h':
                default:
                        afxdp_print_usage(argv[0]);
                        exit(EXIT_FAILURE);
                }
        }

        {
                const char *wake = getenv("AFXDP_NEED_WAKEUP");
                if (wake && strcmp(wake, "1") == 0) {
                        afxdp_need_wakeup = true;
                        cfg->xsk_bind_flags |= XDP_USE_NEED_WAKEUP;
                        AFXDP_LOG_INFO("AF_XDP need_wakeup enabled: kernel kicks only on request");
                } else if (wake && *wake && strcmp(wake, "0") != 0) {
                        AFXDP_LOG_ERR("AFXDP_NEED_WAKEUP must be 0 or 1");
                        exit(EXIT_FAILURE);
                }
        }
        if (cfg->bench_native_only && cfg->bench_onvm_only) {
                AFXDP_LOG_ERR("benchmark isolation modes are mutually exclusive");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_native_only && cfg->combined_mode) {
                AFXDP_LOG_ERR("--bench-native-only cannot be combined with -D");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_native_only && onvm_option_seen) {
                AFXDP_LOG_ERR("--bench-native-only rejects ONVM options -L, -W, and -R");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_native_only) {
                const char *crosschain = getenv("AFXDP_CROSSCHAIN_MODE");
                if (crosschain && *crosschain && strcmp(crosschain, "off") != 0) {
                        AFXDP_LOG_ERR("--bench-native-only requires AFXDP_CROSSCHAIN_MODE=off");
                        exit(EXIT_FAILURE);
                }
                cfg->onvm_chain_length = 0;
        }
        if (cfg->bench_onvm_only && !cfg->combined_mode) {
                AFXDP_LOG_ERR("--bench-onvm-only requires -D <port1>");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_onvm_only && native_option_seen) {
                AFXDP_LOG_ERR("--bench-onvm-only rejects native chain option -C");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_onvm_only && cfg->onvm_diagnostic_wait) {
                AFXDP_LOG_ERR("--bench-onvm-only requires real ONVM NFs; -W is invalid");
                exit(EXIT_FAILURE);
        }
        if (cfg->bench_onvm_only) {
                const char *crosschain = getenv("AFXDP_CROSSCHAIN_MODE");
                if (crosschain && *crosschain && strcmp(crosschain, "off") != 0) {
                        AFXDP_LOG_ERR("--bench-onvm-only requires AFXDP_CROSSCHAIN_MODE=off");
                        exit(EXIT_FAILURE);
                }
        }

        /* Resolve interface index */
        cfg->ifindex = (int)if_nametoindex(cfg->ifname);
        if (cfg->ifindex <= 0) {
                AFXDP_LOG_ERR("Cannot find interface '%s': %s",
                              cfg->ifname, strerror(errno));
                exit(EXIT_FAILURE);
        }

        if (cfg->combined_mode) {
                cfg->dpdk_ifindex = (int)if_nametoindex(cfg->dpdk_ifname);
                if (cfg->dpdk_ifindex <= 0) {
                        AFXDP_LOG_ERR("Cannot find DPDK interface '%s': %s",
                                      cfg->dpdk_ifname, strerror(errno));
                        exit(EXIT_FAILURE);
                }
                if (strcmp(cfg->ifname, cfg->dpdk_ifname) == 0) {
                        AFXDP_LOG_ERR("Port 0 and Port 1 must be distinct interfaces");
                        exit(EXIT_FAILURE);
                }
        }

        /* Resolve each default independently so -f and -P can be used alone.
         * Manager builds embed the repository root and therefore do not
         * depend on the caller's working directory. */
        if (cfg->xdp_obj_file[0] == '\0') {
#ifdef AFXDP_REPO_ROOT
                snprintf(cfg->xdp_obj_file, sizeof(cfg->xdp_obj_file),
                         "%s/onvm/onvm_mgr/%s", AFXDP_REPO_ROOT,
                         AFXDP_DEFAULT_XDP_OBJ);
#else
                strncpy(cfg->xdp_obj_file, AFXDP_DEFAULT_XDP_OBJ,
                        sizeof(cfg->xdp_obj_file) - 1);
#endif
        }
        if (cfg->xdp_prog_name[0] == '\0')
                strncpy(cfg->xdp_prog_name, AFXDP_DEFAULT_XDP_PROG,
                        sizeof(cfg->xdp_prog_name) - 1);

        AFXDP_LOG_INFO("Configuration:");
        AFXDP_LOG_INFO("  Interface:   %s (index %d)", cfg->ifname, cfg->ifindex);
        AFXDP_LOG_INFO("  RX Queue:    %d", cfg->xsk_if_queue);
        AFXDP_LOG_INFO("  XDP Object:  %s", cfg->xdp_obj_file);
        AFXDP_LOG_INFO("  XDP Prog:    %s", cfg->xdp_prog_name);
        AFXDP_LOG_INFO("  Poll Mode:   %s", cfg->xsk_poll_mode ? "yes" : "no");
        AFXDP_LOG_INFO("  Verbose:     %s", cfg->verbose ? "yes" : "no");
        if (cfg->use_real_nfs)
                AFXDP_LOG_INFO("  NF Chain:    %s", cfg->nf_chain_spec);
        if (cfg->combined_mode) {
                AFXDP_LOG_INFO("  Combined:    yes");
                AFXDP_LOG_INFO("  ONVM Port:   %s (index %d)",
                               cfg->dpdk_ifname, cfg->dpdk_ifindex);
                AFXDP_LOG_INFO("  ONVM NFs:    %u", cfg->onvm_chain_length);
        }
        if (cfg->bench_native_only)
                AFXDP_LOG_INFO("  Benchmark:   native-only (Port 1 and ONVM disabled)");
        if (cfg->bench_onvm_only)
                AFXDP_LOG_INFO("  Benchmark:   ONVM-only (Port 0 and native chain disabled)");
        if (cfg->time_to_live)
                AFXDP_LOG_INFO("  TTL:         %u seconds", cfg->time_to_live);
        if (cfg->pkt_limit)
                AFXDP_LOG_INFO("  Pkt Limit:   %lu", cfg->pkt_limit);
        if (cfg->use_real_nfs)
                AFXDP_LOG_INFO("  NF Chain:    %s", cfg->nf_chain_spec);
}

static unsigned
afxdp_chain_spec_count(const char *spec) {
        unsigned count = 1;

        if (!spec || !*spec)
                return 1;
        for (; *spec; spec++)
                if (*spec == ',')
                        count++;
        return count;
}

static int
afxdp_parse_core_list(const char *name, int *cores, unsigned needed) {
        const char *value = getenv(name);
        char *copy;
        char *save = NULL;
        char *token;
        unsigned count = 0;

        if (!value || !*value)
                return 0;
        copy = strdup(value);
        if (!copy)
                return -ENOMEM;
        for (token = strtok_r(copy, ",", &save); token;
             token = strtok_r(NULL, ",", &save)) {
                char *end = NULL;
                long core;
                if (count >= AFXDP_MAX_CHAIN_LENGTH) {
                        free(copy);
                        return -E2BIG;
                }
                errno = 0;
                core = strtol(token, &end, 10);
                if (errno || !end || *end != '\0' || core < 0 ||
                    core >= CPU_SETSIZE) {
                        free(copy);
                        return -EINVAL;
                }
                cores[count++] = (int)core;
        }
        free(copy);
        return count >= needed ? 1 : -ENOSPC;
}

static int
afxdp_validate_planned_core(int core, const char *role) {
        long online = sysconf(_SC_NPROCESSORS_CONF);

        if (core < 0 || core >= online || !rte_lcore_is_enabled((unsigned)core)) {
                AFXDP_LOG_ERR("core plan: %s core %d is not online and EAL-enabled",
                              role, core);
                return -EINVAL;
        }
        return 0;
}

static int
afxdp_configure_core_plan(struct afxdp_manager_ctx *ctx) {
        unsigned native_nfs = ctx->cfg.bench_onvm_only
                ? 0 : afxdp_chain_spec_count(ctx->cfg.nf_chain_spec);
        unsigned onvm_nfs = ctx->cfg.combined_mode
                ? ctx->cfg.onvm_chain_length : 0;
        int used[2 * AFXDP_MAX_CHAIN_LENGTH + 5];
        const char *roles[2 * AFXDP_MAX_CHAIN_LENGTH + 5];
        unsigned used_count = 0;
        const char *manager_env;
        char *end = NULL;
        int ret;

        ctx->port0_rx_core = ctx->core_base;
        ctx->port0_tx_core = ctx->core_base + 1;
        ctx->manager_core = ctx->core_base + 3;
        ctx->port1_rx_core = ctx->core_base + 4;
        ctx->port1_tx_core = ctx->core_base + 5;
        for (unsigned i = 0; i < AFXDP_MAX_CHAIN_LENGTH; i++) {
                ctx->native_nf_cores[i] = ctx->core_base + 2 + (int)i;
                ctx->onvm_nf_cores[i] = ctx->core_base + 6 + (int)i;
        }

        if (afxdp_override_core("AFXDP_PORT0_RX_CORE", &ctx->port0_rx_core) ||
            afxdp_override_core("AFXDP_PORT0_TX_CORE", &ctx->port0_tx_core) ||
            afxdp_override_core("AFXDP_PORT1_RX_CORE", &ctx->port1_rx_core) ||
            afxdp_override_core("AFXDP_PORT1_TX_CORE", &ctx->port1_tx_core)) {
                AFXDP_LOG_ERR("invalid RX/TX worker core override");
                return -EINVAL;
        }

        manager_env = getenv("AFXDP_MANAGER_CORE");
        if (manager_env && *manager_env) {
                long core;
                errno = 0;
                core = strtol(manager_env, &end, 10);
                if (errno || !end || *end != '\0' || core < 0 ||
                    core >= CPU_SETSIZE)
                        return -EINVAL;
                ctx->manager_core = (int)core;
        }
        ret = afxdp_parse_core_list("AFXDP_NATIVE_NF_CORES",
                                    ctx->native_nf_cores, native_nfs);
        if (ret < 0) {
                AFXDP_LOG_ERR("core plan: AFXDP_NATIVE_NF_CORES needs %u valid cores",
                              native_nfs);
                return ret;
        }
        ret = afxdp_parse_core_list("AFXDP_ONVM_NF_CORES",
                                    ctx->onvm_nf_cores, onvm_nfs);
        if (ret < 0) {
                AFXDP_LOG_ERR("core plan: AFXDP_ONVM_NF_CORES needs %u valid cores",
                              onvm_nfs);
                return ret;
        }

#define ADD_CORE(core_value, role_value) do { \
        int planned = (core_value); \
        if (afxdp_validate_planned_core(planned, (role_value)) != 0) \
                return -EINVAL; \
        for (unsigned core_i = 0; core_i < used_count; core_i++) { \
                if (used[core_i] == planned) { \
                        AFXDP_LOG_ERR("core plan overlap: %s and %s both use core %d", \
                                      roles[core_i], (role_value), planned); \
                        return -EINVAL; \
                } \
        } \
        used[used_count] = planned; \
        roles[used_count++] = (role_value); \
} while (0)

        if (!ctx->cfg.bench_onvm_only) {
                ADD_CORE(ctx->port0_rx_core, "port0-rx");
                if (native_nfs > 1) {
                        ADD_CORE(ctx->port0_tx_core, "port0-tx");
                        for (unsigned i = 0; i < native_nfs; i++)
                                ADD_CORE(ctx->native_nf_cores[i], "native-nf");
                }
        }
        ADD_CORE(ctx->manager_core, "manager");
        if (ctx->cfg.combined_mode) {
                ADD_CORE(ctx->port1_rx_core, "port1-rx");
                ADD_CORE(ctx->port1_tx_core, "port1-tx");
                for (unsigned i = 0; i < onvm_nfs; i++)
                        ADD_CORE(ctx->onvm_nf_cores[i], "onvm-nf");
        }
#undef ADD_CORE

        if (ctx->cfg.bench_onvm_only)
                AFXDP_LOG_INFO("Core plan: p0-rx=disabled p0-tx=disabled "
                               "manager=%d p1-rx=%d p1-tx=%d",
                               ctx->manager_core, ctx->port1_rx_core,
                               ctx->port1_tx_core);
        else if (ctx->cfg.combined_mode)
                AFXDP_LOG_INFO("Core plan: p0-rx=%d p0-tx=%d manager=%d p1-rx=%d p1-tx=%d",
                               ctx->port0_rx_core, ctx->port0_tx_core,
                               ctx->manager_core, ctx->port1_rx_core,
                               ctx->port1_tx_core);
        else
                AFXDP_LOG_INFO("Core plan: p0-rx=%d p0-tx=%d manager=%d "
                               "p1-rx=disabled p1-tx=disabled",
                               ctx->port0_rx_core, ctx->port0_tx_core,
                               ctx->manager_core);
        for (unsigned i = 0; i < native_nfs; i++)
                AFXDP_LOG_INFO("Core plan: native NF %u=%d", i,
                               native_nfs == 1 ? ctx->port0_rx_core
                                               : ctx->native_nf_cores[i]);
        for (unsigned i = 0; i < onvm_nfs; i++)
                AFXDP_LOG_INFO("Core plan: ONVM NF %u=%d", i + 1,
                               ctx->onvm_nf_cores[i]);
        return 0;
}

/****************************************************************************
 *
 *           HUGEPAGE UMEM BUFFER MANAGEMENT
 *
 ****************************************************************************/

/*
 * Read the NUMA node of a network interface from sysfs.
 * Returns AFXDP_NUMA_NODE_UNKNOWN if the file is absent or unreadable
 * (single-socket machine, virtual interface, etc.).
 */
static int
afxdp_get_nic_numa_node(const char *ifname) {
        char path[256];
        FILE *f;
        int node = AFXDP_NUMA_NODE_UNKNOWN;

        snprintf(path, sizeof(path),
                 "/sys/class/net/%s/device/numa_node", ifname);
        f = fopen(path, "r");
        if (f) {
                if (fscanf(f, "%d", &node) != 1)
                        node = AFXDP_NUMA_NODE_UNKNOWN;
                fclose(f);
        }
        return node;
}

/*
 * Bind a virtual memory range to a specific NUMA node using mbind(2).
 * Uses MPOL_BIND | MPOL_MF_MOVE so that any pages already faulted in
 * are migrated to the target node.
 * Uses raw syscall to avoid introducing a libnuma dependency.
 */
static int
afxdp_bind_numa(void *addr, uint64_t size, int numa_node) {
        unsigned long nodemask = 0;

        if (numa_node < 0 || numa_node >= (int)(sizeof(nodemask) * 8))
                return -EINVAL;

        nodemask = 1UL << numa_node;

        /*
         * mbind(addr, len, MPOL_BIND=2, nodemask, maxnode, MPOL_MF_MOVE=2)
         * maxnode must be > the highest set bit index, so sizeof*8+1.
         */
        if (syscall(__NR_mbind, (long)addr, size,
                    2L /* MPOL_BIND */,
                    &nodemask, (unsigned long)(sizeof(nodemask) * 8 + 1),
                    2UL /* MPOL_MF_MOVE */) != 0) {
                AFXDP_LOG_WARN("mbind to NUMA node %d failed: %s",
                               numa_node, strerror(errno));
                return -errno;
        } else {
                AFXDP_LOG_INFO("UMEM bound to NUMA node %d", numa_node);
        }
        return 0;
}

/*
 * Allocate the UMEM packet buffer.
 *
 * Uses mmap(MAP_HUGETLB | MAP_HUGE_2MB) for guaranteed 2 MiB backing.
 * Regular-page fallback is deliberately disabled for this implementation.
 *
 * If ifname is non-NULL and NUMA node detection succeeds, the buffer
 * is bound to that node via mbind().
 *
 * Sets ctx->packet_buffer, ctx->packet_buffer_size,
 *      ctx->packet_buffer_size_aligned, ctx->use_hugepages.
 */
static int
afxdp_alloc_hugepage_buffer(struct afxdp_manager_ctx *ctx,
                             const char *ifname) {
        uint64_t size = AFXDP_UMEM_HUGEPAGE_ALIGNED;
        void *buf;

        buf = mmap(NULL, size,
                   PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_HUGETLB | MAP_HUGE_2MB,
                   -1, 0);

        if (buf == MAP_FAILED) {
                AFXDP_LOG_ERR("hugepage mmap failed (%s); regular-page "
                              "fallback is disabled", strerror(errno));
                return -errno;
        } else {
                ctx->use_hugepages = true;
                if (ifname) {
                        int node = afxdp_get_nic_numa_node(ifname);
                        if (node >= 0 && afxdp_bind_numa(buf, size, node) != 0) {
                                munmap(buf, size);
                                return -EXDEV;
                        }
                }
        }

        ctx->packet_buffer              = buf;
        ctx->packet_buffer_size         = (uint64_t)AFXDP_NUM_FRAMES
                                          * AFXDP_FRAME_SIZE;
        ctx->packet_buffer_size_aligned = size;
        return 0;
}

/*
 * Public pre-allocation entry point — called from main() BEFORE
 * rte_eal_init() to claim the UMEM hugepages from the kernel pool.
 *
 * NUMA binding is deferred: the interface name is not yet known here
 * (it comes from AF_XDP argument parsing).  afxdp_init() will apply
 * mbind() once the interface is resolved.
 */
int
afxdp_preallocate_hugepages(struct afxdp_manager_ctx *ctx,
                             const char *ifname) {
        int ret;

        if (ctx->packet_buffer) {
                AFXDP_LOG_WARN("afxdp_preallocate_hugepages called twice; "
                               "ignoring second call");
                return 0;
        }
#ifdef AFXDP_VALIDATION
        if (getenv("AFXDP_TEST_FAIL_UMEM_ALLOC")) {
                AFXDP_LOG_ERR("validation fault: simulated UMEM allocation failure");
                return -ENOMEM;
        }
#endif

        AFXDP_LOG_INFO("Pre-allocating UMEM buffer (%llu KB) "
                       "before rte_eal_init()",
                       AFXDP_UMEM_HUGEPAGE_ALIGNED / 1024);

        ret = afxdp_alloc_hugepage_buffer(ctx, ifname);
        if (ret == 0) {
                ctx->hugepage_preallocated = true;
                AFXDP_LOG_INFO("UMEM pre-allocation succeeded "
                               "(MAP_HUGETLB, %lu KB)",
                               ctx->packet_buffer_size_aligned / 1024);
        }
        return ret;
}

int
afxdp_early_init(struct afxdp_manager_ctx *ctx, int argc, char **argv) {
        const char *port0 = AFXDP_DEFAULT_IFNAME;
        const char *port1 = NULL;
        bool bench_native_only = false;
        bool bench_onvm_only = false;
        int first = 1;
        int separator = -1;
        int node0;

        for (int i = 1; i < argc; i++) {
                if (strcmp(argv[i], "--") == 0) {
                        separator = i;
                        break;
                }
        }
        if (separator >= 0)
                first = separator + 1;

        for (int i = first; i < argc; i++) {
                if (strcmp(argv[i], "-d") == 0 && i + 1 < argc)
                        port0 = argv[++i];
                else if (strcmp(argv[i], "-D") == 0 && i + 1 < argc)
                        port1 = argv[++i];
                else if (strcmp(argv[i], "--bench-native-only") == 0)
                        bench_native_only = true;
                else if (strcmp(argv[i], "--bench-onvm-only") == 0)
                        bench_onvm_only = true;
        }

#ifdef USE_COMBINED
        if (!port1 && !bench_native_only) {
                AFXDP_LOG_ERR("combined mode requires -D <port1>; place "
                              "application arguments after --, or select "
                              "--bench-native-only");
                return -EINVAL;
        }
#endif
        if (bench_native_only && bench_onvm_only) {
                AFXDP_LOG_ERR("benchmark isolation modes are mutually exclusive");
                return -EINVAL;
        }
        if (bench_native_only && port1) {
                AFXDP_LOG_ERR("--bench-native-only cannot be combined with -D");
                return -EINVAL;
        }
        if (port1 && strcmp(port0, port1) == 0) {
                AFXDP_LOG_ERR("Port 0 and Port 1 must be distinct interfaces");
                return -EINVAL;
        }

        const char *umem_if = bench_onvm_only ? port1 : port0;
        node0 = afxdp_get_nic_numa_node(umem_if);
        if (node0 == AFXDP_NUMA_NODE_UNKNOWN) {
                AFXDP_LOG_ERR("cannot determine NUMA node for UMEM interface '%s'",
                              umem_if);
                return -ENODEV;
        }
        ctx->umem_numa_node = node0;
        {
                char path[128];
                char cpulist[128];
                int first_cpu = -1, last_cpu = -1;
                FILE *cpu_file;
                snprintf(path, sizeof(path),
                         "/sys/devices/system/node/node%d/cpulist", node0);
                cpu_file = fopen(path, "r");
                if (!cpu_file || !fgets(cpulist, sizeof(cpulist), cpu_file)) {
                        if (cpu_file) fclose(cpu_file);
                        AFXDP_LOG_ERR("cannot read NUMA CPU list: %s", path);
                        return -ENODEV;
                }
                fclose(cpu_file);
                if (sscanf(cpulist, "%d-%d", &first_cpu, &last_cpu) != 2 ||
                    last_cpu - first_cpu + 1 < 8) {
                        AFXDP_LOG_ERR("NUMA node %d needs at least 8 contiguous "
                                      "CPUs; found '%s'", node0, cpulist);
                        return -ENOSPC;
                }
                ctx->core_base = first_cpu;
        }

        if (port1) {
                int node1 = afxdp_get_nic_numa_node(port1);
                if (node1 == AFXDP_NUMA_NODE_UNKNOWN) {
                        AFXDP_LOG_ERR("cannot determine NUMA node for Port 1 '%s'", port1);
                        return -ENODEV;
                }
                if (node0 != node1) {
                        AFXDP_LOG_ERR("ports are on different NUMA nodes "
                                      "(%s=%d, %s=%d); remote memory is disabled",
                                      port0, node0, port1, node1);
                        return -EXDEV;
                }
        }

        AFXDP_LOG_INFO("Early configuration: port0=%s port1=%s NUMA=%d",
                       bench_onvm_only ? "disabled" : port0,
                       port1 ? port1 : "disabled", node0);
        ctx->eal_socket_mem_mb = AFXDP_DPDK_SOCKET_MEM_MB;
        if (port1) {
                /* Zero copy: the UMEM must be DPDK memory so ONVM NF
                 * secondaries see it at the same address. It is reserved as
                 * a memzone after rte_eal_init(), inside --socket-mem. */
                ctx->umem_in_memzone = true;
                ctx->eal_socket_mem_mb +=
                        (uint32_t)(AFXDP_UMEM_HUGEPAGE_ALIGNED >> 20) +
                        AFXDP_ZC_POOL_SOCKET_MEM_MB;
                AFXDP_LOG_INFO("Zero-copy combined mode: UMEM will be a DPDK "
                               "memzone (EAL socket memory %u MB)",
                               ctx->eal_socket_mem_mb);
                return 0;
        }
        return afxdp_preallocate_hugepages(ctx, umem_if);
}

/****************************************************************************
 *
 *             HUGEPAGE STATUS REPORTING (for testing / diagnostics)
 *
 *   Prints a structured summary proving whether the UMEM is actually
 *   backed by 2 MiB hugepages at three levels:
 *
 *   Level 1 — mmap return value:
 *     ctx->use_hugepages == true  → mmap(MAP_HUGETLB) returned non-MAP_FAILED
 *
 *   Level 2 — /proc/meminfo:
 *     Shows the system-wide hugepage pool state (Total / Free / Reserved).
 *     HugePages_Rsvd increases by the number of pages claimed by this mmap.
 *
 *   Level 3 — /proc/self/smaps:
 *     The MMUPageSize: field for the UMEM virtual address range confirms
 *     the kernel is using 2048 kB (2 MiB) pages for this mapping.
 *     This is the definitive per-mapping proof.
 *
 ****************************************************************************/

static void
afxdp_print_hugepage_status(struct afxdp_manager_ctx *ctx) {
        FILE *f;
        char line[512];
        uintptr_t buf_addr  = (uintptr_t)ctx->packet_buffer;
        uintptr_t buf_end   = buf_addr + ctx->packet_buffer_size_aligned;
        bool in_range       = false;
        bool mmu_found      = false;

        printf("\n");
        printf("+---------------------------------------------------------+\n");
        printf("|           UMEM Hugepage Status Report                   |\n");
        printf("+---------------------------------------------------------+\n");
        printf("  Buffer address    : %p\n", ctx->packet_buffer);
        printf("  Buffer size       : %lu KB (%lu frames x %u B)\n",
               ctx->packet_buffer_size_aligned / 1024,
               (unsigned long)AFXDP_NUM_FRAMES, AFXDP_FRAME_SIZE);
        printf("  Pre-allocated     : %s\n",
               ctx->hugepage_preallocated ? "yes (before rte_eal_init)" : "no");

        /* ---- Level 1: mmap result ---- */
        if (ctx->use_hugepages) {
                printf("  mmap(MAP_HUGETLB) : SUCCESS — kernel accepted hugepage request\n");
        } else {
                printf("  mmap(MAP_HUGETLB) : FAILED — startup policy requires failure\n");
        }

        /* ---- Level 2: /proc/meminfo ---- */
        f = fopen("/proc/meminfo", "r");
        if (f) {
                printf("  /proc/meminfo     :\n");
                while (fgets(line, sizeof(line), f)) {
                        if (strncmp(line, "HugePages_", 10) == 0 ||
                            strncmp(line, "Hugepagesize:", 13) == 0)
                                printf("    %s", line);
                }
                fclose(f);
        }

        /* ---- Level 3: /proc/self/smaps ---- */
        if (!ctx->use_hugepages) {
                printf("+---------------------------------------------------------+\n\n");
                return;
        }

        f = fopen("/proc/self/smaps", "r");
        if (!f) {
                printf("  /proc/self/smaps  : cannot open (%s)\n", strerror(errno));
                printf("+---------------------------------------------------------+\n\n");
                return;
        }

        printf("  /proc/self/smaps  :\n");
        while (fgets(line, sizeof(line), f)) {
                uintptr_t start = 0, end = 0;

                /* Detect a new VMA header line (hex-hex perms ...) */
                if (sscanf(line, "%lx-%lx", &start, &end) == 2) {
                        in_range = (buf_addr >= start && buf_addr < end);
                        if (in_range)
                                printf("    VMA: %s", line);
                        continue;
                }

                if (!in_range)
                        continue;

                /* Print the lines that matter for hugepage verification */
                if (strncmp(line, "MMUPageSize:",   11) == 0 ||
                    strncmp(line, "AnonHugePages:", 14) == 0 ||
                    strncmp(line, "Size:",           5) == 0) {
                        printf("    %s", line);
                }

                /* MMUPageSize is the conclusive field */
                if (strncmp(line, "MMUPageSize:", 12) == 0) {
                        unsigned long pg_kb = 0;
                        sscanf(line + 12, " %lu kB", &pg_kb);
                        if (pg_kb >= 2048)
                                printf("  VERIFIED: UMEM is backed by %lu KiB hugepages ✓\n",
                                       pg_kb);
                        else
                                printf("  WARNING:  MMUPageSize is %lu KiB — not 2 MiB hugepages!\n",
                                       pg_kb);
                        mmu_found = true;
                        /* Once we've found MMUPageSize for this range, stop */
                        if (buf_end <= end)
                                break;
                }
        }
        fclose(f);

        if (!mmu_found)
                printf("  smaps: UMEM mapping not found — run as root or check /proc access\n");

        printf("+---------------------------------------------------------+\n\n");
}

/****************************************************************************
 *
 *                       PRE-FLIGHT SAFETY CHECKS
 *
 *   Validates the system environment before any XDP/BPF kernel
 *   interaction.  If any check fails the eBPF program is never
 *   loaded, preventing potential kernel panics or crashes.
 *
 ****************************************************************************/

static const char *afxdp_native_xdp_drivers[] = {
        "i40e", "ixgbe", "ixgbevf", "mlx5_core", "mlx4_en",
        "ice", "bnxt_en", "nfp", "qede", "ena",
        "virtio_net", "veth", "tun", "thunderx",
        "dpaa2-eth", "mvneta", "mvpp2", "sfc",
        NULL
};

static int
afxdp_preflight_checks(struct afxdp_config *cfg) {
        char path[512];
        char buf[256];
        FILE *f;
        int ret = 0;

        /* 1. Interface operstate — must be "up" */
        snprintf(path, sizeof(path),
                 "/sys/class/net/%s/operstate", cfg->ifname);
        f = fopen(path, "r");
        if (!f) {
                AFXDP_LOG_ERR("Preflight: cannot read interface state for '%s' "
                              "(%s) — interface may not exist",
                              cfg->ifname, strerror(errno));
                return -ENODEV;
        }
        if (fgets(buf, sizeof(buf), f)) {
                buf[strcspn(buf, "\n")] = '\0';
                if (strcmp(buf, "up") != 0) {
                        if (cfg->combined_mode) {
                                AFXDP_LOG_ERR("Preflight: combined profile requires "
                                              "interface '%s' up (state is '%s')",
                                              cfg->ifname, buf);
                                fclose(f);
                                return -ENETDOWN;
                        }
                        AFXDP_LOG_WARN("Preflight: interface '%s' is '%s' (not 'up'); "
                                       "continuing due to relaxed NIC-UP check",
                                       cfg->ifname, buf);
                        /*
                         * Relaxed preflight for virtual/tunnel interfaces (e.g., tun/tap)
                         * that may report operstate='unknown' while still being usable.
                         */
                        /* fclose(f); */
                        /* return -ENETDOWN; */
                }
        }
        fclose(f);

        /* 2. XDP native driver verification */
        snprintf(path, sizeof(path),
                 "/sys/class/net/%s/device/driver", cfg->ifname);
        ssize_t len = readlink(path, buf, sizeof(buf) - 1);
        if (len > 0) {
                buf[len] = '\0';
                const char *drv = strrchr(buf, '/');
                drv = drv ? drv + 1 : buf;

                if (cfg->attach_mode == XDP_MODE_NATIVE) {
                        bool supported = false;
                        for (int i = 0; afxdp_native_xdp_drivers[i]; i++) {
                                if (strcmp(drv, afxdp_native_xdp_drivers[i]) == 0) {
                                        supported = true;
                                        break;
                                }
                        }
                        if (!supported) {
                                AFXDP_LOG_ERR("Preflight: driver '%s' on '%s' is not "
                                              "known to support XDP native mode — "
                                              "use -S for SKB (generic) mode instead",
                                              drv, cfg->ifname);
                                return -ENOTSUP;
                        }
                }
        } else if (cfg->attach_mode == XDP_MODE_NATIVE) {
                AFXDP_LOG_ERR("Preflight: cannot determine driver for '%s' — "
                              "unable to verify XDP native support; "
                              "use -S for SKB (generic) mode if unsure",
                              cfg->ifname);
                return -ENOTSUP;
        }

        /* 3. RX queue bounds check */
        {
                int queue_count = 0;
                DIR *d;

                snprintf(path, sizeof(path),
                         "/sys/class/net/%s/queues", cfg->ifname);
                d = opendir(path);
                if (d) {
                        struct dirent *ent;
                        while ((ent = readdir(d)) != NULL) {
                                if (strncmp(ent->d_name, "rx-", 3) == 0)
                                        queue_count++;
                        }
                        closedir(d);
                }

                if (cfg->xsk_if_queue < 0 ||
                    (queue_count > 0 && cfg->xsk_if_queue >= queue_count)) {
                        AFXDP_LOG_ERR("Preflight: requested RX queue %d but '%s' "
                                      "has %d queues (valid: 0-%d)",
                                      cfg->xsk_if_queue, cfg->ifname,
                                      queue_count, queue_count - 1);
                        return -EINVAL;
                }
        }

        /* 4. XDP object file readability */
        if (access(cfg->xdp_obj_file, R_OK) != 0) {
                AFXDP_LOG_ERR("Preflight: XDP object file '%s' is not readable "
                              "(%s)", cfg->xdp_obj_file, strerror(errno));
                return -ENOENT;
        }

        /* 5. Kernel version >= 4.18 (minimum AF_XDP support) */
        {
                struct utsname uts;
                int major = 0, minor = 0;

                if (uname(&uts) == 0)
                        sscanf(uts.release, "%d.%d", &major, &minor);

                if (major < 4 || (major == 4 && minor < 18)) {
                        AFXDP_LOG_ERR("Preflight: kernel %s does not support "
                                      "AF_XDP (requires >= 4.18)", uts.release);
                        return -ENOTSUP;
                }
        }

        /* 6. Hugepage availability */
        f = fopen("/proc/meminfo", "r");
        if (f) {
                unsigned long hp_free = 0, hp_size_kb = 0;
                while (fgets(buf, sizeof(buf), f)) {
                        if (sscanf(buf, "HugePages_Free: %lu", &hp_free) == 1)
                                continue;
                        sscanf(buf, "Hugepagesize: %lu kB", &hp_size_kb);
                }
                fclose(f);

                if (hp_size_kb > 0) {
                        unsigned long needed = (AFXDP_UMEM_HUGEPAGE_ALIGNED
                                                + (hp_size_kb * 1024 - 1))
                                               / (hp_size_kb * 1024);
                        if (hp_free < needed) {
                                AFXDP_LOG_ERR("Preflight: only %lu free hugepages "
                                              "available, need %lu for UMEM",
                                              hp_free, needed);
                                return -ENOMEM;
                        }
                }
        }

        /* 7. Conflicting bind flags */
        if ((cfg->xsk_bind_flags & XDP_ZEROCOPY) &&
            (cfg->xsk_bind_flags & XDP_COPY)) {
                AFXDP_LOG_ERR("Preflight: both zero-copy (-z) and copy (-c) "
                              "modes requested — pick one");
                return -EINVAL;
        }

        /* 8. Zero-copy requires native mode */
        if ((cfg->xsk_bind_flags & XDP_ZEROCOPY) &&
            cfg->attach_mode == XDP_MODE_SKB) {
                AFXDP_LOG_ERR("Preflight: zero-copy (-z) is incompatible with "
                              "SKB mode (-S) — use native mode (-N) for "
                              "zero-copy, or use copy mode (-c) with SKB");
                return -EINVAL;
        }

        return ret;
}

/****************************************************************************
 *
 *                   UMEM MANAGEMENT (Shared Packet Buffer)
 *
 *   UMEM is a contiguous memory region registered with the kernel.
 *   It is divided into fixed-size frames. The kernel DMAs incoming
 *   packets directly into these frames (zero-copy) or copies into
 *   them (copy mode).
 *
 *   Frame ownership is tracked by two rings:
 *     Fill Ring:       user tells kernel "these frames are empty, use them"
 *     Completion Ring: kernel tells user  "these TX frames are done"
 *
 *   We manage a stack-based free-list of frame addresses for fast
 *   alloc/free without any locking (single-threaded access).
 *
 ****************************************************************************/

static struct afxdp_umem_info *
afxdp_configure_umem(void *buffer, uint64_t size) {
        struct afxdp_umem_info *umem;
        struct xsk_umem_config umem_cfg;
        int ret;

        umem = calloc(1, sizeof(*umem));
        if (!umem) {
                AFXDP_LOG_ERR("Failed to allocate umem info struct");
                return NULL;
        }

        memset(&umem_cfg, 0, sizeof(umem_cfg));
        umem_cfg.fill_size = AFXDP_FILL_RING_SIZE;
        umem_cfg.comp_size = AFXDP_COMP_RING_SIZE;
        umem_cfg.frame_size = AFXDP_FRAME_SIZE;
        umem_cfg.frame_headroom = XSK_UMEM__DEFAULT_FRAME_HEADROOM;
        umem_cfg.flags = 0;

        ret = xsk_umem__create(&umem->umem, buffer, size,
                               &umem->fq, &umem->cq, &umem_cfg);
        if (ret) {
                AFXDP_LOG_ERR("xsk_umem__create failed: %s", strerror(-ret));
                free(umem);
                return NULL;
        }
        umem->buffer = buffer;
        return umem;
}

/*
 * Allocate one UMEM frame from the thread-safe free-list.
 * Uses multi-consumer dequeue; Slice B is allocated by refill and TX.
 * Returns AFXDP_INVALID_UMEM_FRAME if pool is exhausted.
 */
/****************************************************************************
 *
 *                  XSK SOCKET CREATION & RING SETUP
 *
 *   An AF_XDP socket (XSK) is bound to a specific (interface, queue)
 *   pair. It has four rings:
 *     RX ring:         kernel → user (received packets)
 *     TX ring:         user → kernel (packets to transmit)
 *     Fill ring:       user → kernel (empty buffers for kernel to fill)
 *     Completion ring: kernel → user (TX buffers kernel is done with)
 *
 *   The socket configuration specifies ring sizes and binding flags
 *   (copy-mode vs zero-copy, XDP flags, etc.).
 *
 ****************************************************************************/

struct afxdp_frame_pool_iter {
        struct afxdp_socket_info *xsk;
        uintptr_t umem_base;
        uint32_t *seen;
        uint32_t bad;
};

static void
afxdp_frame_pool_iter_cb(struct rte_mempool *pool, void *opaque, void *obj,
                         unsigned obj_idx) {
        struct afxdp_frame_pool_iter *it = opaque;
        struct rte_mbuf *m = obj;
        uint64_t frame = (uint64_t)((uintptr_t)m->buf_addr - it->umem_base);
        uint32_t index;

        (void)pool;
        (void)obj_idx;
        if (!afxdp_frame_belongs_to_slice(it->xsk, frame)) {
                it->bad++;
                return;
        }
        index = (uint32_t)((frame - it->xsk->slice_byte_start) / AFXDP_FRAME_SIZE);
        if (it->seen[index]++) {
                it->bad++;
                return;
        }
        it->xsk->frame_mbuf[index] = m;
}

/*
 * Zero copy: one pinned-external-buffer mbuf per UMEM frame of this slice.
 * The pool is the slice's frame allocator. Cache size 0: NF processes free
 * directly into the shared ring, so no frame can be stranded in (or torn
 * with) a per-lcore cache of an NF that dies.
 */
static int
afxdp_create_frame_pool(struct afxdp_manager_ctx *ctx,
                        struct afxdp_socket_info *xsk, bool port1) {
        struct rte_pktmbuf_extmem ext;
        struct afxdp_frame_pool_iter it;
        struct rte_mempool *pool;
        /* Pool B is also the ONVM packet pool that stock NFs look up. */
        const char *name = port1 ? PKTMBUF_POOL_NAME : AFXDP_ZC_POOL_A_NAME;

        xsk->frame_mbuf = calloc(xsk->slice_frame_count, sizeof(void *));
        it.seen = calloc(xsk->slice_frame_count, sizeof(uint32_t));
        if (!xsk->frame_mbuf || !it.seen) {
                free(it.seen);
                free(xsk->frame_mbuf);
                xsk->frame_mbuf = NULL;
                return -ENOMEM;
        }
        ext = (struct rte_pktmbuf_extmem){
                .buf_ptr = (uint8_t *)ctx->packet_buffer + xsk->slice_byte_start,
                .buf_iova = RTE_BAD_IOVA,
                .buf_len = (size_t)xsk->slice_frame_count * AFXDP_FRAME_SIZE,
                .elt_size = AFXDP_FRAME_SIZE,
        };
        pool = rte_pktmbuf_pool_create_extbuf(
                name, xsk->slice_frame_count, 0, 0, AFXDP_FRAME_SIZE,
                ctx->umem_numa_node, &ext, 1);
        if (!pool) {
                AFXDP_LOG_ERR("%s pinned frame pool '%s' failed: %s",
                              xsk->role_name, name, rte_strerror(rte_errno));
                free(it.seen);
                free(xsk->frame_mbuf);
                xsk->frame_mbuf = NULL;
                return -ENOMEM;
        }
        it.xsk = xsk;
        it.umem_base = (uintptr_t)ctx->packet_buffer;
        it.bad = 0;
        rte_mempool_obj_iter(pool, afxdp_frame_pool_iter_cb, &it);
        for (uint32_t i = 0; i < xsk->slice_frame_count; i++)
                if (it.seen[i] != 1)
                        it.bad++;
        free(it.seen);
        if (it.bad || rte_mempool_avail_count(pool) != xsk->slice_frame_count) {
                AFXDP_LOG_ERR("%s frame pool is not a frame<->mbuf bijection "
                              "(bad=%u, available=%u)", xsk->role_name, it.bad,
                              rte_mempool_avail_count(pool));
                rte_mempool_free(pool);
                free(xsk->frame_mbuf);
                xsk->frame_mbuf = NULL;
                return -EINVAL;
        }
        xsk->frame_pool = pool;
#ifdef AFXDP_VALIDATION
        for (uint32_t i = 0; i < xsk->slice_frame_count; i++)
                xsk->frame_validation[i].state = AFXDP_FRAME_FREE;
#endif
        AFXDP_LOG_INFO("  zero-copy frame pool '%s': %u pinned mbufs over "
                       "frames %u..%u", name, xsk->slice_frame_count,
                       xsk->slice_start,
                       xsk->slice_start + xsk->slice_frame_count - 1);
        return 0;
}

static void
afxdp_free_frame_allocator(struct afxdp_socket_info *xsk) {
        if (!xsk)
                return;
        if (xsk->umem_frame_ring)
                rte_ring_free((struct rte_ring *)xsk->umem_frame_ring);
        xsk->umem_frame_ring = NULL;
        if (xsk->frame_pool)
                rte_mempool_free((struct rte_mempool *)xsk->frame_pool);
        xsk->frame_pool = NULL;
        free(xsk->frame_mbuf);
        xsk->frame_mbuf = NULL;
}

static struct afxdp_socket_info *
afxdp_configure_socket(struct afxdp_manager_ctx *ctx,
                       const char *ifname, int xsk_map_fd,
                       uint32_t slice_start, uint32_t slice_frames,
                       bool port1, bool shared) {
        struct xsk_socket_config xsk_cfg;
        struct afxdp_socket_info *xsk_info;
        struct afxdp_config *cfg = &ctx->cfg;
        uint32_t idx;
        uint32_t i;
        int ret;

        xsk_info = calloc(1, sizeof(*xsk_info));
        if (!xsk_info) {
                AFXDP_LOG_ERR("Failed to allocate xsk_socket_info");
                return NULL;
        }

        xsk_info->umem = ctx->umem;
        xsk_info->slice_start = slice_start;
        xsk_info->slice_frame_count = slice_frames;
        xsk_info->slice_byte_start = (uint64_t)slice_start * AFXDP_FRAME_SIZE;
        xsk_info->slice_byte_end = (uint64_t)(slice_start + slice_frames) *
                                   AFXDP_FRAME_SIZE;
        xsk_info->role_name = port1 ? "Port 1/Slice B" : "Port 0/Slice A";
#ifdef AFXDP_VALIDATION
        xsk_info->frame_validation = calloc(
                slice_frames, sizeof(*xsk_info->frame_validation));
        if (!xsk_info->frame_validation) {
                free(xsk_info);
                return NULL;
        }
#endif

        /* Configure the socket */
        xsk_cfg.rx_size = AFXDP_RX_RING_SIZE;
        xsk_cfg.tx_size = AFXDP_TX_RING_SIZE;
        xsk_cfg.xdp_flags = cfg->xdp_flags;
        xsk_cfg.bind_flags = cfg->xsk_bind_flags;

        /* The manager always owns the attached program and its XSKMAP. */
        xsk_cfg.libbpf_flags = XSK_LIBBPF_FLAGS__INHIBIT_PROG_LOAD;

        /*
         * Create the AF_XDP socket.
         *
         * For the first socket on a UMEM, use xsk_socket__create() which
         * registers the UMEM buffer with the kernel (setsockopt XDP_UMEM_REG).
         *
         * For subsequent sockets sharing the same UMEM, use
         * xsk_socket__create_shared() which skips UMEM re-registration and
         * instead shares via setsockopt(XDP_SHARED_UMEM).  This variant
         * also sets up independent Fill and Completion rings per socket,
         * which is required for DMA isolation between different NIC ports.
         */
        if (shared) {
                ret = xsk_socket__create_shared(&xsk_info->xsk, ifname,
                                                cfg->xsk_if_queue,
                                                ctx->umem->umem,
                                                &xsk_info->rx, &xsk_info->tx,
                                                &xsk_info->own_fq,
                                                &xsk_info->own_cq,
                                                &xsk_cfg);
                xsk_info->has_own_rings = true;
        } else {
                ret = xsk_socket__create(&xsk_info->xsk, ifname,
                                         cfg->xsk_if_queue, ctx->umem->umem,
                                         &xsk_info->rx, &xsk_info->tx,
                                         &xsk_cfg);
                xsk_info->has_own_rings = false;
        }
        if (ret) {
                AFXDP_LOG_ERR("xsk_socket__%s failed: %s",
                              shared ? "create_shared" : "create",
                              strerror(-ret));
#ifdef AFXDP_VALIDATION
                free(xsk_info->frame_validation);
#endif
                free(xsk_info);
                return NULL;
        }
        AFXDP_LOG_INFO("AF_XDP socket UMEM registration on %s: %s",
                       ifname, shared ? "shared (XDP_SHARED_UMEM)"
                                      : "owner (XDP_UMEM_REG)");

#ifdef AFXDP_VALIDATION
        {
                const char *fault = getenv("AFXDP_TEST_FAIL_XSKMAP_UPDATE");
                if (fault && ((!port1 && strcmp(fault, "port0") == 0) ||
                              (port1 && strcmp(fault, "port1") == 0))) {
                        AFXDP_LOG_ERR("validation fault: simulated %s XSKMAP update failure",
                                      port1 ? "Port 1" : "Port 0");
                        ret = -EIO;
                } else {
                        ret = xsk_socket__update_xskmap(xsk_info->xsk,
                                                        xsk_map_fd);
                }
        }
#else
        ret = xsk_socket__update_xskmap(xsk_info->xsk, xsk_map_fd);
#endif
        if (ret) {
                AFXDP_LOG_ERR("xsk_socket__update_xskmap failed: %s",
                              strerror(-ret));
                xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                free(xsk_info->frame_validation);
#endif
                free(xsk_info);
                return NULL;
        }
        AFXDP_LOG_INFO("Socket inserted into manager-owned XSKMAP (fd=%d)",
                       xsk_map_fd);

        {
                struct xdp_options opts;
                socklen_t opts_len = sizeof(opts);
                memset(&opts, 0, sizeof(opts));
                if (getsockopt(xsk_socket__fd(xsk_info->xsk), SOL_XDP,
                               XDP_OPTIONS, &opts, &opts_len) != 0) {
                        AFXDP_LOG_ERR("getsockopt(XDP_OPTIONS) failed on %s: %s",
                                      ifname, strerror(errno));
                        (void)bpf_map_delete_elem(xsk_map_fd,
                                                  &cfg->xsk_if_queue);
                        xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                        free(xsk_info->frame_validation);
#endif
                        free(xsk_info);
                        return NULL;
                }
                xsk_info->zero_copy_active =
                        (opts.flags & XDP_OPTIONS_ZEROCOPY) != 0;
                AFXDP_LOG_INFO("AF_XDP %s zero-copy active: %s", ifname,
                               xsk_info->zero_copy_active ? "yes" : "no");
                if ((cfg->xsk_bind_flags & XDP_ZEROCOPY) &&
                    !xsk_info->zero_copy_active) {
                        AFXDP_LOG_ERR("explicit zero-copy requested but kernel "
                                      "did not confirm it on %s", ifname);
                        (void)bpf_map_delete_elem(xsk_map_fd,
                                                  &cfg->xsk_if_queue);
                        xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                        free(xsk_info->frame_validation);
#endif
                        free(xsk_info);
                        return NULL;
                }
        }

        /* Zero copy (combined mode): the allocator is a pinned-extbuf mbuf
         * pool over exactly this slice's frames, one permanent mbuf each. */
        if (ctx->umem_in_memzone) {
                if (afxdp_create_frame_pool(ctx, xsk_info, port1) != 0) {
                        (void)bpf_map_delete_elem(xsk_map_fd,
                                                  &cfg->xsk_if_queue);
                        xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                        free(xsk_info->frame_validation);
#endif
                        free(xsk_info);
                        return NULL;
                }
        } else
        /* Initialize the thread-safe UMEM frame allocator (rte_ring MPMC).
         * Exact sizing makes it impossible for the observable free depth to
         * exceed the number of frames owned by this slice.
         * Port 1 has independent refill and compatibility-TX consumers. */
        {
                uint32_t ring_sz = slice_frames;
                char ring_name[64];
                snprintf(ring_name, sizeof(ring_name),
                         "afxdp_umem_frames_%u", slice_start);
                xsk_info->umem_frame_ring = rte_ring_create(
                        ring_name, ring_sz,
                        rte_socket_id(), port1
                                ? RING_F_EXACT_SZ
                                : (RING_F_EXACT_SZ | RING_F_SC_DEQ));
                if (!xsk_info->umem_frame_ring) {
                        AFXDP_LOG_ERR("Failed to create UMEM frame ring '%s'",
                                      ring_name);
                        (void)bpf_map_delete_elem(xsk_map_fd,
                                                  &cfg->xsk_if_queue);
                        xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                        free(xsk_info->frame_validation);
#endif
                        free(xsk_info);
                        return NULL;
                }
                for (i = slice_start; i < slice_start + slice_frames; i++) {
                        uint64_t frame = (uint64_t)i * AFXDP_FRAME_SIZE;
                        if (rte_ring_mp_enqueue(
                                    (struct rte_ring *)xsk_info->umem_frame_ring,
                                    (void *)(uintptr_t)frame) != 0) {
                                AFXDP_LOG_ERR("failed to seed %s frame allocator",
                                              xsk_info->role_name);
                                rte_ring_free((struct rte_ring *)
                                              xsk_info->umem_frame_ring);
                                (void)bpf_map_delete_elem(xsk_map_fd,
                                                          &cfg->xsk_if_queue);
                                xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
                                free(xsk_info->frame_validation);
#endif
                                free(xsk_info);
                                return NULL;
                        }
#ifdef AFXDP_VALIDATION
                        xsk_info->frame_validation[i - slice_start].state =
                                AFXDP_FRAME_FREE;
#endif
                }
        }

        /*
         * Pre-populate the Fill Ring with empty buffers so the kernel
         * has frames to receive packets into immediately.
         */
        {
                struct xsk_ring_prod *fq = AFXDP_XSK_FQ(xsk_info);
                uint64_t frames[AFXDP_FILL_RING_SIZE];
                uint32_t bootstrap_count = 0;

                while (bootstrap_count < AFXDP_FILL_RING_SIZE) {
                        uint32_t allocated = afxdp_alloc_umem_frames(
                                xsk_info, &frames[bootstrap_count],
                                AFXDP_FILL_RING_SIZE - bootstrap_count);
                        if (allocated == 0)
                                break;
                        bootstrap_count += allocated;
                }
                if (bootstrap_count != AFXDP_FILL_RING_SIZE) {
                        AFXDP_LOG_ERR("UMEM pool exhausted during fill bootstrap "
                                      "after %u of %u frames",
                                      bootstrap_count, AFXDP_FILL_RING_SIZE);
                        goto fail_socket_allocator;
                }
                ret = xsk_ring_prod__reserve(fq, bootstrap_count, &idx);
                if (ret != (int)bootstrap_count) {
                        AFXDP_LOG_ERR("Failed to reserve fill ring entries: "
                                      "got %d, need %u", ret, bootstrap_count);
                        goto fail_socket_allocator;
                }
                for (i = 0; i < bootstrap_count; i++) {
                        (void)afxdp_frame_transition(
                                xsk_info, frames[i], AFXDP_FRAME_ALLOCATED,
                                AFXDP_FRAME_FILL);
                        *xsk_ring_prod__fill_addr(fq, idx + i) = frames[i];
                }
                xsk_ring_prod__submit(fq, bootstrap_count);
                AFXDP_COUNTER_ADD(&xsk_info->stats, fill_submitted,
                                  bootstrap_count);
        }

        AFXDP_LOG_INFO("AF_XDP socket created on %s queue %d",
                       ifname, cfg->xsk_if_queue);
        AFXDP_LOG_INFO("  RX ring: %u  TX ring: %u  Fill ring: %u  Comp ring: %u",
                       AFXDP_RX_RING_SIZE, AFXDP_TX_RING_SIZE,
                       AFXDP_FILL_RING_SIZE, AFXDP_COMP_RING_SIZE);
        AFXDP_LOG_INFO("  UMEM slice: frames %u..%u (%u frames, %lu KB)",
                       slice_start, slice_start + slice_frames - 1,
                       slice_frames,
                       ((unsigned long)slice_frames * AFXDP_FRAME_SIZE) / 1024);

        return xsk_info;

fail_socket_allocator:
        /* No descriptors were submitted on this failure path. */
        afxdp_free_frame_allocator(xsk_info);
        (void)bpf_map_delete_elem(xsk_map_fd, &cfg->xsk_if_queue);
        xsk_socket__delete(xsk_info->xsk);
#ifdef AFXDP_VALIDATION
        free(xsk_info->frame_validation);
#endif
        free(xsk_info);
        return NULL;
}

/****************************************************************************
 *
 *                      TX COMPLETION HANDLING
 *
 *   After userspace submits descriptors on the TX ring, the kernel
 *   asynchronously transmits them. Once done, the kernel places the
 *   consumed descriptors on the Completion Ring. We must drain the
 *   Completion Ring to reclaim those UMEM frames for reuse.
 *
 ****************************************************************************/

void
afxdp_complete_tx(struct afxdp_socket_info *xsk) {
        unsigned int completed;
        uint32_t idx_cq;

        if (__atomic_load_n(&xsk->outstanding_tx, __ATOMIC_RELAXED) == 0)
                return;

        /*
         * Kick the kernel to process our TX ring.
         * MSG_DONTWAIT ensures we don't block if kernel is busy.
         */
        if (!afxdp_need_wakeup || xsk_ring_prod__needs_wakeup(&xsk->tx))
                (void)sendto(xsk_socket__fd(xsk->xsk), NULL, 0,
                             MSG_DONTWAIT, NULL, 0);

        /* Drain the Completion Ring: reclaim UMEM frames */
        {
                struct xsk_ring_cons *cq = AFXDP_XSK_CQ(xsk);
                completed = xsk_ring_cons__peek(cq,
                                                AFXDP_RX_BATCH_SIZE, &idx_cq);
                AFXDP_INGRESS_CQ_BATCH(xsk, completed, AFXDP_RX_BATCH_SIZE);
                if (completed > 0) {
                        uint64_t frames[AFXDP_RX_BATCH_SIZE];
                        uint32_t reclaim_count = 0;
                        for (unsigned int i = 0; i < completed; i++) {
                                uint64_t frame = *xsk_ring_cons__comp_addr(
                                        cq, idx_cq++);
                                if (afxdp_frame_transition(
                                            xsk, frame, AFXDP_FRAME_TX,
                                            AFXDP_FRAME_COMPLETION))
                                        frames[reclaim_count++] = frame;
                        }
                        (void)afxdp_free_umem_frames(xsk, frames,
                                                     reclaim_count);
                        xsk_ring_cons__release(cq, completed);
                        AFXDP_COUNTER_ADD(&xsk->stats, tx_completions,
                                          completed);
                        AFXDP_DEMAND_AUX(completed);
                        uint32_t outstanding = __atomic_load_n(
                                &xsk->outstanding_tx, __ATOMIC_RELAXED);
                        __atomic_fetch_sub(&xsk->outstanding_tx,
                                           completed < outstanding
                                                   ? completed : outstanding,
                                           __ATOMIC_RELAXED);
                }
        }
}

/*
 * Drain-only variant: reclaim UMEM frames from the CQ without
 * issuing a sendto() syscall. Used at the top of the TX thread
 * loop to free frames quickly so the RX thread can refill the
 * Fill Ring. The kernel kick is done separately after egress.
 */
static void
afxdp_drain_cq(struct afxdp_socket_info *xsk) {
        unsigned int completed;
        uint32_t idx_cq;

        if (__atomic_load_n(&xsk->outstanding_tx, __ATOMIC_RELAXED) == 0)
                return;

        {
                struct xsk_ring_cons *cq = AFXDP_XSK_CQ(xsk);
                completed = xsk_ring_cons__peek(cq,
                                                AFXDP_RX_BATCH_SIZE, &idx_cq);
                AFXDP_INGRESS_CQ_BATCH(xsk, completed, AFXDP_RX_BATCH_SIZE);
                if (completed > 0) {
                        uint64_t frames[AFXDP_RX_BATCH_SIZE];
                        uint32_t reclaim_count = 0;
                        for (unsigned int i = 0; i < completed; i++) {
                                uint64_t frame = *xsk_ring_cons__comp_addr(
                                        cq, idx_cq++);
                                if (afxdp_frame_transition(
                                            xsk, frame, AFXDP_FRAME_TX,
                                            AFXDP_FRAME_COMPLETION))
                                        frames[reclaim_count++] = frame;
                        }
                        (void)afxdp_free_umem_frames(xsk, frames,
                                                     reclaim_count);
                        xsk_ring_cons__release(cq, completed);
                        AFXDP_COUNTER_ADD(&xsk->stats, tx_completions,
                                          completed);
                        AFXDP_DEMAND_AUX(completed);
                        uint32_t outstanding = __atomic_load_n(
                                &xsk->outstanding_tx, __ATOMIC_RELAXED);
                        __atomic_fetch_sub(&xsk->outstanding_tx,
                                           completed < outstanding
                                                   ? completed : outstanding,
                                           __ATOMIC_RELAXED);
                }
        }
}

/*
 * TX completion handling for a pass that submitted nothing. In zero-copy mode
 * only reclaim: the pass that submitted descriptors already kicked
 * (afxdp_complete_tx), the driver keeps transmitting from its own poll loop,
 * and repeating the sendto() on every idle pass only makes it re-poll the
 * queue's interrupt CPU, which also does that port's RX. In copy mode the
 * kernel transmits only inside sendto(), a bounded batch per call, so the
 * idle kick is what flushes the rest.
 */
void
afxdp_complete_tx_idle(struct afxdp_socket_info *xsk) {
        if (!xsk->zero_copy_active) {
                afxdp_complete_tx(xsk);
                return;
        }
        afxdp_drain_cq(xsk);
}

/****************************************************************************
 *
 *                      PACKET PROCESSING
 *
 *   Two modes:
 *     - Legacy bounce (no chain): direct RX → TX bounce.
 *     - Chained mode: create a packet holder for each RX packet,
 *       enqueue it to NF1's RX ring, run the chain forward loop,
 *       and place egress packets onto the XSK TX ring.
 *
 ****************************************************************************/

/* Instrument only the reserved benchmark EtherType. Production traffic and
 * every other protocol remain byte-for-byte unchanged. Each native NF calls
 * this once, making the Stage 3 hop contract observable end to end. */
static int
afxdp_bench_increment_hop(struct afxdp_manager_ctx *ctx,
                          struct afxdp_pkt_holder *pkt) {
        uint8_t *data;
        uint16_t ether_type;
        uint32_t magic;
        struct bench_hdr *header;

        if (!ctx || !ctx->xsk_socket || !pkt ||
            pkt->desc.len < 14u + BENCH_HDR_SIZE)
                return 0;
        data = xsk_umem__get_data(ctx->xsk_socket->umem->buffer,
                                  pkt->desc.umem_addr);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        if (ntohs(ether_type) != BENCH_ETHERTYPE)
                return 0;
        header = (struct bench_hdr *)(void *)(data + 14);
        memcpy(&magic, &header->magic, sizeof(magic));
        if (ntohl(magic) != BENCH_MAGIC)
                return 0;
        if (bench_hdr_increment_hop(header) != 0) {
                pkt->meta.action = AFXDP_NF_ACTION_DROP;
                return -ERANGE;
        }
        return 1;
}

/*
 * Submit egress holders to the XSK TX ring.
 * Uses a retry loop: if the TX ring is full, kick the kernel (sendto)
 * and drain the Completion Queue to reclaim ring slots, then retry.
 * Only drops packets after all retries are exhausted.
 * Returns the number of packets actually submitted to the TX ring.
 */
static uint32_t
afxdp_submit_egress(struct afxdp_manager_ctx *ctx,
                    struct afxdp_pkt_holder **holders,
                    uint32_t count) {
        struct afxdp_socket_info *xsk = ctx->xsk_socket;
        uint32_t total_sent = 0;
        uint32_t remaining = count;
        int retries = 0;
        const int MAX_RETRIES = 8;


        if (!ctx->chain || count == 0)
                return 0;

        while (remaining > 0 && retries < MAX_RETRIES) {
                uint32_t tx_idx = 0;
                uint32_t to_submit;
                int ret;

                /* Check how many TX ring slots are free */
                to_submit = xsk_prod_nb_free(&xsk->tx, remaining);
                if (to_submit > remaining)
                        to_submit = remaining;

                if (to_submit > 0) {
                        ret = xsk_ring_prod__reserve(&xsk->tx, to_submit, &tx_idx);
                        uint64_t submitted_bytes = 0;

                        AFXDP_INGRESS_TX_BATCH(xsk, (uint32_t)ret, remaining);

                        for (uint32_t i = 0; i < (uint32_t)ret; i++) {
                                struct afxdp_pkt_holder *h = holders[total_sent + i];
                                (void)afxdp_reflect_eth_frame(
                                        xsk_umem__get_data(xsk->umem->buffer,
                                                           h->desc.umem_addr),
                                        h->desc.len);
                                xsk_ring_prod__tx_desc(&xsk->tx, tx_idx)->addr =
                                        h->desc.umem_addr;
                                xsk_ring_prod__tx_desc(&xsk->tx, tx_idx)->len =
                                        h->desc.len;
                                (void)afxdp_frame_transition(
                                        xsk, h->desc.umem_addr,
                                        AFXDP_FRAME_NATIVE_NF,
                                        AFXDP_FRAME_TX);
                                tx_idx++;
                                submitted_bytes += h->desc.len;
                        }

                        xsk_ring_prod__submit(&xsk->tx, (uint32_t)ret);
                        __atomic_fetch_add(&xsk->outstanding_tx,
                                           (uint32_t)ret,
                                           __ATOMIC_RELAXED);
                        /* Publish every new TX burst to mlx5.  Waiting for the
                         * outstanding count to reach zero can strand later
                         * descriptors behind an incomplete earlier burst.
                         * With need_wakeup the kernel says when a kick is
                         * needed, so no descriptor is stranded either way. */
                        if (!afxdp_need_wakeup ||
                            xsk_ring_prod__needs_wakeup(&xsk->tx))
                                (void)sendto(xsk_socket__fd(xsk->xsk), NULL, 0,
                                             MSG_DONTWAIT, NULL, 0);
                        AFXDP_COUNTER_ADD(&xsk->stats, tx_bytes,
                                          submitted_bytes);
                        AFXDP_COUNTER_ADD(&xsk->stats, tx_packets,
                                          (uint32_t)ret);
                        /* The UMEM frames remain owned by TX until CQ
                         * completion; only their metadata holders are free. */
                        (void)afxdp_holder_free_burst(
                                ctx->chain, &holders[total_sent],
                                (uint32_t)ret);
                        total_sent += (uint32_t)ret;
                        remaining -= (uint32_t)ret;
                }

                if (remaining > 0) {
                        /*
                         * TX ring is full — kick the kernel to transmit
                         * outstanding descriptors, then drain CQ to free
                         * TX ring slots for the next attempt.
                         */
                        afxdp_complete_tx(xsk);
                        retries++;
                }
        }

        /* Final drop: free any holders/frames that still couldn't be sent */
        if (total_sent < count) {
                uint64_t frames[AFXDP_NF_RING_BURST];
                for (uint32_t i = total_sent; i < count; i++)
                        frames[i - total_sent] = holders[i]->desc.umem_addr;
                (void)afxdp_free_umem_frames(xsk, frames,
                                              count - total_sent);
                (void)afxdp_holder_free_burst(ctx->chain,
                                              &holders[total_sent],
                                              count - total_sent);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_dropped,
                                  count - total_sent);
        }

        return total_sent;
}

/* A one-NF native chain has no NF-to-NF boundary, so its endpoint path is
 * deliberately direct: AF_XDP RX descriptor -> afxdp_pkt_holder -> handler ->
 * AF_XDP TX descriptor.  Only the small holder metadata is passed to the NF;
 * packet bytes stay in the original UMEM frame for the entire traversal. */
static void
afxdp_process_endpoint_nf(struct afxdp_manager_ctx *ctx,
                          struct afxdp_pkt_holder **holders,
                          uint32_t count,
                          uint64_t *drop_frames,
                          uint32_t *drop_count) {
        struct afxdp_chain_ctx *chain = ctx->chain;
        struct afxdp_nf *nf = &chain->nfs[chain->chain_order[0]];
        struct afxdp_pkt_holder *egress[AFXDP_RX_BATCH_SIZE];
        struct afxdp_pkt_holder *recycle[AFXDP_RX_BATCH_SIZE];
        struct afxdp_pkt_holder *a2o[AFXDP_RX_BATCH_SIZE];
        uint32_t egress_lens[AFXDP_RX_BATCH_SIZE];
        uint32_t egress_count = 0;
        uint32_t recycle_count = 0;
        uint32_t a2o_count = 0;
        uint64_t rx_bytes = 0;

        for (uint32_t i = 0; i < count; i++) {
                struct afxdp_pkt_holder *pkt = holders[i];

                rx_bytes += pkt->desc.len;
                pkt->meta.chain_index = 0;
                {
                        int benchmark = afxdp_bench_increment_hop(ctx, pkt);
                        if (benchmark > 0)
                                AFXDP_COUNTER_INC(&nf->stats,
                                                  benchmark_packets);
                        else if (benchmark < 0) {
                                AFXDP_COUNTER_INC(&nf->stats,
                                                  benchmark_hop_failures);
                                pkt->meta.action = AFXDP_NF_ACTION_DROP;
                        }
                }
                if (pkt->meta.action != AFXDP_NF_ACTION_DROP) {
                        if (nf->function_table &&
                            nf->function_table->pkt_handler)
                                (void)nf->function_table->pkt_handler(pkt, nf);
                        else
                                pkt->meta.action = AFXDP_NF_ACTION_NEXT;
                }

                if (crosschain_should_a2o(ctx, 0, pkt)) {
                        a2o[a2o_count++] = pkt;
                } else if (pkt->meta.action == AFXDP_NF_ACTION_NEXT ||
                           pkt->meta.action == AFXDP_NF_ACTION_OUT) {
                        egress_lens[egress_count] = pkt->desc.len;
                        egress[egress_count++] = pkt;
                } else {
                        drop_frames[(*drop_count)++] = pkt->desc.umem_addr;
                        recycle[recycle_count++] = pkt;
                }
        }

        AFXDP_COUNTER_ADD(&nf->stats, rx_packets, count);
        AFXDP_COUNTER_ADD(&nf->stats, rx_bytes, rx_bytes);
        AFXDP_COUNTER_ADD(&nf->stats, dropped, recycle_count);

        if (recycle_count > 0)
                (void)afxdp_holder_free_burst(chain, recycle,
                                               recycle_count);

        if (a2o_count > 0) {
                uint64_t bytes_before = AFXDP_COUNTER_LOAD(
                        &ctx->crosschain->stats, a2o_bytes);
                unsigned sent = crosschain_export_a2o(ctx, 0, a2o,
                                                       a2o_count);
                uint64_t sent_bytes = AFXDP_COUNTER_LOAD(
                        &ctx->crosschain->stats, a2o_bytes) - bytes_before;
                AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes, sent_bytes);
                AFXDP_COUNTER_ADD(&nf->stats, dropped, a2o_count - sent);
        }

        if (egress_count > 0) {
                uint32_t sent = afxdp_submit_egress(ctx, egress,
                                                    egress_count);
                uint64_t sent_bytes = 0;
                for (uint32_t i = 0; i < sent; i++)
                        sent_bytes += egress_lens[i];
                AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes, sent_bytes);
        }
}

/* Replenish previously consumed AF_XDP Fill descriptors.
 *
 * A multi-stage native chain can temporarily retain most of its UMEM frames
 * in the NF rte_rings.  TX completion then returns those frames asynchronously.
 * If refill is attempted only after consuming RX descriptors, exhausting the
 * Fill ring can deadlock: there is no new RX burst to trigger a refill even
 * after the TX thread has returned frames to the allocator.  Calling this on
 * every RX-loop pass makes returned frames immediately available to the NIC.
 *
 * Refill is bounded by fill_refill_debt, not merely by producer-ring space.
 * Drivers can prefetch Fill descriptors before packets arrive; treating those
 * prefetched slots as refill demand would hand the same finite UMEM slice to
 * RX faster than descriptors have actually been consumed.
 *
 * The same bound keeps frames outstanding in the kernel at or below
 * AFXDP_FILL_RING_SIZE <= AFXDP_RX_RING_SIZE (see onvm_afxdp_config.h), so the
 * RX ring cannot overflow. Do not refill from free Fill-ring space alone.
 */
unsigned
afxdp_native_inject_holders(struct afxdp_manager_ctx *ctx,
                            struct afxdp_pkt_holder **holders,
                            unsigned count, uint16_t target_position) {
        struct afxdp_chain_ctx *chain;
        struct afxdp_nf *target;
        unsigned injected = 0;

        if (!ctx || !ctx->chain || !holders || count == 0)
                return 0;
        chain = ctx->chain;
        if (target_position >= chain->chain_length) {
                unsigned offset = 0;
                while (offset < count) {
                        uint64_t frames[AFXDP_IPC_BURST];
                        unsigned chunk = count - offset;
                        if (chunk > AFXDP_IPC_BURST)
                                chunk = AFXDP_IPC_BURST;
                        for (unsigned i = 0; i < chunk; i++)
                                frames[i] = holders[offset + i]->desc.umem_addr;
                        (void)afxdp_free_umem_frames(ctx->xsk_socket, frames,
                                                      chunk);
                        (void)afxdp_holder_free_burst(chain, &holders[offset],
                                                       chunk);
                        offset += chunk;
                }
                return 0;
        }

        for (unsigned i = 0; i < count; i++)
                holders[i]->meta.chain_index = (uint8_t)target_position;
        if (chain->chain_length == 1) {
                uint64_t drop_frames[AFXDP_IPC_BURST];
                uint32_t drop_count = 0;
                afxdp_process_endpoint_nf(ctx, holders, count, drop_frames,
                                          &drop_count);
                (void)afxdp_free_umem_frames(ctx->xsk_socket, drop_frames,
                                              drop_count);
                return count - drop_count;
        }

        target = &chain->nfs[chain->chain_order[target_position]];
        injected = rte_ring_enqueue_burst((struct rte_ring *)target->rx_ring,
                                           (void **)holders, count, NULL);
        afxdp_counter_update_max(&target->stats.rx_ring_high_water,
                rte_ring_count((struct rte_ring *)target->rx_ring));
        AFXDP_COUNTER_ADD(&target->stats, rx_ring_full, count - injected);
        if (injected < count) {
                uint64_t frames[AFXDP_IPC_BURST];
                for (unsigned i = injected; i < count; i++)
                        frames[i - injected] = holders[i]->desc.umem_addr;
                (void)afxdp_free_umem_frames(ctx->xsk_socket, frames,
                                              count - injected);
                (void)afxdp_holder_free_burst(chain, &holders[injected],
                                               count - injected);
        }
        return injected;
}

/* need_wakeup: the driver stopped refilling its RX queue (it could not get
 * fill entries) and waits for us; recvfrom() reschedules it.  Shared by the
 * native RX path and the combined-mode DPDK-side RX path (port 1). */
void
afxdp_fill_wakeup(struct afxdp_socket_info *xsk) {
        if (afxdp_need_wakeup &&
            xsk_ring_prod__needs_wakeup(AFXDP_XSK_FQ(xsk)))
                (void)recvfrom(xsk_socket__fd(xsk->xsk), NULL, 0,
                               MSG_DONTWAIT, NULL, NULL);
}

static void
afxdp_refill_fill_ring(struct afxdp_socket_info *xsk, uint32_t max_count) {
        struct xsk_ring_prod *fq = AFXDP_XSK_FQ(xsk);
        uint64_t frames[AFXDP_RX_BATCH_SIZE];
        uint32_t idx_fq = 0;
        uint32_t available;
        uint32_t free_frames;
        uint32_t allocated;
        int reserved;

        afxdp_fill_wakeup(xsk);
        if (max_count == 0 || xsk->fill_refill_debt == 0)
                return;
#if AFXDP_FILL_REFILL_MIN > 1
        if (xsk->fill_refill_debt < AFXDP_FILL_REFILL_MIN)
                return;
#endif
        if (max_count > AFXDP_FILL_REFILL_BATCH)
                max_count = AFXDP_FILL_REFILL_BATCH;
        if (max_count > xsk->fill_refill_debt)
                max_count = xsk->fill_refill_debt;

        available = xsk_prod_nb_free(fq, max_count);
        if (available > max_count)
                available = max_count;
        free_frames = afxdp_frames_available(xsk);
        if (available > free_frames)
                available = free_frames;
        if (available == 0) {
                AFXDP_INGRESS_REFILL(xsk, fq, max_count, 0, free_frames);
                return;
        }

        allocated = afxdp_alloc_umem_frames(xsk, frames, available);
        if (allocated == 0) {
                AFXDP_INGRESS_REFILL(xsk, fq, max_count, 0, free_frames);
                return;
        }

        reserved = xsk_ring_prod__reserve(fq, allocated, &idx_fq);
        if (reserved != (int)allocated) {
                (void)afxdp_free_umem_frames(xsk, frames, allocated);
                AFXDP_COUNTER_INC(&xsk->stats, fill_exhausted);
                AFXDP_INGRESS_REFILL(xsk, fq, max_count, 0, free_frames);
                return;
        }

        for (uint32_t i = 0; i < allocated; i++) {
                (void)afxdp_frame_transition(xsk, frames[i],
                                             AFXDP_FRAME_ALLOCATED,
                                             AFXDP_FRAME_FILL);
                *xsk_ring_prod__fill_addr(fq, idx_fq + i) = frames[i];
        }
        xsk_ring_prod__submit(fq, allocated);
        xsk->fill_refill_debt -= allocated;
        AFXDP_COUNTER_ADD(&xsk->stats, fill_submitted, allocated);
        AFXDP_DEMAND_AUX(allocated);
        AFXDP_INGRESS_REFILL(xsk, fq, max_count, allocated, free_frames);
}

/****************************************************************************
 *
 *                    RX RECEIVE AND PROCESS LOOP
 *
 *   Core packet reception logic. Called repeatedly from the main loop.
 *   Steps:
 *     1. Peek at the RX ring to see how many packets arrived
 *     2. Refill the Fill Ring so kernel has buffers for next batch
 *     3. Process each received packet
 *     4. Release the consumed RX ring entries
 *     5. Complete any outstanding TX operations
 *
 ****************************************************************************/

static void
afxdp_handle_receive(struct afxdp_manager_ctx *ctx) {
        struct afxdp_socket_info *xsk = ctx->xsk_socket;
        struct afxdp_chain_ctx *chain = ctx->chain;
        struct afxdp_pkt_holder *holder_batch[AFXDP_RX_BATCH_SIZE];
        uint64_t drop_frames[AFXDP_RX_BATCH_SIZE];
        unsigned int receive_budget = AFXDP_RX_BATCH_SIZE;
        unsigned int rcvd;
        uint32_t idx_rx = 0;
        uint32_t drop_count = 0;
        uint32_t valid_count = 0;
        uint32_t holder_count;
        uint64_t received_bytes = 0;

        if (unlikely(!chain)) {
                AFXDP_LOG_ERR("native chain is unavailable");
                ctx->global_exit = true;
                return;
        }

        /* A one-NF chain owns TX and CQ on this RX thread.  Reclaim completed
         * frames before checking RX so fill-ring starvation cannot prevent the
         * very completion work needed to recover RX buffers. */
        if (chain->chain_length == 1)
                afxdp_drain_cq(xsk);

        afxdp_refill_fill_ring(xsk, AFXDP_RX_BATCH_SIZE);
        if (chain->chain_length > 1) {
                struct afxdp_nf *first =
                        &chain->nfs[chain->chain_order[0]];
                unsigned free_slots = rte_ring_free_count(
                        (struct rte_ring *)first->rx_ring);
                if (free_slots < receive_budget)
                        receive_budget = free_slots;
        }
        if (receive_budget == 0)
                return;

        rcvd = xsk_ring_cons__peek(&xsk->rx, receive_budget, &idx_rx);
        AFXDP_INGRESS_RX_BURST(xsk, idx_rx, rcvd, receive_budget);
        if (rcvd == 0)
                return;
        AFXDP_DEMAND_MOVED(rcvd);

        holder_count = afxdp_holder_alloc_burst(
                chain, holder_batch, rcvd);
        for (unsigned int i = 0; i < rcvd; i++) {
                uint64_t addr =
                        xsk_ring_cons__rx_desc(&xsk->rx, idx_rx + i)->addr;
                uint32_t len =
                        xsk_ring_cons__rx_desc(&xsk->rx, idx_rx + i)->len;

                (void)afxdp_frame_transition(
                        xsk, addr, AFXDP_FRAME_FILL, AFXDP_FRAME_RX);
                received_bytes += len;
                if (i >= holder_count) {
                        drop_frames[drop_count++] = addr;
                        continue;
                }

                struct afxdp_pkt_holder *holder = holder_batch[i];
                holder->desc.umem_addr = addr;
                holder->desc.len = len;
                holder->meta.action = AFXDP_NF_ACTION_NEXT;
                holder->meta.chain_index = 0;
                holder->meta.destination = 0;
                holder->meta.flags = 0;
                (void)afxdp_frame_transition(
                        xsk, addr, AFXDP_FRAME_RX,
                        AFXDP_FRAME_NATIVE_NF);
                holder_batch[valid_count++] = holder;
        }

        AFXDP_COUNTER_ADD(&xsk->stats, rx_bytes, received_bytes);
        AFXDP_COUNTER_ADD(&xsk->stats, rx_dropped,
                          rcvd - holder_count);
        AFXDP_COUNTER_ADD(&xsk->stats, holder_exhausted,
                          rcvd - holder_count);

        if (chain->chain_length == 1) {
                afxdp_process_endpoint_nf(
                        ctx, holder_batch, valid_count,
                        drop_frames, &drop_count);
        } else if (valid_count > 0) {
                struct afxdp_nf *first =
                        &chain->nfs[chain->chain_order[0]];
                unsigned enqueued = rte_ring_enqueue_burst(
                        (struct rte_ring *)first->rx_ring,
                        (void **)holder_batch, valid_count, NULL);

                afxdp_counter_update_max(
                        &first->stats.rx_ring_high_water,
                        rte_ring_count((struct rte_ring *)first->rx_ring));
                AFXDP_COUNTER_ADD(&first->stats, rx_ring_full,
                                  valid_count - enqueued);
                for (unsigned int i = enqueued; i < valid_count; i++)
                        drop_frames[drop_count++] =
                                holder_batch[i]->desc.umem_addr;
                (void)afxdp_holder_free_burst(
                        chain, &holder_batch[enqueued],
                        valid_count - enqueued);
                AFXDP_COUNTER_ADD(&xsk->stats, rx_dropped,
                                  valid_count - enqueued);
        }

        (void)afxdp_free_umem_frames(xsk, drop_frames, drop_count);
        xsk_ring_cons__release(&xsk->rx, rcvd);
        AFXDP_COUNTER_ADD(&xsk->stats, rx_packets, rcvd);
        AFXDP_INGRESS_DEBT_ADD(xsk, rcvd);
        xsk->fill_refill_debt += rcvd;
        afxdp_refill_fill_ring(xsk, AFXDP_RX_BATCH_SIZE);

        if (chain->chain_length == 1)
                afxdp_drain_cq(xsk);
}

/****************************************************************************
 *
 *            BOTTLENECK-MODEL INSTRUMENTATION (opt-in, paper Sec. 4)
 *
 *   - T1 spin knob (runtime): AFXDP_NF_SPIN_NS=W and AFXDP_NF_SPIN_INDEX=i
 *     make the native NF at 0-based chain position i busy-wait W ns per
 *     packet. Unset (or W=0) keeps the default NF thread entry, so the
 *     packet path is the release one.
 *   - Demand counters (compile time, -DAFXDP_PROFILE_DEMAND): the slot
 *     registry behind onvm_afxdp_demand.h, printed as JSON at exit.
 *
 ****************************************************************************/

/* TSC frequency measured against CLOCK_MONOTONIC_RAW over 50 ms. */
static uint64_t
afxdp_tsc_hz_measure(void) {
        struct timespec start, end, pause = { 0, 50 * 1000 * 1000 };
        uint64_t tsc_start, tsc_end, ns;

        clock_gettime(CLOCK_MONOTONIC_RAW, &start);
        tsc_start = rte_rdtsc();
        while (nanosleep(&pause, &pause) != 0 && errno == EINTR)
                ;
        tsc_end = rte_rdtsc();
        clock_gettime(CLOCK_MONOTONIC_RAW, &end);
        ns = (uint64_t)(end.tv_sec - start.tv_sec) * 1000000000ULL +
             (uint64_t)end.tv_nsec - (uint64_t)start.tv_nsec;
        if (ns == 0 || tsc_end <= tsc_start)
                return rte_get_tsc_hz();
        return (uint64_t)((double)(tsc_end - tsc_start) * 1e9 / (double)ns);
}

static uint64_t afxdp_nf_spin_cycles;    /* 0: no NF spins (default) */
static int afxdp_nf_spin_index = -1;

/* Busy-wait on the TSC: no pause, no syscall, so the NF core does exactly
 * the requested extra work. */
static inline void
afxdp_nf_spin(uint64_t cycles) {
        uint64_t start = rte_rdtsc();

        while (rte_rdtsc() - start < cycles)
                ;
}

/* 1: parsed, 0: unset/empty, -1: malformed or above max. */
static int
afxdp_parse_env_u64(const char *name, uint64_t max, uint64_t *value) {
        const char *text = getenv(name);
        char *end = NULL;
        unsigned long long parsed;

        if (!text || !*text)
                return 0;
        if (*text < '0' || *text > '9')
                return -1;
        errno = 0;
        parsed = strtoull(text, &end, 10);
        if (errno || !end || *end || parsed > max)
                return -1;
        *value = (uint64_t)parsed;
        return 1;
}

static int
afxdp_configure_nf_spin(struct afxdp_manager_ctx *ctx) {
        uint64_t spin_ns = 0;
        uint64_t index = 0;
        uint64_t hz = 0;
        unsigned length = ctx->chain ? ctx->chain->chain_length : 0;
        int ret = afxdp_parse_env_u64("AFXDP_NF_SPIN_NS", 1000000, &spin_ns);

        if (ret == 0)
                return 0;
        if (ret < 0) {
                AFXDP_LOG_ERR("AFXDP_NF_SPIN_NS must be an integer 0..1000000");
                return -EINVAL;
        }
        if (afxdp_parse_env_u64("AFXDP_NF_SPIN_INDEX",
                                AFXDP_MAX_CHAIN_LENGTH - 1, &index) != 1) {
                AFXDP_LOG_ERR("AFXDP_NF_SPIN_NS needs AFXDP_NF_SPIN_INDEX, "
                              "the 0-based native chain position");
                return -EINVAL;
        }
        if (ctx->cfg.bench_onvm_only || length < 2 || index >= length) {
                AFXDP_LOG_ERR("AFXDP_NF_SPIN_INDEX=%lu is not a threaded "
                              "native NF (native chain length %u; the spin "
                              "needs a chain of at least two native NFs)",
                              (unsigned long)index, length);
                return -EINVAL;
        }
        if (spin_ns > 0) {
                hz = afxdp_tsc_hz_measure();
                afxdp_nf_spin_cycles =
                        (spin_ns * hz + 500000000ULL) / 1000000000ULL;
                if (afxdp_nf_spin_cycles == 0)
                        afxdp_nf_spin_cycles = 1;
                afxdp_nf_spin_index = (int)index;
        }
        printf("{\"nf_spin\":true,\"active\":%s,\"spin_ns\":%lu,"
               "\"spin_index\":%lu,\"spin_cycles\":%lu,\"tsc_hz\":%lu,"
               "\"tsc_hz_measured\":%lu,\"nf_cpu\":%d}\n",
               afxdp_nf_spin_cycles ? "true" : "false",
               (unsigned long)spin_ns, (unsigned long)index,
               (unsigned long)afxdp_nf_spin_cycles,
               (unsigned long)rte_get_tsc_hz(), (unsigned long)hz,
               ctx->native_nf_cores[index]);
        fflush(stdout);
        return 0;
}

#ifdef AFXDP_PROFILE_DEMAND
__thread struct afxdp_demand_tls_counters afxdp_demand_tls;
static struct afxdp_demand_slot afxdp_demand_slots[AFXDP_DEMAND_MAX_SLOTS];
/* Used only if the registry is full; per thread, so it is never shared. */
static __thread struct afxdp_demand_slot afxdp_demand_overflow;
static unsigned afxdp_demand_slot_count;
static bool afxdp_demand_emitted;

static uint64_t
afxdp_demand_clock_ns(clockid_t clock) {
        struct timespec t;

        clock_gettime(clock, &t);
        return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}

struct afxdp_demand_slot *
afxdp_demand_register(const char *name, const char *role, int index,
                      int cpu_planned, int kind) {
        unsigned id = __atomic_fetch_add(&afxdp_demand_slot_count, 1,
                                         __ATOMIC_ACQ_REL);
        struct afxdp_demand_slot *slot;

        if (id >= AFXDP_DEMAND_MAX_SLOTS) {
                AFXDP_LOG_WARN("demand profile: registry full, %s not counted",
                               name);
                return &afxdp_demand_overflow;
        }
        slot = &afxdp_demand_slots[id];
        memset(slot, 0, sizeof(*slot));
        if (index >= 0)
                snprintf(slot->name, sizeof(slot->name), "%s-%d", name, index);
        else
                snprintf(slot->name, sizeof(slot->name), "%s", name);
        slot->role = role;
        slot->index = index;
        slot->cpu_planned = cpu_planned;
        slot->cpu_observed = -1;
        slot->kind = kind;
        slot->tid = (int)syscall(SYS_gettid);
        if (kind == AFXDP_DEMAND_POLLING) {
                /* Cost of one instrumentation step on this core, so the
                 * analysis can take it out of every counted iteration. */
                struct afxdp_demand_slot probe;
                uint64_t first;

                memset(&probe, 0, sizeof(probe));
                probe.last_moves = afxdp_demand_tls.moves;
                probe.last_aux = afxdp_demand_tls.aux;
                first = probe.last_tsc = afxdp_demand_rdtsc();
                for (unsigned i = 0; i < 4096; i++)
                        afxdp_demand_tick(&probe);
                slot->probe_cycles = (probe.last_tsc - first) / 4096;
        }
        slot->base_moves = slot->last_moves = afxdp_demand_tls.moves;
        slot->base_aux = slot->last_aux = afxdp_demand_tls.aux;
        slot->thread_cpu_ns = afxdp_demand_clock_ns(CLOCK_THREAD_CPUTIME_ID);
        slot->start_ns = afxdp_demand_clock_ns(CLOCK_MONOTONIC);
        slot->start_tsc = slot->last_tsc = afxdp_demand_rdtsc();
        return slot;
}

void
afxdp_demand_finish(struct afxdp_demand_slot *slot) {
        if (slot == &afxdp_demand_overflow)
                return;
        if (slot->kind == AFXDP_DEMAND_POLLING)
                afxdp_demand_tick(slot);  /* close the last iteration */
        else
                slot->last_tsc = afxdp_demand_rdtsc();
        slot->end_tsc = slot->last_tsc;
        slot->packets = afxdp_demand_tls.moves - slot->base_moves;
        slot->aux_items = afxdp_demand_tls.aux - slot->base_aux;
        slot->thread_cpu_ns = afxdp_demand_clock_ns(CLOCK_THREAD_CPUTIME_ID) -
                              slot->thread_cpu_ns;
        slot->wall_ns = afxdp_demand_clock_ns(CLOCK_MONOTONIC) - slot->start_ns;
        slot->cpu_observed = sched_getcpu();
        __atomic_store_n(&slot->finished, 1, __ATOMIC_RELEASE);
}

unsigned
afxdp_demand_slots_view(const struct afxdp_demand_slot **slots) {
        unsigned count = __atomic_load_n(&afxdp_demand_slot_count,
                                         __ATOMIC_ACQUIRE);

        *slots = afxdp_demand_slots;
        return count < AFXDP_DEMAND_MAX_SLOTS ? count : AFXDP_DEMAND_MAX_SLOTS;
}

/* Called from afxdp_cleanup after every worker has been joined. */
void
afxdp_demand_emit(bool busy_poll) {
        unsigned count = __atomic_load_n(&afxdp_demand_slot_count,
                                         __ATOMIC_ACQUIRE);
        unsigned long rte_hz;
        unsigned long measured_hz;

        if (afxdp_demand_emitted || count == 0)
                return;
        afxdp_demand_emitted = true;
        if (count > AFXDP_DEMAND_MAX_SLOTS)
                count = AFXDP_DEMAND_MAX_SLOTS;
        rte_hz = (unsigned long)rte_get_tsc_hz();
        measured_hz = (unsigned long)afxdp_tsc_hz_measure();
        printf("{\"demand_profile_summary\":true,\"threads\":%u,"
               "\"busy_poll\":%s,\"tsc_hz\":%lu,\"tsc_hz_measured\":%lu}\n",
               count, busy_poll ? "true" : "false", rte_hz, measured_hz);
        for (unsigned i = 0; i < count; i++) {
                const struct afxdp_demand_slot *s = &afxdp_demand_slots[i];
                bool finished = __atomic_load_n(&s->finished,
                                                __ATOMIC_ACQUIRE) != 0;

                printf("{\"demand_profile\":true,\"thread\":\"%s\","
                       "\"role\":\"%s\",\"index\":%d,\"kind\":\"%s\","
                       "\"finished\":%s,\"tid\":%d,\"cpu_planned\":%d,"
                       "\"cpu_observed\":%d,\"busy_poll\":%s,"
                       "\"tsc_hz\":%lu,\"tsc_hz_measured\":%lu,"
                       "\"probe_cycles\":%lu,\"iterations\":%lu,"
                       "\"busy_iterations\":%lu,\"busy_cycles\":%lu,"
                       "\"aux_iterations\":%lu,\"aux_cycles\":%lu,"
                       "\"total_cycles\":%lu,\"packets\":%lu,"
                       "\"aux_items\":%lu,\"thread_cpu_ns\":%lu,"
                       "\"wall_ns\":%lu}\n",
                       s->name, s->role ? s->role : "unknown", s->index,
                       s->kind == AFXDP_DEMAND_POLLING ? "polling"
                                                       : "background",
                       finished ? "true" : "false", s->tid, s->cpu_planned,
                       s->cpu_observed, busy_poll ? "true" : "false",
                       rte_hz, measured_hz,
                       (unsigned long)s->probe_cycles,
                       (unsigned long)s->iterations,
                       (unsigned long)s->busy_iterations,
                       (unsigned long)s->busy_cycles,
                       (unsigned long)s->aux_iterations,
                       (unsigned long)s->aux_cycles,
                       (unsigned long)(finished ? s->end_tsc - s->start_tsc
                                                : 0),
                       (unsigned long)s->packets,
                       (unsigned long)s->aux_items,
                       (unsigned long)(finished ? s->thread_cpu_ns : 0),
                       (unsigned long)s->wall_ns);
        }
        fflush(stdout);
}
#endif /* AFXDP_PROFILE_DEMAND */

/****************************************************************************
 *
 *                       MAIN POLLING LOOP
 *
 *   Two modes are supported:
 *     - Busy-wait (default): tight loop calling handle_receive()
 *     - Poll mode (-p flag): uses poll() to sleep until packets arrive,
 *       saving CPU at the cost of some latency
 *
 ****************************************************************************/

static void
afxdp_rx_and_process(struct afxdp_manager_ctx *ctx) {
        struct pollfd fds[2];
        struct afxdp_nf *endpoint_nf = NULL;
        nfds_t fd_count = 1;
        bool ipc_first = true;

        memset(fds, 0, sizeof(fds));
        fds[0].fd = xsk_socket__fd(ctx->xsk_socket->xsk);
        fds[0].events = POLLIN;
        if (ctx->crosschain && ctx->crosschain->o2a_rule.enabled) {
                fds[1].fd = ctx->crosschain->o2a_eventfd;
                fds[1].events = POLLIN;
                fd_count = 2;
        }

        AFXDP_LOG_INFO("Entering main polling loop (mode: %s)",
                       ctx->cfg.xsk_poll_mode ? "poll()" : "busy-wait");

        if (ctx->chain && ctx->chain->chain_length == 1) {
                endpoint_nf = &ctx->chain->nfs[ctx->chain->chain_order[0]];
                if (endpoint_nf->function_table &&
                    endpoint_nf->function_table->setup)
                        (void)endpoint_nf->function_table->setup(endpoint_nf);
        }

        AFXDP_DEMAND_BEGIN(demand, "port0-rx", "rx", -1, ctx->port0_rx_core);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                bool ipc_pending = ctx->crosschain &&
                        ctx->crosschain->o2a_rule.enabled &&
                        rte_ring_count(ctx->crosschain->onvm_to_afxdp) > 0;

                if (ctx->cfg.xsk_poll_mode && !ipc_pending) {
                        int ret = poll(fds, fd_count, 1000);
                        if (ret < 0 && errno != EINTR) {
                                AFXDP_LOG_ERR("Port 0 poll failed: %s",
                                              strerror(errno));
                                ctx->global_exit = true;
                                break;
                        }
                        if (ret <= 0)
                                continue;
                        if (fd_count == 2 && (fds[1].revents & POLLIN))
                                crosschain_drain_eventfd(fds[1].fd);
                }

                /* Each loop performs at most one bounded burst per source and
                 * alternates priority, preventing either sustained source from
                 * starving the other. The ring, not eventfd, is authoritative. */
                if (ipc_first) {
                        AFXDP_DEMAND_COUNT(crosschain_import_o2a(
                                ctx, AFXDP_IPC_BURST));
                        afxdp_handle_receive(ctx);
                } else {
                        afxdp_handle_receive(ctx);
                        AFXDP_DEMAND_COUNT(crosschain_import_o2a(
                                ctx, AFXDP_IPC_BURST));
                }
                ipc_first = !ipc_first;
        }
        AFXDP_DEMAND_END(demand);

        if (endpoint_nf && endpoint_nf->function_table &&
            endpoint_nf->function_table->teardown)
                endpoint_nf->function_table->teardown(endpoint_nf);
}

/****************************************************************************
 *
 *                        WORKER THREADS
 *
 *   Three worker threads replicate the DPDK manager threading model:
 *
 *   1. RX thread  — polls the AF_XDP RX ring and bounces packets
 *                   back to the NIC via the TX ring (datapath hot path).
 *   2. Mgr thread — periodic stats display, TTL / packet-limit
 *                   checking, and graceful shutdown coordination.
 *   3. Wakeup thread — monitors global_exit and guarantees the
 *                   process can respond to SIGINT/SIGTERM even
 *                   when the RX thread is in a busy-wait loop.
 *
 ****************************************************************************/

static uint64_t
afxdp_gettime(void) {
        struct timespec t;
        clock_gettime(CLOCK_MONOTONIC, &t);
        return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}

static void
afxdp_stats_print(struct afxdp_stats_record *stats,
                  struct afxdp_stats_record *prev) {
        double period, pps, bps;
        uint64_t packets, bytes;
        const char *fmt = "%-12s %'11lu pkts (%'10.0f pps)"
                          " %'11lu Kbytes (%'6.0f Mbits/s) period:%f\n";

        period = (stats->timestamp - prev->timestamp) / 1000000000.0;
        if (period <= 0)
                period = 1.0;

        packets = stats->rx_packets - prev->rx_packets;
        pps = packets / period;
        bytes = stats->rx_bytes - prev->rx_bytes;
        bps = (bytes * 8) / period / 1000000;
        printf(fmt, "AF_XDP RX:", stats->rx_packets, pps,
               stats->rx_bytes / 1000, bps, period);

        packets = stats->tx_packets - prev->tx_packets;
        pps = packets / period;
        bytes = stats->tx_bytes - prev->tx_bytes;
        bps = (bytes * 8) / period / 1000000;
        printf(fmt, "       TX:", stats->tx_packets, pps,
               stats->tx_bytes / 1000, bps, period);

        printf("\n");
}

static void
afxdp_socket_health_print(const struct afxdp_socket_info *xsk,
                          const char *port, bool poll_mode) {
        struct afxdp_stats_record stats;
        struct xdp_statistics kernel = { 0 };
        socklen_t len = sizeof(kernel);
        int stats_ok = getsockopt(xsk_socket__fd(xsk->xsk), SOL_XDP,
                                  XDP_STATISTICS, &kernel, &len) == 0;
        unsigned free_frames = afxdp_frames_available(xsk);
        uint32_t outstanding = __atomic_load_n(&xsk->outstanding_tx,
                                                __ATOMIC_RELAXED);
        afxdp_stats_snapshot(&xsk->stats, &stats);

        printf("%s health: rx=%lu/%luB tx=%lu/%luB drops=%lu/%lu "
               "fill_submitted=%lu tx_completions=%lu free=%u "
               "outstanding_tx=%u wait_mode=%s zero_copy=%s "
               "fill_exhausted=%lu allocator_exhausted=%lu "
               "holder_exhausted=%lu mbuf_exhausted=%lu "
               "invalid=%lu duplicate=%lu wrong_slice=%lu illegal_state=%lu "
               "copy_rx=%lu/%luB/%lu_fail copy_tx=%lu/%luB/%lu_fail",
               port, stats.rx_packets, stats.rx_bytes,
               stats.tx_packets, stats.tx_bytes,
               stats.rx_dropped, stats.tx_dropped,
               stats.fill_submitted, stats.tx_completions,
               free_frames, outstanding,
               poll_mode ? "poll" : "busy",
               xsk->zero_copy_active ? "yes" : "no",
               stats.fill_exhausted, stats.allocator_exhausted,
               stats.holder_exhausted, stats.mbuf_exhausted,
               stats.invalid_frame_returns,
               stats.duplicate_frame_returns,
               stats.wrong_slice_returns,
               stats.illegal_frame_transitions,
               stats.copy_rx_packets, stats.copy_rx_bytes,
               stats.copy_rx_failures,
               stats.copy_tx_packets, stats.copy_tx_bytes,
               stats.copy_tx_failures);
        if (stats_ok)
                printf(" kernel_drop=%llu invalid_rx=%llu invalid_tx=%llu "
                       "rx_full=%llu fill_empty=%llu tx_empty=%llu",
                       (unsigned long long)kernel.rx_dropped,
                       (unsigned long long)kernel.rx_invalid_descs,
                       (unsigned long long)kernel.tx_invalid_descs,
                       (unsigned long long)kernel.rx_ring_full,
                       (unsigned long long)kernel.rx_fill_ring_empty_descs,
                       (unsigned long long)kernel.tx_ring_empty_descs);
        printf("\n");
        printf("{\"port\":\"%s\",\"rx_packets\":%lu,\"rx_bytes\":%lu,"
               "\"tx_packets\":%lu,\"tx_bytes\":%lu,"
               "\"rx_dropped\":%lu,\"tx_dropped\":%lu,"
               "\"fill_submitted\":%lu,\"tx_completions\":%lu,"
               "\"free_frames\":%u,\"outstanding_tx\":%u,"
               "\"wait_mode\":\"%s\",\"zero_copy\":%s,"
               "\"fill_exhausted\":%lu,\"allocator_exhausted\":%lu,"
               "\"holder_exhausted\":%lu,\"mbuf_exhausted\":%lu,"
               "\"invalid_frame_returns\":%lu,"
               "\"duplicate_frame_returns\":%lu,"
               "\"wrong_slice_returns\":%lu,"
               "\"illegal_frame_transitions\":%lu,"
               "\"copy_rx_packets\":%lu,\"copy_rx_bytes\":%lu,"
               "\"copy_rx_failures\":%lu,\"copy_tx_packets\":%lu,"
               "\"copy_tx_bytes\":%lu,\"copy_tx_failures\":%lu,"
               "\"zc_rx_packets\":%lu,\"zc_tx_packets\":%lu,"
               "\"unsupported_mbuf\":%lu,"
               "\"kernel_stats_supported\":%s,\"kernel_rx_dropped\":%llu,"
               "\"kernel_rx_invalid_descs\":%llu,"
               "\"kernel_tx_invalid_descs\":%llu,"
               "\"kernel_rx_ring_full\":%llu,"
               "\"kernel_fill_ring_empty_descs\":%llu,"
               "\"kernel_tx_ring_empty_descs\":%llu}\n",
               port, stats.rx_packets, stats.rx_bytes,
               stats.tx_packets, stats.tx_bytes,
               stats.rx_dropped, stats.tx_dropped,
               stats.fill_submitted, stats.tx_completions,
               free_frames, outstanding,
               poll_mode ? "poll" : "busy",
               xsk->zero_copy_active ? "true" : "false",
               stats.fill_exhausted, stats.allocator_exhausted,
               stats.holder_exhausted, stats.mbuf_exhausted,
               stats.invalid_frame_returns, stats.duplicate_frame_returns,
               stats.wrong_slice_returns, stats.illegal_frame_transitions,
               stats.copy_rx_packets, stats.copy_rx_bytes,
               stats.copy_rx_failures, stats.copy_tx_packets,
               stats.copy_tx_bytes, stats.copy_tx_failures,
               stats.zc_rx_packets, stats.zc_tx_packets,
               stats.unsupported_mbuf,
               stats_ok ? "true" : "false",
               (unsigned long long)kernel.rx_dropped,
               (unsigned long long)kernel.rx_invalid_descs,
               (unsigned long long)kernel.tx_invalid_descs,
               (unsigned long long)kernel.rx_ring_full,
               (unsigned long long)kernel.rx_fill_ring_empty_descs,
               (unsigned long long)kernel.tx_ring_empty_descs);
}

void
afxdp_set_thread_affinity(int core_id) {
        cpu_set_t cpuset;
        CPU_ZERO(&cpuset);
        CPU_SET(core_id, &cpuset);
        int rc = pthread_setaffinity_np(pthread_self(), sizeof(cpu_set_t), &cpuset);
        if (rc != 0) {
                AFXDP_LOG_WARN("Failed to set thread affinity to core %d (err: %s)",
                               core_id, strerror(rc));
        } else {
                AFXDP_LOG_INFO("Thread pinned to core %d", core_id);
        }
}

static void *
afxdp_rx_thread_main(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;

        afxdp_set_thread_affinity(ctx->port0_rx_core);
        afxdp_rx_and_process(ctx);
        return NULL;
}

/****************************************************************************
 *
 *                        TX THREAD
 *
 *   Drains each NF's tx_ring (rte_ring), routes packets by action,
 *   and submits egress packets to the AF_XDP socket.
 *
 ****************************************************************************/

// static void *
// afxdp_tx_thread_main(void *arg) {
//         struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;
//         struct afxdp_chain_ctx *chain = ctx->chain;

//         if (!chain) {
//                 AFXDP_LOG_WARN("TX thread: no chain context, exiting");
//                 return NULL;
//         }

//         afxdp_set_thread_affinity(ctx->port0_tx_core);

//         AFXDP_LOG_INFO("TX thread started (NFs=%u)", chain->chain_length);

//         while (!ctx->global_exit) {
//                 int n;

//                 /*
//                  * Drain completions FIRST before processing NFs.
//                  * Use drain-only (no sendto syscall) to quickly reclaim
//                  * UMEM frames from the CQ. The kernel kick is deferred
//                  * to after egress submission to avoid double-syscall.
//                  */
//                 afxdp_drain_cq(ctx->xsk_socket);

//                 /* Drain downstream before upstream.  This creates space in
//                  * each NF's TX/RX pair before attempting to advance the
//                  * preceding stage and avoids stop/go behavior when every
//                  * ring is near its high-water mark. */
//                 for (n = (int)chain->chain_length - 1; n >= 0; n--) {
//                         struct afxdp_nf *nf = &chain->nfs[chain->chain_order[n]];
//                         struct afxdp_pkt_holder *batch[AFXDP_NF_RING_BURST];
//                         unsigned dequeued, j;

//                         struct afxdp_pkt_holder *routes[AFXDP_MAX_CHAIN_LENGTH]
//                                                               [AFXDP_NF_RING_BURST];
//                         uint32_t route_lens[AFXDP_MAX_CHAIN_LENGTH]
//                                                    [AFXDP_NF_RING_BURST];
//                         unsigned route_count[AFXDP_MAX_CHAIN_LENGTH] = { 0 };
//                         struct afxdp_pkt_holder *egress[AFXDP_NF_RING_BURST];
//                         uint32_t egress_lens[AFXDP_NF_RING_BURST];
//                         struct afxdp_pkt_holder *drops[AFXDP_NF_RING_BURST];
//                         uint32_t egress_count = 0;
//                         uint32_t drop_count = 0;
//                         unsigned dequeue_budget = AFXDP_NF_RING_BURST;

//                         if (!nf->active || !nf->tx_ring)
//                                 continue;

//                         /* The configured native simple-forward chain routes
//                          * NEXT sequentially. Bound dequeue by the next
//                          * endpoint's capacity so backpressure propagates
//                          * rather than becoming an internal ring-full drop. */
//                         if (nf->chain_position + 1 < chain->chain_length) {
//                                 uint16_t next_id = chain->chain_order[
//                                         nf->chain_position + 1];
//                                 unsigned free_slots = rte_ring_free_count(
//                                         (struct rte_ring *)chain->nfs[next_id].rx_ring);
//                                 if (free_slots < dequeue_budget)
//                                         dequeue_budget = free_slots;
//                         } else {
//                                 unsigned free_slots = xsk_prod_nb_free(
//                                         &ctx->xsk_socket->tx,
//                                         dequeue_budget);
//                                 if (free_slots < dequeue_budget)
//                                         dequeue_budget = free_slots;
//                         }
//                         if (dequeue_budget == 0)
//                                 continue;

//                         dequeued = rte_ring_dequeue_burst(
//                                 (struct rte_ring *)nf->tx_ring,
//                                 (void **)batch, dequeue_budget, NULL);
//                         if (dequeued > 0)
//                                 AFXDP_COUNTER_INC(&nf->stats, tx_bursts);

//                         /* The registered simple_forward handler can only
//                          * produce ACTION_NEXT. Preserve the manager-owned
//                          * NF-TX -> next-NF-RX hop, but perform that hop as one
//                          * rte_ring burst instead of classifying every holder
//                          * through the generic action router. */
//                         if (dequeued > 0 && nf->function_table &&
//                             nf->function_table->pkt_handler ==
//                                     afxdp_simple_forward_handler) {
//                                 uint64_t sent_bytes = 0;

//                                 if (nf->chain_position + 1 <
//                                     chain->chain_length) {
//                                         uint16_t next_pos =
//                                                 nf->chain_position + 1;
//                                         uint16_t next_id =
//                                                 chain->chain_order[next_pos];
//                                         struct afxdp_nf *next_nf =
//                                                 &chain->nfs[next_id];
//                                         unsigned sent;

//                                         for (j = 0; j < dequeued; j++) {
//                                                 batch[j]->meta.chain_index =
//                                                         next_pos;
//                                                 sent_bytes +=
//                                                         batch[j]->desc.len;
//                                         }
//                                         sent = rte_ring_enqueue_burst(
//                                                 (struct rte_ring *)next_nf->rx_ring,
//                                                 (void **)batch, dequeued, NULL);
//                                         afxdp_counter_update_max(
//                                                 &next_nf->stats.rx_ring_high_water,
//                                                 rte_ring_count((struct rte_ring *)
//                                                                next_nf->rx_ring));
//                                         AFXDP_COUNTER_ADD(
//                                                 &next_nf->stats, rx_ring_full,
//                                                 dequeued - sent);
//                                         AFXDP_COUNTER_ADD(&nf->stats,
//                                                           tx_packets, sent);
//                                         if (sent != dequeued) {
//                                                 uint64_t frames[
//                                                         AFXDP_NF_RING_BURST];
//                                                 sent_bytes = 0;
//                                                 for (j = 0; j < sent; j++)
//                                                         sent_bytes +=
//                                                                 batch[j]->desc.len;
//                                                 for (j = sent; j < dequeued; j++)
//                                                         frames[j - sent] =
//                                                                 batch[j]->desc.umem_addr;
//                                                 (void)afxdp_free_umem_frames(
//                                                         chain->xsk, frames,
//                                                         dequeued - sent);
//                                                 (void)afxdp_holder_free_burst(
//                                                         chain, &batch[sent],
//                                                         dequeued - sent);
//                                                 AFXDP_COUNTER_ADD(
//                                                         &nf->stats, dropped,
//                                                         dequeued - sent);
//                                         }
//                                         AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
//                                                           sent_bytes);
//                                 } else {
//                                         uint32_t lengths[
//                                                 AFXDP_NF_RING_BURST];
//                                         uint32_t sent;

//                                         for (j = 0; j < dequeued; j++)
//                                                 lengths[j] = batch[j]->desc.len;
//                                         sent = afxdp_submit_egress(
//                                                 ctx, batch, dequeued);
//                                         for (j = 0; j < sent; j++)
//                                                 sent_bytes += lengths[j];
//                                         AFXDP_COUNTER_ADD(&nf->stats,
//                                                           tx_packets, sent);
//                                         AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
//                                                           sent_bytes);
//                                 }
//                                 continue;
//                         }

//                         for (j = 0; j < dequeued; j++) {
//                                 struct afxdp_pkt_holder *pkt = batch[j];
//                                 uint32_t pkt_len = pkt->desc.len;
//                                 uint16_t target = AFXDP_MAX_CHAIN_LENGTH;

//                                 switch (pkt->meta.action) {
//                                 case AFXDP_NF_ACTION_NEXT: {
//                                         uint16_t next_pos = nf->chain_position + 1;
//                                         if (next_pos < chain->chain_length) {
//                                                 target = chain->chain_order[next_pos];
//                                                 pkt->meta.chain_index = next_pos;
//                                         } else {
//                                                 egress_lens[egress_count] = pkt->desc.len;
//                                                 egress[egress_count++] = pkt;
//                                         }
//                                         break;
//                                 }
//                                 case AFXDP_NF_ACTION_OUT:
//                                         egress_lens[egress_count] = pkt->desc.len;
//                                         egress[egress_count++] = pkt;
//                                         break;

//                                 case AFXDP_NF_ACTION_TONF: {
//                                         uint16_t dest = pkt->meta.destination;
//                                         if (dest < chain->chain_length &&
//                                             chain->nfs[dest].active)
//                                                 target = dest;
//                                         else
//                                                 drops[drop_count++] = pkt;
//                                         break;
//                                 }
//                                 case AFXDP_NF_ACTION_DROP:
//                                 default:
//                                         drops[drop_count++] = pkt;
//                                         break;
//                                 }

//                                 if (target < chain->chain_length) {
//                                         route_lens[target][route_count[target]] =
//                                                 pkt_len;
//                                         routes[target][route_count[target]++] = pkt;
//                                 }
//                         }

//                         for (uint16_t target = 0;
//                              target < chain->chain_length; target++) {
//                                 struct afxdp_nf *next_nf = &chain->nfs[target];
//                                 unsigned routed = route_count[target];
//                                 unsigned sent;
//                                 uint64_t sent_bytes = 0;
//                                 if (routed == 0)
//                                         continue;
//                                 sent = rte_ring_enqueue_burst(
//                                         (struct rte_ring *)next_nf->rx_ring,
//                                         (void **)routes[target], routed, NULL);
//                                 afxdp_counter_update_max(
//                                         &next_nf->stats.rx_ring_high_water,
//                                         rte_ring_count((struct rte_ring *)next_nf->rx_ring));
//                                 AFXDP_COUNTER_ADD(&next_nf->stats, rx_ring_full,
//                                                   routed - sent);
//                                 for (unsigned k = 0; k < sent; k++)
//                                         sent_bytes += route_lens[target][k];
//                                 AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
//                                 AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
//                                                   sent_bytes);
//                                 for (unsigned k = sent; k < routed; k++)
//                                         drops[drop_count++] = routes[target][k];
//                         }

//                         /* Batch-submit all egress packets for this NF */
//                         if (egress_count > 0) {
//                                 uint32_t sent = afxdp_submit_egress(
//                                         ctx, egress, egress_count);
//                                 uint64_t sent_bytes = 0;
//                                 for (uint32_t k = 0; k < sent; k++)
//                                         sent_bytes += egress_lens[k];
//                                 AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
//                                 AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
//                                                   sent_bytes);
//                         }

//                         if (drop_count > 0) {
//                                 uint64_t frames[AFXDP_NF_RING_BURST];
//                                 for (uint32_t k = 0; k < drop_count; k++)
//                                         frames[k] = drops[k]->desc.umem_addr;
//                                 (void)afxdp_free_umem_frames(
//                                         chain->xsk, frames, drop_count);
//                                 (void)afxdp_holder_free_burst(
//                                         chain, drops, drop_count);
//                                 AFXDP_COUNTER_ADD(&nf->stats, dropped,
//                                                   drop_count);
//                         }
//                 }

//                 /* The current mlx5 zero-copy path needs continued kicks while
//                  * descriptors remain outstanding, even when this pass did not
//                  * publish a new burst. complete_tx() is a no-op at zero. */
//                 afxdp_complete_tx(ctx->xsk_socket);
//         }

//         AFXDP_LOG_INFO("TX thread exited");
//         return NULL;
// }

static void *afxdp_tx_thread_generic_main(void *arg)
        __attribute__((noinline));

/* Compact hot loop for the configured linear simple_forward chain.  Keeping
 * the generic routing matrices out of this stack frame is important: those
 * matrices are never used by NEXT-only chains and needlessly evict rte_ring
 * metadata and holder pointers from the 32 KiB L1D cache. */
static void *
afxdp_tx_thread_main(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;
        struct afxdp_chain_ctx *chain = ctx->chain;

        if (!chain)
                return NULL;
        /* The linear NEXT-only optimization cannot bypass a configured
         * manager-side handoff boundary. */
        if (ctx->crosschain && ctx->crosschain->a2o_rule.enabled)
                return afxdp_tx_thread_generic_main(arg);
        for (uint16_t i = 0; i < chain->chain_length; i++) {
                struct afxdp_nf *nf = &chain->nfs[chain->chain_order[i]];
                if (!nf->function_table ||
                    nf->function_table->pkt_handler !=
                            afxdp_simple_forward_handler)
                        return afxdp_tx_thread_generic_main(arg);
        }

        afxdp_set_thread_affinity(ctx->port0_tx_core);
        AFXDP_LOG_INFO("Linear native TX thread started (NFs=%u, burst=%u)",
                       chain->chain_length, AFXDP_NF_RING_BURST);

        AFXDP_DEMAND_BEGIN(demand, "port0-tx", "tx", -1, ctx->port0_tx_core);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                afxdp_drain_cq(ctx->xsk_socket);

                for (int n = (int)chain->chain_length - 1; n >= 0; n--) {
                        struct afxdp_nf *nf =
                                &chain->nfs[chain->chain_order[n]];
                        struct afxdp_pkt_holder *batch[AFXDP_NF_RING_BURST];
                        uint32_t lengths[AFXDP_NF_RING_BURST];
                        unsigned budget = AFXDP_NF_RING_BURST;
                        unsigned dequeued;
                        uint64_t sent_bytes = 0;

                        if (nf->chain_position + 1 < chain->chain_length) {
                                uint16_t next_id = chain->chain_order[
                                        nf->chain_position + 1];
                                unsigned free_slots = rte_ring_free_count(
                                        (struct rte_ring *)
                                        chain->nfs[next_id].rx_ring);
                                if (free_slots < budget)
                                        budget = free_slots;
                        } else {
                                unsigned free_slots = xsk_prod_nb_free(
                                        &ctx->xsk_socket->tx, budget);
                                if (free_slots < budget)
                                        budget = free_slots;
                        }
                        if (budget == 0)
                                continue;

                        dequeued = rte_ring_dequeue_burst(
                                (struct rte_ring *)nf->tx_ring,
                                (void **)batch, budget, NULL);
                        if (dequeued == 0)
                                continue;
                        AFXDP_COUNTER_INC(&nf->stats, tx_bursts);
                        AFXDP_DEMAND_MOVED(dequeued);

                        if (nf->chain_position + 1 < chain->chain_length) {
                                uint16_t next_pos = nf->chain_position + 1;
                                uint16_t next_id = chain->chain_order[next_pos];
                                struct afxdp_nf *next_nf =
                                        &chain->nfs[next_id];
                                unsigned sent;

                                for (unsigned i = 0; i < dequeued; i++) {
                                        batch[i]->meta.chain_index = next_pos;
                                        sent_bytes += batch[i]->desc.len;
                                }
                                sent = rte_ring_enqueue_burst(
                                        (struct rte_ring *)next_nf->rx_ring,
                                        (void **)batch, dequeued, NULL);
                                afxdp_counter_update_max(
                                        &next_nf->stats.rx_ring_high_water,
                                        rte_ring_count((struct rte_ring *)
                                                       next_nf->rx_ring));
                                AFXDP_COUNTER_ADD(&next_nf->stats, rx_ring_full,
                                                  dequeued - sent);
                                if (unlikely(sent != dequeued)) {
                                        uint64_t frames[AFXDP_NF_RING_BURST];

                                        sent_bytes = 0;
                                        for (unsigned i = 0; i < sent; i++)
                                                sent_bytes += batch[i]->desc.len;
                                        for (unsigned i = sent; i < dequeued; i++)
                                                frames[i - sent] =
                                                        batch[i]->desc.umem_addr;
                                        (void)afxdp_free_umem_frames(
                                                chain->xsk, frames,
                                                dequeued - sent);
                                        (void)afxdp_holder_free_burst(
                                                chain, &batch[sent],
                                                dequeued - sent);
                                        AFXDP_COUNTER_ADD(&nf->stats, dropped,
                                                          dequeued - sent);
                                }
                                AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
                                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                  sent_bytes);
                        } else {
                                uint32_t sent;

                                for (unsigned i = 0; i < dequeued; i++)
                                        lengths[i] = batch[i]->desc.len;
                                sent = afxdp_submit_egress(ctx, batch, dequeued);
                                for (unsigned i = 0; i < sent; i++)
                                        sent_bytes += lengths[i];
                                AFXDP_COUNTER_ADD(&nf->stats, tx_packets, sent);
                                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                  sent_bytes);
                        }
                }
        }
        AFXDP_DEMAND_END(demand);

        AFXDP_LOG_INFO("Linear native TX thread exited");
        return NULL;
}


static void * __attribute__((noinline))
afxdp_tx_thread_generic_main(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;
        struct afxdp_chain_ctx *chain = ctx->chain;

        if (!chain) {
                AFXDP_LOG_WARN("TX thread: no chain context, exiting");
                return NULL;
        }

        afxdp_set_thread_affinity(ctx->port0_tx_core);

        AFXDP_LOG_INFO("TX thread started (NFs=%u)", chain->chain_length);

        AFXDP_DEMAND_BEGIN(demand, "port0-tx", "tx", -1, ctx->port0_tx_core);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                int n;

                /*
                 * TEST CHANGE:
                 *
                 * Track whether THIS pass actually publishes any new
                 * descriptors to the AF_XDP TX ring.
                 *
                 * Previously afxdp_complete_tx() was called on every spin
                 * whenever outstanding_tx != 0. Since complete_tx() performs
                 * sendto(), that can result in repeated TX-kick syscalls even
                 * when this pass did not submit new TX work.
                 */
                bool submitted_tx_this_pass = false;

                /*
                 * Drain completions FIRST before processing NFs.
                 *
                 * This does NOT call sendto(). It only reclaims completed
                 * UMEM TX frames so that the RX side can reuse them.
                 */
                afxdp_drain_cq(ctx->xsk_socket);

                /*
                 * Drain downstream before upstream.
                 *
                 * For a two-NF chain this means:
                 *
                 *   NF1 TX -> AF_XDP TX
                 *   NF0 TX -> NF1 RX
                 *
                 * This creates downstream space before advancing upstream
                 * packets.
                 */
                for (n = (int)chain->chain_length - 1; n >= 0; n--) {
                        struct afxdp_nf *nf =
                                &chain->nfs[chain->chain_order[n]];

                        struct afxdp_pkt_holder *
                                batch[AFXDP_NF_RING_BURST];

                        unsigned dequeued, j;

                        struct afxdp_pkt_holder *
                                routes[AFXDP_MAX_CHAIN_LENGTH]
                                      [AFXDP_NF_RING_BURST];

                        uint32_t route_lens[AFXDP_MAX_CHAIN_LENGTH]
                                           [AFXDP_NF_RING_BURST];

                        unsigned route_count[AFXDP_MAX_CHAIN_LENGTH] = { 0 };

                        struct afxdp_pkt_holder *
                                egress[AFXDP_NF_RING_BURST];

                        uint32_t egress_lens[AFXDP_NF_RING_BURST];

                        struct afxdp_pkt_holder *
                                drops[AFXDP_NF_RING_BURST];

                        struct afxdp_pkt_holder *
                                a2o[AFXDP_NF_RING_BURST];

                        uint32_t egress_count = 0;
                        uint32_t drop_count = 0;
                        uint32_t a2o_count = 0;
                        unsigned dequeue_budget = AFXDP_NF_RING_BURST;

                        if (!nf->active || !nf->tx_ring)
                                continue;

                        /*
                         * Bound dequeue by capacity of the next destination.
                         *
                         * Intermediate NF:
                         *     limit by next NF RX-ring space.
                         *
                         * Last NF:
                         *     limit by AF_XDP TX-ring space.
                         */
                        {
                                unsigned ordinary_capacity;
                                bool a2o_boundary = ctx->crosschain &&
                                        ctx->crosschain->a2o_rule.enabled &&
                                        ctx->crosschain->a2o_rule.source_stage ==
                                                nf->chain_position;

                                if (nf->chain_position + 1 <
                                    chain->chain_length) {
                                        uint16_t next_id = chain->chain_order[
                                                nf->chain_position + 1];
                                        ordinary_capacity = rte_ring_free_count(
                                                (struct rte_ring *)
                                                chain->nfs[next_id].rx_ring);
                                } else {
                                        ordinary_capacity = xsk_prod_nb_free(
                                                &ctx->xsk_socket->tx,
                                                dequeue_budget);
                                }
                                if (a2o_boundary) {
                                        unsigned a2o_capacity =
                                                crosschain_a2o_export_capacity(ctx);
                                        uint64_t combined =
                                                (uint64_t)ordinary_capacity +
                                                a2o_capacity;
                                        dequeue_budget = combined < dequeue_budget
                                                ? (unsigned)combined
                                                : dequeue_budget;
                                } else if (ordinary_capacity < dequeue_budget) {
                                        dequeue_budget = ordinary_capacity;
                                }
                        }

                        if (dequeue_budget == 0)
                                continue;

                        dequeued = rte_ring_dequeue_burst(
                                (struct rte_ring *)nf->tx_ring,
                                (void **)batch,
                                dequeue_budget,
                                NULL);

                        if (dequeued > 0)
                                AFXDP_COUNTER_INC(
                                        &nf->stats, tx_bursts);
                        AFXDP_DEMAND_MOVED(dequeued);

                        /*
                         * Fast path for native simple_forward.
                         */
                        if (dequeued > 0 &&
                            nf->function_table &&
                            nf->function_table->pkt_handler ==
                                    afxdp_simple_forward_handler &&
                            !(ctx->crosschain &&
                              ctx->crosschain->a2o_rule.enabled &&
                              ctx->crosschain->a2o_rule.source_stage ==
                                      nf->chain_position)) {

                                uint64_t sent_bytes = 0;

                                /*
                                 * Intermediate simple_forward NF:
                                 *
                                 * NF TX -> next NF RX
                                 */
                                if (nf->chain_position + 1 <
                                    chain->chain_length) {

                                        uint16_t next_pos =
                                                nf->chain_position + 1;

                                        uint16_t next_id =
                                                chain->chain_order[next_pos];

                                        struct afxdp_nf *next_nf =
                                                &chain->nfs[next_id];

                                        unsigned sent;

                                        for (j = 0;
                                             j < dequeued;
                                             j++) {
                                                batch[j]->meta.chain_index =
                                                        next_pos;

                                                sent_bytes +=
                                                        batch[j]->desc.len;
                                        }

                                        sent = rte_ring_enqueue_burst(
                                                (struct rte_ring *)
                                                next_nf->rx_ring,
                                                (void **)batch,
                                                dequeued,
                                                NULL);

                                        afxdp_counter_update_max(
                                                &next_nf->stats
                                                         .rx_ring_high_water,
                                                rte_ring_count(
                                                        (struct rte_ring *)
                                                        next_nf->rx_ring));

                                        AFXDP_COUNTER_ADD(
                                                &next_nf->stats,
                                                rx_ring_full,
                                                dequeued - sent);

                                        AFXDP_COUNTER_ADD(
                                                &nf->stats,
                                                tx_packets,
                                                sent);

                                        if (sent != dequeued) {
                                                uint64_t frames[
                                                        AFXDP_NF_RING_BURST];

                                                sent_bytes = 0;

                                                for (j = 0;
                                                     j < sent;
                                                     j++) {
                                                        sent_bytes +=
                                                                batch[j]
                                                                    ->desc.len;
                                                }

                                                for (j = sent;
                                                     j < dequeued;
                                                     j++) {
                                                        frames[j - sent] =
                                                                batch[j]
                                                                    ->desc
                                                                    .umem_addr;
                                                }

                                                (void)
                                                afxdp_free_umem_frames(
                                                        chain->xsk,
                                                        frames,
                                                        dequeued - sent);

                                                (void)
                                                afxdp_holder_free_burst(
                                                        chain,
                                                        &batch[sent],
                                                        dequeued - sent);

                                                AFXDP_COUNTER_ADD(
                                                        &nf->stats,
                                                        dropped,
                                                        dequeued - sent);
                                        }

                                        AFXDP_COUNTER_ADD(
                                                &nf->stats,
                                                tx_bytes,
                                                sent_bytes);
                                } else {
                                        /*
                                         * Final native NF:
                                         *
                                         * NF TX -> AF_XDP TX.
                                         */
                                        uint32_t lengths[
                                                AFXDP_NF_RING_BURST];

                                        uint32_t sent;

                                        for (j = 0;
                                             j < dequeued;
                                             j++) {
                                                lengths[j] =
                                                        batch[j]->desc.len;
                                        }

                                        sent = afxdp_submit_egress(
                                                ctx,
                                                batch,
                                                dequeued);

                                        /*
                                         * TEST CHANGE:
                                         *
                                         * Only request an end-of-pass
                                         * TX kick if this pass actually
                                         * published TX descriptors.
                                         */
                                        if (sent > 0)
                                                submitted_tx_this_pass = true;

                                        for (j = 0;
                                             j < sent;
                                             j++) {
                                                sent_bytes += lengths[j];
                                        }

                                        AFXDP_COUNTER_ADD(
                                                &nf->stats,
                                                tx_packets,
                                                sent);

                                        AFXDP_COUNTER_ADD(
                                                &nf->stats,
                                                tx_bytes,
                                                sent_bytes);
                                }

                                continue;
                        }

                        /*
                         * Generic routing path.
                         */
                        for (j = 0; j < dequeued; j++) {
                                struct afxdp_pkt_holder *pkt = batch[j];
                                uint32_t pkt_len = pkt->desc.len;
                                uint16_t target =
                                        AFXDP_MAX_CHAIN_LENGTH;

                                if (crosschain_should_a2o(
                                            ctx, nf->chain_position, pkt)) {
                                        a2o[a2o_count++] = pkt;
                                        continue;
                                }

                                switch (pkt->meta.action) {
                                case AFXDP_NF_ACTION_NEXT: {
                                        uint16_t next_pos =
                                                nf->chain_position + 1;

                                        if (next_pos <
                                            chain->chain_length) {
                                                target =
                                                        chain->chain_order[
                                                                next_pos];

                                                pkt->meta.chain_index =
                                                        next_pos;
                                        } else {
                                                egress_lens[egress_count] =
                                                        pkt->desc.len;

                                                egress[egress_count++] =
                                                        pkt;
                                        }
                                        break;
                                }

                                case AFXDP_NF_ACTION_OUT:
                                        egress_lens[egress_count] =
                                                pkt->desc.len;

                                        egress[egress_count++] =
                                                pkt;
                                        break;

                                case AFXDP_NF_ACTION_TONF: {
                                        uint16_t dest =
                                                pkt->meta.destination;

                                        if (dest <
                                                    chain->chain_length &&
                                            chain->nfs[dest].active) {
                                                target = dest;
                                        } else {
                                                drops[drop_count++] =
                                                        pkt;
                                        }
                                        break;
                                }

                                case AFXDP_NF_ACTION_DROP:
                                default:
                                        drops[drop_count++] = pkt;
                                        break;
                                }

                                if (target <
                                    chain->chain_length) {
                                        route_lens[target]
                                                  [route_count[target]] =
                                                pkt_len;

                                        routes[target]
                                              [route_count[target]++] =
                                                pkt;
                                }
                        }

                        /*
                         * Route packets to target NFs.
                         */
                        for (uint16_t target = 0;
                             target < chain->chain_length;
                             target++) {

                                struct afxdp_nf *next_nf =
                                        &chain->nfs[target];

                                unsigned routed =
                                        route_count[target];

                                unsigned sent;
                                uint64_t sent_bytes = 0;

                                if (routed == 0)
                                        continue;

                                sent = rte_ring_enqueue_burst(
                                        (struct rte_ring *)
                                        next_nf->rx_ring,
                                        (void **)routes[target],
                                        routed,
                                        NULL);

                                afxdp_counter_update_max(
                                        &next_nf->stats
                                                 .rx_ring_high_water,
                                        rte_ring_count(
                                                (struct rte_ring *)
                                                next_nf->rx_ring));

                                AFXDP_COUNTER_ADD(
                                        &next_nf->stats,
                                        rx_ring_full,
                                        routed - sent);

                                for (unsigned k = 0;
                                     k < sent;
                                     k++) {
                                        sent_bytes +=
                                                route_lens[target][k];
                                }

                                AFXDP_COUNTER_ADD(
                                        &nf->stats,
                                        tx_packets,
                                        sent);

                                AFXDP_COUNTER_ADD(
                                        &nf->stats,
                                        tx_bytes,
                                        sent_bytes);

                                for (unsigned k = sent;
                                     k < routed;
                                     k++) {
                                        drops[drop_count++] =
                                                routes[target][k];
                                }
                        }

                        if (a2o_count > 0) {
                                uint64_t bytes_before = AFXDP_COUNTER_LOAD(
                                        &ctx->crosschain->stats, a2o_bytes);
                                unsigned sent = crosschain_export_a2o(
                                        ctx, nf->chain_position, a2o,
                                        a2o_count);
                                uint64_t sent_bytes = AFXDP_COUNTER_LOAD(
                                        &ctx->crosschain->stats, a2o_bytes) -
                                        bytes_before;
                                AFXDP_COUNTER_ADD(&nf->stats, tx_packets,
                                                  sent);
                                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                  sent_bytes);
                                AFXDP_COUNTER_ADD(&nf->stats, dropped,
                                                  a2o_count - sent);
                        }

                        /*
                         * Generic egress packets.
                         */
                        if (egress_count > 0) {
                                uint32_t sent =
                                        afxdp_submit_egress(
                                                ctx,
                                                egress,
                                                egress_count);

                                uint64_t sent_bytes = 0;

                                /*
                                 * TEST CHANGE:
                                 *
                                 * Same condition as the simple_forward
                                 * fast path.
                                 */
                                if (sent > 0)
                                        submitted_tx_this_pass = true;

                                for (uint32_t k = 0;
                                     k < sent;
                                     k++) {
                                        sent_bytes +=
                                                egress_lens[k];
                                }

                                AFXDP_COUNTER_ADD(
                                        &nf->stats,
                                        tx_packets,
                                        sent);

                                AFXDP_COUNTER_ADD(
                                        &nf->stats,
                                        tx_bytes,
                                        sent_bytes);
                        }

                        if (drop_count > 0) {
                                uint64_t frames[
                                        AFXDP_NF_RING_BURST];

                                for (uint32_t k = 0;
                                     k < drop_count;
                                     k++) {
                                        frames[k] =
                                                drops[k]->desc.umem_addr;
                                }

                                (void)afxdp_free_umem_frames(
                                        chain->xsk,
                                        frames,
                                        drop_count);

                                (void)afxdp_holder_free_burst(
                                        chain,
                                        drops,
                                        drop_count);

                                AFXDP_COUNTER_ADD(
                                        &nf->stats,
                                        dropped,
                                        drop_count);
                        }
                }

                /*
                 * TEST CHANGE:
                 *
                 * OLD:
                 *
                 *     afxdp_complete_tx(ctx->xsk_socket);
                 *
                 * That calls sendto() on every busy-loop pass whenever
                 * outstanding_tx != 0.
                 *
                 * NEW:
                 *
                 * Kick only if this particular pass actually submitted
                 * new descriptors to the AF_XDP TX ring.
                 *
                 * Completion draining still occurs at the top of every
                 * iteration through afxdp_drain_cq().
                 */
                if (submitted_tx_this_pass)
                        afxdp_drain_cq(ctx->xsk_socket);
        }
        AFXDP_DEMAND_END(demand);

        AFXDP_LOG_INFO("TX thread exited");
        return NULL;
}

struct afxdp_native_nf_arg {
        struct afxdp_manager_ctx *ctx;
        uint16_t nf_idx;
};

/****************************************************************************
 *
 *                       NATIVE NF THREAD
 *
 *   Runs the function-table handler resolved from the native NF registry.
 *
 ****************************************************************************/

/* The NF loop. Inlined into two thread entries: afxdp_native_nf_thread
 * passes the constant 0, so the T1 spin compiles out of the default path;
 * afxdp_native_nf_thread_spin serves only the NF selected by
 * AFXDP_NF_SPIN_INDEX. */
static inline __attribute__((always_inline)) void *
afxdp_native_nf_run(void *arg, const uint64_t spin_cycles) {
        struct afxdp_native_nf_arg *nf_arg =
                (struct afxdp_native_nf_arg *)arg;
        struct afxdp_manager_ctx *ctx = nf_arg->ctx;
        struct afxdp_chain_ctx *chain = ctx->chain;
        struct afxdp_nf *nf = &chain->nfs[nf_arg->nf_idx];

        AFXDP_LOG_INFO("Native NF %u thread started", nf->nf_id);

        afxdp_set_thread_affinity(ctx->native_nf_cores[nf_arg->nf_idx]);

        if (!nf->function_table || !nf->function_table->pkt_handler) {
                AFXDP_LOG_ERR("Native NF %u has no function_table — chain was not "
                              "initialised via afxdp_chain_init_from_spec(). "
                              "Exiting NF thread to avoid silent pass-through.",
                              nf->nf_id);
                free(nf_arg);
                return NULL;
        }

        /* Call NF setup if provided */
        if (nf->function_table->setup)
                nf->function_table->setup(nf);

        AFXDP_DEMAND_BEGIN(demand, "native-nf", "nf", nf_arg->nf_idx,
                           ctx->native_nf_cores[nf_arg->nf_idx]);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                struct afxdp_pkt_holder *batch[AFXDP_NF_RING_BURST];
                uint64_t drop_frames[AFXDP_NF_RING_BURST];
                unsigned dequeued, j;
                uint64_t rx_bytes = 0;

                dequeued = rte_ring_dequeue_burst(
                        (struct rte_ring *)nf->rx_ring,
                        (void **)batch,
                        RTE_MIN((unsigned)AFXDP_NF_RING_BURST,
                                rte_ring_free_count(
                                        (struct rte_ring *)nf->tx_ring)),
                        NULL);

                for (j = 0; j < dequeued; j++) {
                        struct afxdp_pkt_holder *pkt = batch[j];
                        rx_bytes += pkt->desc.len;

                        /* Call the registered NF handler */
                        {
                                int benchmark = afxdp_bench_increment_hop(
                                        ctx, pkt);
                                if (benchmark > 0)
                                        AFXDP_COUNTER_INC(&nf->stats,
                                                          benchmark_packets);
                                else if (benchmark < 0) {
                                        AFXDP_COUNTER_INC(
                                                &nf->stats,
                                                benchmark_hop_failures);
                                        pkt->meta.action =
                                                AFXDP_NF_ACTION_DROP;
                                }
                        }
                        if (pkt->meta.action != AFXDP_NF_ACTION_DROP) {
                                if (nf->function_table &&
                                    nf->function_table->pkt_handler ==
                                            afxdp_simple_forward_handler)
                                        pkt->meta.action =
                                                AFXDP_NF_ACTION_NEXT;
                                else if (nf->function_table &&
                                         nf->function_table->pkt_handler)
                                        nf->function_table->pkt_handler(
                                                pkt, nf);
                                else
                                        pkt->meta.action =
                                                AFXDP_NF_ACTION_NEXT;
                        }

                }
                /* T1: W extra ns of work per packet, before forwarding. */
                if (spin_cycles && dequeued > 0)
                        afxdp_nf_spin(spin_cycles * dequeued);

                AFXDP_COUNTER_ADD(&nf->stats, rx_packets, dequeued);
                AFXDP_COUNTER_ADD(&nf->stats, rx_bytes, rx_bytes);
                if (dequeued > 0)
                        AFXDP_COUNTER_INC(&nf->stats, rx_bursts);
                AFXDP_DEMAND_MOVED(dequeued);

                if (dequeued > 0) {
                        unsigned enqueued = rte_ring_enqueue_burst(
                                (struct rte_ring *)nf->tx_ring,
                                (void **)batch, dequeued, NULL);
                        afxdp_counter_update_max(
                                &nf->stats.tx_ring_high_water,
                                rte_ring_count((struct rte_ring *)nf->tx_ring));
                        AFXDP_COUNTER_ADD(&nf->stats, tx_ring_full,
                                          dequeued - enqueued);
                        for (j = enqueued; j < dequeued; j++)
                                drop_frames[j - enqueued] =
                                        batch[j]->desc.umem_addr;
                        (void)afxdp_free_umem_frames(
                                chain->xsk, drop_frames,
                                dequeued - enqueued);
                        (void)afxdp_holder_free_burst(
                                chain, &batch[enqueued], dequeued - enqueued);
                        AFXDP_COUNTER_ADD(&nf->stats, dropped,
                                          dequeued - enqueued);
                }
        }
        AFXDP_DEMAND_END(demand);

        /* Call NF teardown if provided */
        if (nf->function_table->teardown)
                nf->function_table->teardown(nf);

        AFXDP_LOG_INFO("Native NF %u thread exited", nf->nf_id);
        free(nf_arg);
        return NULL;
}

static void *
afxdp_native_nf_thread(void *arg) {
        return afxdp_native_nf_run(arg, 0);
}

static void *
afxdp_native_nf_thread_spin(void *arg) {
        return afxdp_native_nf_run(arg, afxdp_nf_spin_cycles);
}

static void *
afxdp_mgr_thread_main(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;
        struct afxdp_socket_info *xsk = ctx->cfg.bench_onvm_only
                ? ctx->xsk_socket_dpdk : ctx->xsk_socket;
        struct afxdp_stats_record previous = { 0 };
        unsigned int interval = ctx->cfg.stats_interval;
        uint64_t start_time = afxdp_gettime();
        uint64_t next_report = start_time + (uint64_t)interval * 1000000000ULL;

        afxdp_set_thread_affinity(ctx->manager_core);
        AFXDP_DEMAND_BACKGROUND_BEGIN(demand, "manager", ctx->manager_core);
        setlocale(LC_NUMERIC, "en_US");
        previous.timestamp = start_time;
        if (ctx->cfg.combined_mode && ctx->xsk_socket_dpdk)
                ctx->xsk_socket_dpdk->prev_stats.timestamp = start_time;

        while (!ctx->global_exit) {
                usleep(10000);
                if (ctx->global_exit)
                        break;
#ifdef USE_COMBINED
                if (ctx->cfg.combined_mode)
                        combined_onvm_control_step(ctx);
#endif

                if (ctx->cfg.verbose && afxdp_gettime() >= next_report) {
                        if (!ctx->cfg.bench_onvm_only) {
                                struct afxdp_stats_record current;
                                __atomic_store_n(&xsk->stats.timestamp,
                                                 afxdp_gettime(),
                                                 __ATOMIC_RELAXED);
                                afxdp_stats_snapshot(&xsk->stats, &current);
                                if (ctx->cfg.combined_mode)
                                        printf("Port 0 (AF_XDP) ");
                                afxdp_stats_print(&current, &previous);
                                afxdp_socket_health_print(
                                        xsk, "port0", ctx->cfg.xsk_poll_mode);
                                previous = current;

                                /* Print per-NF chain stats (Port 0) */
                                if (ctx->chain)
                                        afxdp_chain_print_stats(ctx->chain);
                        }

                        /* Print Port 1 stats (combined mode) */
                        if (ctx->cfg.combined_mode && ctx->xsk_socket_dpdk) {
                                struct afxdp_socket_info *xsk1 = ctx->xsk_socket_dpdk;
                                struct afxdp_stats_record current1;
                                __atomic_store_n(&xsk1->stats.timestamp,
                                                 afxdp_gettime(),
                                                 __ATOMIC_RELAXED);
                                afxdp_stats_snapshot(&xsk1->stats, &current1);
                                printf("Port 1 (ONVM over AF_XDP) ");
                                afxdp_stats_print(&current1,
                                                  &xsk1->prev_stats);
                                afxdp_socket_health_print(
                                        xsk1, "port1",
                                        ctx->cfg.xsk_poll_mode);
                                xsk1->prev_stats = current1;
                        }
#ifdef USE_COMBINED
                        if (ctx->cfg.combined_mode) {
                                combined_onvm_print_stats(ctx, false);
                                combined_onvm_print_stats(ctx, true);
                                crosschain_print_stats(ctx, false);
                                crosschain_print_stats(ctx, true);
                        }
#endif
                        next_report = afxdp_gettime() +
                                      (uint64_t)interval * 1000000000ULL;
                }

                if (ctx->cfg.time_to_live) {
                        uint64_t elapsed_s = (afxdp_gettime() - start_time)
                                             / 1000000000ULL;
                        if (elapsed_s >= ctx->cfg.time_to_live) {
                                AFXDP_LOG_INFO("TTL exceeded (%u s)",
                                               ctx->cfg.time_to_live);
                                ctx->global_exit = true;
                        }
                }

                if (ctx->cfg.pkt_limit &&
                    AFXDP_COUNTER_LOAD(&xsk->stats, rx_packets) >=
                            ctx->cfg.pkt_limit) {
                        AFXDP_LOG_INFO("Packet limit reached (%lu)",
                                       ctx->cfg.pkt_limit);
                        ctx->global_exit = true;
                }
        }
        AFXDP_DEMAND_END(demand);
        return NULL;
}

static void *
afxdp_wakeup_thread_main(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;

        while (!ctx->global_exit)
                usleep(200000);

        ctx->global_exit = true;
        return NULL;
}

/*
 * E4 (opt-in): pass configured IPv4 TCP/UDP ports to the kernel stack.
 * AFXDP_XDP_PASS="tcp:5201[,udp:5001...]" fills xpm_pass_ports in the given
 * program's object and sets xpm_pass_config[0] to the rule count, then reads
 * every entry back. Unset or empty: no map is touched (historical policy).
 */
static int
afxdp_install_pass_rules(struct xdp_program *prog, const char *port) {
        const char *spec = getenv("AFXDP_XDP_PASS");
        struct afxdp_pass_rule rules[AFXDP_PASS_RULES_MAX];
        struct bpf_object *obj;
        struct bpf_map *ports_map, *config_map;
        int count, ports_fd, config_fd;
        uint32_t zero = 0, stored = 0;
        bool verified = true;

        count = afxdp_parse_pass_rules(spec, rules, AFXDP_PASS_RULES_MAX);
        if (count < 0) {
                AFXDP_LOG_ERR("invalid AFXDP_XDP_PASS='%s' (expected "
                              "tcp|udp:PORT[,...], at most %d distinct rules)",
                              spec, AFXDP_PASS_RULES_MAX);
                return -EINVAL;
        }
        if (count == 0)
                return 0;
        if (strcmp(xdp_program__name(prog), AFXDP_DEFAULT_XDP_PROG) != 0) {
                AFXDP_LOG_ERR("AFXDP_XDP_PASS needs XDP program '%s' (loaded: '%s')",
                              AFXDP_DEFAULT_XDP_PROG, xdp_program__name(prog));
                return -EINVAL;
        }
        obj = xdp_program__bpf_obj(prog);
        ports_map = obj ? bpf_object__find_map_by_name(obj, "xpm_pass_ports") : NULL;
        config_map = obj ? bpf_object__find_map_by_name(obj, "xpm_pass_config") : NULL;
        if (!ports_map || !config_map) {
                AFXDP_LOG_ERR("AFXDP_XDP_PASS set, but the XDP object has no "
                              "pass-rule maps; rebuild af_xdp_kern.o");
                return -ENOENT;
        }
        ports_fd = bpf_map__fd(ports_map);
        config_fd = bpf_map__fd(config_map);
        if (ports_fd < 0 || config_fd < 0)
                return -ENOENT;
        for (int i = 0; i < count; i++) {
                struct { uint8_t proto, pad; uint16_t port; } key = {
                        rules[i].proto, 0, htons(rules[i].port) };
                uint8_t one = 1;

                if (bpf_map_update_elem(ports_fd, &key, &one, BPF_ANY) != 0) {
                        AFXDP_LOG_ERR("cannot install XDP pass rule %d: %s",
                                      i, strerror(errno));
                        return -errno;
                }
        }
        stored = (uint32_t)count;
        if (bpf_map_update_elem(config_fd, &zero, &stored, BPF_ANY) != 0) {
                AFXDP_LOG_ERR("cannot enable XDP pass rules: %s", strerror(errno));
                return -errno;
        }
        for (int i = 0; i < count; i++) {
                struct { uint8_t proto, pad; uint16_t port; } key = {
                        rules[i].proto, 0, htons(rules[i].port) };
                uint8_t value = 0;

                if (bpf_map_lookup_elem(ports_fd, &key, &value) != 0 || value != 1)
                        verified = false;
        }
        stored = 0;
        if (bpf_map_lookup_elem(config_fd, &zero, &stored) != 0 ||
            stored != (uint32_t)count)
                verified = false;
        printf("{\"xdp_pass_rules\":true,\"port\":\"%s\",\"count\":%d,"
               "\"rules\":[", port, count);
        for (int i = 0; i < count; i++)
                printf("%s\"%s:%u\"", i ? "," : "",
                       rules[i].proto == AFXDP_PASS_PROTO_TCP ? "tcp" : "udp",
                       rules[i].port);
        printf("],\"readback_verified\":%s}\n", verified ? "true" : "false");
        fflush(stdout);
        return verified ? 0 : -EIO;
}

/****************************************************************************
 *
 *                     PUBLIC API IMPLEMENTATION
 *
 ****************************************************************************/

/*
 * afxdp_init() — Full initialization sequence.
 */
int
afxdp_init(struct afxdp_manager_ctx *ctx, int argc, char **argv) {
        struct rlimit rlim = { AFXDP_RLIMIT_MEMLOCK, AFXDP_RLIMIT_MEMLOCK };
        char errmsg[1024];
        int err;

        /* Store global pointer for signal handler */
        g_ctx = ctx;
        ctx->global_exit = false;
        ctx->xsk_map_fd = -1;
        ctx->xsk_map_fd_dpdk = -1;
        (void)libbpf_set_print(afxdp_libbpf_print);

        AFXDP_LOG_INFO("========================================");
        AFXDP_LOG_INFO("  openNetVM AF_XDP Manager Initializing");
        AFXDP_LOG_INFO("========================================");

        /* ---- Step 1: Parse command-line arguments ---- */
        afxdp_parse_args(&ctx->cfg, argc, argv);
        err = afxdp_configure_core_plan(ctx);
        if (err) {
                AFXDP_LOG_ERR("invalid worker-core plan (err=%d)", err);
                return err;
        }
        afxdp_print_build_info(ctx);

        /* ---- Step 2: Pre-flight safety checks ---- */
        if (!ctx->cfg.bench_onvm_only) {
                err = afxdp_preflight_checks(&ctx->cfg);
                if (err) {
                        AFXDP_LOG_ERR("Port 0 pre-flight checks failed — aborting "
                                      "before loading eBPF program into kernel");
                        return err;
                }
        }
        if (ctx->cfg.combined_mode) {
                struct afxdp_config port1_cfg = ctx->cfg;
                strncpy(port1_cfg.ifname, ctx->cfg.dpdk_ifname,
                        sizeof(port1_cfg.ifname) - 1);
                port1_cfg.ifname[sizeof(port1_cfg.ifname) - 1] = '\0';
                port1_cfg.ifindex = ctx->cfg.dpdk_ifindex;
                err = afxdp_preflight_checks(&port1_cfg);
                if (err) {
                        AFXDP_LOG_ERR("Port 1 pre-flight checks failed");
                        return err;
                }
        }

        /* ---- Step 3: Raise RLIMIT_MEMLOCK ---- */
        if (setrlimit(RLIMIT_MEMLOCK, &rlim)) {
                AFXDP_LOG_ERR("setrlimit(RLIMIT_MEMLOCK) failed: %s",
                              strerror(errno));
                return -errno;
        }

        /* ---- Step 4: Install signal handlers ---- */
        signal(SIGINT, afxdp_signal_handler);
        signal(SIGTERM, afxdp_signal_handler);

        /* ---- Step 5: Load and attach the Port 0 XDP program ---- */
        if (!ctx->cfg.bench_onvm_only) {
                AFXDP_LOG_INFO("Loading XDP program: %s (section: %s)",
                               ctx->cfg.xdp_obj_file, ctx->cfg.xdp_prog_name);

                DECLARE_LIBXDP_OPTS(xdp_program_opts, xdp_opts,
                        .open_filename = ctx->cfg.xdp_obj_file,
                        .prog_name = ctx->cfg.xdp_prog_name,
                );

                ctx->xdp_prog = xdp_program__create(&xdp_opts);
                err = libxdp_get_error(ctx->xdp_prog);
                if (err) {
                        libxdp_strerror(err, errmsg, sizeof(errmsg));
                        AFXDP_LOG_ERR("Failed to load XDP program: %s", errmsg);
                        ctx->xdp_prog = NULL;
                        return -err;
                }

                err = xdp_program__attach(ctx->xdp_prog, ctx->cfg.ifindex,
                                          ctx->cfg.attach_mode, 0);
                if (err) {
                        libxdp_strerror(err, errmsg, sizeof(errmsg));
                        AFXDP_LOG_ERR("Failed to attach XDP program to %s: %s",
                                      ctx->cfg.ifname, errmsg);
                        return err;
                }
                AFXDP_LOG_INFO("XDP program attached to %s", ctx->cfg.ifname);

                /* Find the xsks_map in the loaded BPF object */
                {
                        struct bpf_map *map;
                        map = bpf_object__find_map_by_name(
                                xdp_program__bpf_obj(ctx->xdp_prog), "xsks_map");
                        if (!map) {
                                AFXDP_LOG_ERR("Cannot find xsks_map in BPF object");
                                return -ENOENT;
                        }
                        ctx->xsk_map_fd = bpf_map__fd(map);
                        if (ctx->xsk_map_fd < 0) {
                                AFXDP_LOG_ERR("Cannot find xsks_map in BPF object: %s",
                                              strerror(errno));
                                return -ENOENT;
                        }
                        AFXDP_LOG_INFO("Found xsks_map (fd=%d)", ctx->xsk_map_fd);
                }
                err = afxdp_install_pass_rules(ctx->xdp_prog, "port0");
                if (err)
                        return err;
        }

        /* ---- Step 6: Adopt pre-allocated UMEM buffer or allocate now ---- */
        ctx->packet_buffer_size = (uint64_t)AFXDP_NUM_FRAMES * AFXDP_FRAME_SIZE;
        if (ctx->umem_in_memzone) {
                const struct rte_memzone *mz = rte_memzone_reserve_aligned(
                        AFXDP_UMEM_MEMZONE_NAME, AFXDP_UMEM_HUGEPAGE_ALIGNED,
                        ctx->umem_numa_node, RTE_MEMZONE_2MB,
                        AFXDP_HUGEPAGE_SIZE);
                if (!mz) {
                        AFXDP_LOG_ERR("UMEM memzone (%llu KB on NUMA %d) failed: %s",
                                      AFXDP_UMEM_HUGEPAGE_ALIGNED / 1024,
                                      ctx->umem_numa_node,
                                      rte_strerror(rte_errno));
                        return -ENOMEM;
                }
                ctx->umem_memzone = mz;
                ctx->packet_buffer = mz->addr;
                ctx->packet_buffer_size_aligned = mz->len;
                ctx->use_hugepages = true;
                memset(ctx->packet_buffer, 0, ctx->packet_buffer_size);
                AFXDP_LOG_INFO("UMEM is DPDK memzone '%s' at %p (%zu KB, NUMA %d, "
                               "%lu KB pages)", AFXDP_UMEM_MEMZONE_NAME, mz->addr,
                               mz->len / 1024, mz->socket_id,
                               (unsigned long)mz->hugepage_sz / 1024);
        } else if (ctx->packet_buffer) {
                /*
                 * Buffer was claimed before rte_eal_init() to partition the
                 * hugepage pool.  Reuse it and apply NUMA binding now that
                 * the interface name is known from argument parsing.
                 */
                if (ctx->use_hugepages) {
                        const char *umem_if = ctx->cfg.bench_onvm_only
                                ? ctx->cfg.dpdk_ifname : ctx->cfg.ifname;
                        int numa_node = afxdp_get_nic_numa_node(umem_if);
                        if (numa_node >= 0 &&
                            afxdp_bind_numa(ctx->packet_buffer,
                                           ctx->packet_buffer_size_aligned,
                                           numa_node) != 0) {
                                AFXDP_LOG_ERR("failed to bind UMEM to required "
                                              "NUMA node %d", numa_node);
                                return -EXDEV;
                        }
                }
                AFXDP_LOG_INFO("Reusing pre-allocated UMEM buffer (%s, %lu KB)",
                               ctx->use_hugepages ? "hugepages" : "normal pages",
                               ctx->packet_buffer_size_aligned / 1024);
        } else {
                /*
                 * No pre-allocation (AF_XDP-only binary without DPDK EAL).
                 * Allocate now with hugepages + NUMA binding.
                 */
                const char *umem_if = ctx->cfg.bench_onvm_only
                        ? ctx->cfg.dpdk_ifname : ctx->cfg.ifname;
                if (afxdp_alloc_hugepage_buffer(ctx, umem_if) != 0) {
                        AFXDP_LOG_ERR("UMEM buffer allocation failed");
                        return -ENOMEM;
                }
                AFXDP_LOG_INFO("UMEM buffer allocated: %s, %lu KB",
                               ctx->use_hugepages
                                   ? "hugepages (MAP_HUGETLB)"
                                   : "normal pages (fallback)",
                               ctx->packet_buffer_size_aligned / 1024);
        }

        /* ---- Step 7: Configure UMEM ---- */
        ctx->umem = afxdp_configure_umem(ctx->packet_buffer,
                                         ctx->packet_buffer_size);
        if (!ctx->umem) {
                AFXDP_LOG_ERR("UMEM configuration failed");
                /* Buffer freed by caller via afxdp_cleanup(ctx, true) */
                return -ENOMEM;
        }

        /* ---- Step 8: Create AF_XDP Socket 0 (Port 0) when active ---- */
        if (!ctx->cfg.bench_onvm_only) {
                /*
                 * In combined mode, Socket 0 only gets Slice A frames.
                 * In standalone mode, Socket 0 gets ALL frames.
                 */
                uint32_t s0_start, s0_frames;
                if (ctx->cfg.combined_mode) {
                        s0_start  = AFXDP_SLICE_A_START;
                        s0_frames = AFXDP_SLICE_A_FRAMES;
                        AFXDP_LOG_INFO("Combined mode: Socket 0 → Slice A "
                                       "(frames %u..%u)",
                                       s0_start, s0_start + s0_frames - 1);
                } else {
                        s0_start  = 0;
                        s0_frames = AFXDP_NUM_FRAMES;
                }
                ctx->xsk_socket = afxdp_configure_socket(
                        ctx, ctx->cfg.ifname, ctx->xsk_map_fd,
                        s0_start, s0_frames, false, false);
                if (!ctx->xsk_socket) {
                        AFXDP_LOG_ERR("AF_XDP socket creation failed (Port 0)");
                        xsk_umem__delete(ctx->umem->umem);
                        free(ctx->umem);
                        ctx->umem = NULL;
                        return -ENODEV;
                }
        }

        /* ---- Step 9: Print hugepage status report ---- */
        afxdp_print_hugepage_status(ctx);

        /* ---- Step 9b: Combined Mode — Load XDP + create Socket 1 on Port 1 ---- */
        if (ctx->cfg.combined_mode) {
                AFXDP_LOG_INFO("--- Combined Mode: Initializing Port 1 ---");

                /* Load XDP program on Port 1 */
                AFXDP_LOG_INFO("Loading XDP program on Port 1: %s",
                               ctx->cfg.dpdk_ifname);
                DECLARE_LIBXDP_OPTS(xdp_program_opts, xdp_opts_dpdk,
                        .open_filename = ctx->cfg.xdp_obj_file,
                        .prog_name = ctx->cfg.xdp_prog_name,
                );
                ctx->xdp_prog_dpdk = xdp_program__create(&xdp_opts_dpdk);
                err = libxdp_get_error(ctx->xdp_prog_dpdk);
                if (err) {
                        libxdp_strerror(err, errmsg, sizeof(errmsg));
                        AFXDP_LOG_ERR("Failed to load XDP program for Port 1: %s",
                                      errmsg);
                        ctx->xdp_prog_dpdk = NULL;
                        return -err;
                }
                err = xdp_program__attach(ctx->xdp_prog_dpdk,
                                          ctx->cfg.dpdk_ifindex,
                                          ctx->cfg.attach_mode, 0);
                if (err) {
                        libxdp_strerror(err, errmsg, sizeof(errmsg));
                        AFXDP_LOG_ERR("Failed to attach XDP to Port 1 (%s): %s",
                                      ctx->cfg.dpdk_ifname, errmsg);
                        return err;
                }
                AFXDP_LOG_INFO("XDP program attached to Port 1: %s",
                               ctx->cfg.dpdk_ifname);

                /* Find xsks_map for Port 1 */
                {
                        struct bpf_map *map_dpdk;
                        map_dpdk = bpf_object__find_map_by_name(
                                xdp_program__bpf_obj(ctx->xdp_prog_dpdk),
                                "xsks_map");
                        if (!map_dpdk) {
                                AFXDP_LOG_ERR("Cannot find xsks_map for Port 1");
                                return -ENOENT;
                        }
                        ctx->xsk_map_fd_dpdk = bpf_map__fd(map_dpdk);
                        if (ctx->xsk_map_fd_dpdk < 0) {
                                AFXDP_LOG_ERR("Cannot find xsks_map for Port 1");
                                return -ENOENT;
                        }
                        AFXDP_LOG_INFO("Found xsks_map for Port 1 (fd=%d)",
                                       ctx->xsk_map_fd_dpdk);
                }
                err = afxdp_install_pass_rules(ctx->xdp_prog_dpdk, "port1");
                if (err)
                        return err;

                /* Create AF_XDP Socket 1 with Slice B frames */
                AFXDP_LOG_INFO("Combined mode: Socket 1 → Slice B "
                               "(frames %u..%u)",
                               AFXDP_SLICE_B_START,
                               AFXDP_SLICE_B_START + AFXDP_SLICE_B_FRAMES - 1);
                ctx->xsk_socket_dpdk = afxdp_configure_socket(
                        ctx, ctx->cfg.dpdk_ifname, ctx->xsk_map_fd_dpdk,
                        AFXDP_SLICE_B_START, AFXDP_SLICE_B_FRAMES, true,
                        !ctx->cfg.bench_onvm_only);
                if (!ctx->xsk_socket_dpdk) {
                        AFXDP_LOG_ERR("AF_XDP socket creation failed (Port 1)");
                        return -ENODEV;
                }
                if (ctx->xsk_socket) {
                        /* Frames cross sockets in zero-copy mode; each side
                         * routes foreign frames to their home slice. */
                        ctx->xsk_socket->peer = ctx->xsk_socket_dpdk;
                        ctx->xsk_socket_dpdk->peer = ctx->xsk_socket;
                }
                AFXDP_LOG_INFO("--- Port 1 Initialization Complete ---");
        }

        /* Initialize the native chain only when Port 0 is active. */
        if (!ctx->cfg.bench_onvm_only && afxdp_simple_forward_register() != 0) {
                AFXDP_LOG_ERR("failed to register native simple_forward");
                return -EINVAL;
        }
        if (!ctx->cfg.bench_onvm_only &&
            afxdp_flow_monitor_register(ctx->xsk_socket->umem->buffer) != 0) {
                AFXDP_LOG_ERR("failed to register native flow_monitor");
                return -EINVAL;
        }
        if (!ctx->cfg.bench_onvm_only) {
                const char *spec = ctx->cfg.use_real_nfs
                        ? ctx->cfg.nf_chain_spec : "simple_forward";
                int chain_err = afxdp_chain_init_from_spec(
                        ctx, spec, &ctx->chain, ctx->xsk_socket,
                        "Port 0 (AF_XDP)");
                if (chain_err) {
                        AFXDP_LOG_ERR(
                                "NF chain initialization failed (err=%d)",
                                chain_err);
                        return chain_err;
                }
        }
        /* Model test T1; returns at once when AFXDP_NF_SPIN_NS is unset. */
        err = afxdp_configure_nf_spin(ctx);
        if (err)
                return err;

        /* Port 1 uses the standard external ONVM registry, initialized after
         * the packet mempool is created by combined_dpdk_init(). */

        /* Worker threads are launched in afxdp_run(). */

        AFXDP_LOG_INFO("========================================");
        if (ctx->cfg.bench_onvm_only)
                AFXDP_LOG_INFO("  ONVM-only compatibility Init Complete");
        else if (ctx->cfg.combined_mode)
                AFXDP_LOG_INFO("  Combined DPDK+AF_XDP Init Complete");
        else
                AFXDP_LOG_INFO("  AF_XDP Manager Initialization Complete");
        AFXDP_LOG_INFO("========================================");

        return 0;
}

/*
 * afxdp_run() — Launch worker threads, wait for them to finish.
 */
int
afxdp_run(struct afxdp_manager_ctx *ctx) {
        pthread_t rx_threads[AFXDP_NUM_RX_THREADS];
        pthread_t tx_threads[AFXDP_NUM_TX_THREADS];
        pthread_t mgr_threads[AFXDP_NUM_MGR_AUX_THREADS];
        pthread_t wakeup_threads[AFXDP_NUM_WAKEUP_THREADS > 0
                                 ? AFXDP_NUM_WAKEUP_THREADS : 1];
        int i, err;
        int run_error = 0;
        unsigned rx_started = 0;
        unsigned tx_started = 0;
        unsigned nf_started = 0;
        unsigned mgr_started = 0;
        unsigned wakeup_started = 0;
        unsigned port1_rx_started = 0;
        unsigned port1_tx_started = 0;
        bool endpoint_direct = ctx->chain &&
                               ctx->chain->chain_length == 1;

        /* One native worker thread per NF in a multi-NF chain. */
        uint16_t num_nf_threads = 0;
        pthread_t nf_threads[AFXDP_MAX_NFS];

        AFXDP_LOG_INFO("Launching worker threads: "
                       "RX=%d  native-TX=%d  native-NF=%d  Mgr=%d  Wakeup=%d",
                       ctx->cfg.bench_onvm_only ? 0 : AFXDP_NUM_RX_THREADS,
                       ctx->cfg.bench_onvm_only || endpoint_direct
                               ? 0 : AFXDP_NUM_TX_THREADS,
                       ctx->cfg.bench_onvm_only || endpoint_direct
                               ? 0 : (ctx->chain ? ctx->chain->chain_length : 0),
                       AFXDP_NUM_MGR_AUX_THREADS, AFXDP_NUM_WAKEUP_THREADS);
        if (endpoint_direct)
                AFXDP_LOG_INFO("Native endpoint-direct zero-copy path active; "
                               "rte_ring packet transport is disabled because "
                               "there is no NF-to-NF boundary");

        /* Profiling build only: attach the ingress counters to the sockets
         * before any worker touches a ring. */
        AFXDP_INGRESS_START(ctx);

        /* ---- RX threads ---- */
        for (i = 0; !ctx->cfg.bench_onvm_only &&
                    i < AFXDP_NUM_RX_THREADS; i++) {
                err = pthread_create(&rx_threads[i], NULL,
                                     afxdp_rx_thread_main, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create RX thread %d: %s",
                                      i, strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                        break;
                }
                rx_started++;
        }

        /* ---- TX threads (RTE backend only) ---- */
        for (i = 0; !ctx->cfg.bench_onvm_only && !endpoint_direct &&
                    !ctx->global_exit && i < AFXDP_NUM_TX_THREADS; i++) {
                err = pthread_create(&tx_threads[i], NULL,
                                     afxdp_tx_thread_main, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create TX thread %d: %s",
                                      i, strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                        break;
                }
                tx_started++;
        }

        /* Multi-NF native chains dedicate one worker to each NF. */
        if (!ctx->cfg.bench_onvm_only && !endpoint_direct && ctx->chain) {
                num_nf_threads = ctx->chain->chain_length;
                AFXDP_LOG_INFO("Launching %u native NF threads",
                               num_nf_threads);
                for (i = 0; !ctx->global_exit && i < num_nf_threads; i++) {
                        struct afxdp_native_nf_arg *arg =
                                malloc(sizeof(*arg));
                        if (!arg) {
                                AFXDP_LOG_ERR(
                                        "Failed to allocate native NF thread argument");
                                ctx->global_exit = true;
                                run_error = -ENOMEM;
                                break;
                        }
                        arg->ctx = ctx;
                        arg->nf_idx = i;
                        err = pthread_create(
                                &nf_threads[i], NULL,
                                afxdp_nf_spin_cycles &&
                                        i == afxdp_nf_spin_index
                                        ? afxdp_native_nf_thread_spin
                                        : afxdp_native_nf_thread,
                                arg);
                        if (err) {
                                AFXDP_LOG_ERR(
                                        "Failed to create native NF thread %d: %s",
                                        i, strerror(err));
                                free(arg);
                                ctx->global_exit = true;
                                run_error = -err;
                                break;
                        }
                        nf_started++;
                }
        }

#ifdef USE_COMBINED
        /* Port 1 uses supervised, unmodified ONVM secondary processes. */
        pthread_t dpdk_tx_tid;
        bool dpdk_tx_launched = false;

        if (ctx->cfg.combined_mode && !ctx->global_exit) {
                err = pthread_create(&ctx->dpdk_rx_thread, NULL,
                                     combined_dpdk_rx_thread, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create Port 1 RX thread: %s",
                                      strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                } else {
                        ctx->dpdk_rx_thread_started = true;
                        port1_rx_started = 1;
                }
        }

        if (ctx->cfg.combined_mode && !ctx->global_exit &&
            ctx->onvm_control) {
                err = pthread_create(&dpdk_tx_tid, NULL,
                                      combined_dpdk_tx_thread, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create Port 1 TX thread: %s",
                                      strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                } else {
                        dpdk_tx_launched = true;
                        port1_tx_started = 1;
                }
        }
#endif /* USE_COMBINED */

        /* ---- Mgr threads ---- */
        for (i = 0; !ctx->global_exit && i < AFXDP_NUM_MGR_AUX_THREADS; i++) {
                err = pthread_create(&mgr_threads[i], NULL,
                                     afxdp_mgr_thread_main, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create mgr thread %d: %s",
                                      i, strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                        break;
                }
                mgr_started++;
        }

        /* Profiling build only: the ingress sampler, on the manager core
         * (not started if a worker failed to launch). */
        AFXDP_INGRESS_LAUNCH(ctx);

        /* ---- Wakeup threads ---- */
        for (i = 0; !ctx->global_exit && i < AFXDP_NUM_WAKEUP_THREADS; i++) {
                err = pthread_create(&wakeup_threads[i], NULL,
                                     afxdp_wakeup_thread_main, ctx);
                if (err) {
                        AFXDP_LOG_ERR("Failed to create wakeup thread %d: %s",
                                      i, strerror(err));
                        ctx->global_exit = true;
                        run_error = -err;
                        break;
                }
                wakeup_started++;
        }

        if (ctx->cfg.bench_onvm_only) {
                bool active = ctx->cfg.combined_mode &&
                        !ctx->xsk_socket && !ctx->chain &&
                        ctx->xsk_socket_dpdk && ctx->dpdk_mempool &&
                        ctx->onvm_control && !ctx->crosschain &&
                        rx_started == 0 && tx_started == 0 && nf_started == 0 &&
                        port1_rx_started == 1 && port1_tx_started == 1;
                printf("{\"onvm_only_audit\":true,\"phase\":\"workers-started\","
                       "\"passed\":%s,\"port0_enabled\":false,"
                       "\"port0_workload_counters_present\":false,"
                       "\"native_rx_workers\":%u,\"native_tx_workers\":%u,"
                       "\"native_nf_instances\":%u,"
                       "\"native_worker_cpu_ns\":0,"
                       "\"port1_enabled\":true,"
                       "\"port1_rx_workers\":%u,\"port1_tx_workers\":%u,"
                       "\"onvm_control_initialized\":true,"
                       "\"onvm_nf_processes\":%u}\n",
                       active ? "true" : "false", rx_started, tx_started,
                       nf_started, port1_rx_started, port1_tx_started,
                       ctx->cfg.onvm_chain_length);
                fflush(stdout);
                if (!active) {
                        ctx->global_exit = true;
                        run_error = -EPERM;
                }
        }

        if (ctx->cfg.bench_native_only) {
                bool inactive = !ctx->cfg.combined_mode &&
                        !ctx->xsk_socket_dpdk && !ctx->dpdk_mempool &&
                        !ctx->onvm_control && !ctx->crosschain &&
                        port1_rx_started == 0 && port1_tx_started == 0;
                printf("{\"native_only_audit\":true,\"phase\":\"workers-started\","
                       "\"passed\":%s,\"port1_enabled\":false,"
                       "\"port1_workload_counters_present\":false,"
                       "\"port1_rx_workers\":%u,\"port1_tx_workers\":%u,"
                       "\"port1_rx_worker_cpu_ns\":0,"
                       "\"port1_tx_worker_cpu_ns\":0,"
                       "\"onvm_control_initialized\":false,"
                       "\"onvm_nf_processes\":0,\"native_nf_instances\":%u,"
                       "\"native_rx_workers\":%u,\"native_tx_workers\":%u}\n",
                       inactive ? "true" : "false", port1_rx_started,
                       port1_tx_started,
                       ctx->chain ? ctx->chain->chain_length : 0,
                       rx_started, tx_started);
                fflush(stdout);
                if (!inactive) {
                        ctx->global_exit = true;
                        run_error = -EPERM;
                }
        }

        /* ---- Join all ---- */
        for (i = 0; i < (int)rx_started; i++)
                pthread_join(rx_threads[i], NULL);
        for (i = 0; i < (int)tx_started; i++)
                pthread_join(tx_threads[i], NULL);
        for (i = 0; i < (int)nf_started; i++)
                pthread_join(nf_threads[i], NULL);

#ifdef USE_COMBINED
        /* Join Port 1 threads */
        if (ctx->dpdk_rx_thread_started) {
                pthread_join(ctx->dpdk_rx_thread, NULL);
                ctx->dpdk_rx_thread_started = false;
        }
        if (dpdk_tx_launched)
                pthread_join(dpdk_tx_tid, NULL);
#endif

        for (i = 0; i < (int)mgr_started; i++)
                pthread_join(mgr_threads[i], NULL);
        for (i = 0; i < (int)wakeup_started; i++)
                pthread_join(wakeup_threads[i], NULL);

        /* Profiling build only: join the sampler, write the run summary. */
        AFXDP_INGRESS_STOP(ctx);

        AFXDP_LOG_INFO("All worker threads exited");
        return run_error;
}

/*
 * afxdp_cleanup() — Release AF_XDP resources.
 *
 * When final_cleanup is false (mode switch), only XSK, UMEM registration,
 * and XDP program are torn down; the hugepage buffer stays mapped.
 * When final_cleanup is true (process exit), the buffer is also released.
 */
/*
 * Zero-copy conservation audit at shutdown, after workers are joined and the
 * IPC, ONVM NF and native rings are drained. Every UMEM frame must then be
 * either free in its pool, posted to the kernel and not yet returned on RX
 * (bootstrap minus fill_refill_debt), or submitted for TX and not completed.
 * Anything else was lost: a bug, or frames an ONVM NF held privately when it
 * died that the owner-tag sweep could not return (it runs only when every
 * other NF parks; see park_other_nfs in onvm_combined_control.c). A clean run
 * must report 0.
 */
static void
afxdp_zero_copy_frame_audit(struct afxdp_manager_ctx *ctx) {
        struct afxdp_socket_info *sock[2] = { ctx->xsk_socket,
                                              ctx->xsk_socket_dpdk };
        uint64_t total = 0, free_frames = 0, kernel_fill = 0, tx_inflight = 0;
        uint64_t accounted;

        for (int wait = 0; wait < 200; wait++) {
                bool pending = false;
                for (int i = 0; i < 2; i++) {
                        if (!sock[i] || !sock[i]->frame_pool)
                                continue;
                        afxdp_complete_tx(sock[i]);
                        if (__atomic_load_n(&sock[i]->outstanding_tx,
                                            __ATOMIC_RELAXED))
                                pending = true;
                }
                if (!pending)
                        break;
                usleep(1000);
        }
        for (int i = 0; i < 2; i++) {
                if (!sock[i] || !sock[i]->frame_pool)
                        continue;
                total += sock[i]->slice_frame_count;
                free_frames += afxdp_frames_available(sock[i]);
                kernel_fill += AFXDP_FILL_RING_SIZE - sock[i]->fill_refill_debt;
                tx_inflight += __atomic_load_n(&sock[i]->outstanding_tx,
                                               __ATOMIC_RELAXED);
        }
        if (total == 0)
                return;
        accounted = free_frames + kernel_fill + tx_inflight;
        printf("{\"frame_audit\":true,\"frames\":%lu,\"free\":%lu,"
               "\"kernel_fill\":%lu,\"tx_inflight\":%lu,"
               "\"unaccounted\":%lu,\"overcounted\":%lu}\n",
               (unsigned long)total, (unsigned long)free_frames,
               (unsigned long)kernel_fill, (unsigned long)tx_inflight,
               (unsigned long)(total > accounted ? total - accounted : 0),
               (unsigned long)(accounted > total ? accounted - total : 0));
        if (accounted != total)
                AFXDP_LOG_WARN("zero-copy frame audit: %lu of %lu frames %s "
                               "(free %lu, kernel fill %lu, TX in flight %lu)",
                               (unsigned long)(total > accounted
                                               ? total - accounted
                                               : accounted - total),
                               (unsigned long)total,
                               total > accounted ? "unaccounted (lost)"
                                                 : "over-counted",
                               (unsigned long)free_frames,
                               (unsigned long)kernel_fill,
                               (unsigned long)tx_inflight);
        else
                AFXDP_LOG_INFO("zero-copy frame audit: all %lu frames accounted "
                               "for (free %lu, kernel fill %lu, TX in flight %lu)",
                               (unsigned long)total, (unsigned long)free_frames,
                               (unsigned long)kernel_fill,
                               (unsigned long)tx_inflight);
}

void
afxdp_cleanup(struct afxdp_manager_ctx *ctx, bool final_cleanup) {
        int err;
        char errmsg[1024];

        AFXDP_LOG_INFO("Cleaning up AF_XDP resources...");

        /* Worker threads are joined in afxdp_run(). */

#ifdef USE_COMBINED
        crosschain_ipc_cleanup(ctx);
        combined_onvm_control_cleanup(ctx);
#endif

        /* Tear down NF chains (prints final chain stats) */
        if (ctx->chain)
                afxdp_chain_teardown(&ctx->chain);

        /* Zero copy: every IPC ring, NF ring and native ring is drained by
         * now, so every frame must be accounted for. */
        afxdp_zero_copy_frame_audit(ctx);

        /* Profiling build only: per-thread demand counters (all joined). */
        AFXDP_DEMAND_EMIT(!ctx->cfg.xsk_poll_mode);

        /* Print final statistics */
        if (ctx->xsk_socket) {
                struct afxdp_stats_record stats;
                afxdp_stats_snapshot(&ctx->xsk_socket->stats, &stats);
                printf("\n--- Final Statistics: Port 0 (AF_XDP) ---\n");
                printf("RX: %lu packets, %lu bytes\n",
                       stats.rx_packets, stats.rx_bytes);
                printf("TX: %lu packets, %lu bytes\n",
                       stats.tx_packets, stats.tx_bytes);
        }
        if (ctx->xsk_socket_dpdk) {
                struct afxdp_stats_record stats;
                afxdp_stats_snapshot(&ctx->xsk_socket_dpdk->stats, &stats);
                printf("\n--- Final Statistics: Port 1 (ONVM over AF_XDP) ---\n");
                printf("RX: %lu packets, %lu bytes\n",
                       stats.rx_packets, stats.rx_bytes);
                printf("TX: %lu packets, %lu bytes\n",
                       stats.tx_packets, stats.tx_bytes);
        }

        /* ---- Combined Mode: Tear down Port 1 resources ---- */
        if (ctx->cfg.combined_mode) {
                uint32_t queue = (uint32_t)ctx->cfg.xsk_if_queue;
                if (ctx->xsk_map_fd_dpdk >= 0 &&
                    bpf_map_delete_elem(ctx->xsk_map_fd_dpdk, &queue) != 0 &&
                    errno != ENOENT)
                        AFXDP_LOG_WARN("failed to remove Port 1 XSKMAP entry: %s",
                                       strerror(errno));

                /* Delete Socket 1 */
                if (ctx->xsk_socket_dpdk) {
                        xsk_socket__delete(ctx->xsk_socket_dpdk->xsk);
                        if (ctx->dpdk_mempool == ctx->xsk_socket_dpdk->frame_pool)
                                ctx->dpdk_mempool = NULL;
                        afxdp_free_frame_allocator(ctx->xsk_socket_dpdk);
                        if (ctx->xsk_socket)
                                ctx->xsk_socket->peer = NULL;
#ifdef AFXDP_VALIDATION
                        free(ctx->xsk_socket_dpdk->frame_validation);
#endif
                        free(ctx->xsk_socket_dpdk);
                        ctx->xsk_socket_dpdk = NULL;
                }

                if (ctx->xdp_prog_dpdk) {
                        err = xdp_program__detach(ctx->xdp_prog_dpdk,
                                                  ctx->cfg.dpdk_ifindex,
                                                  ctx->cfg.attach_mode, 0);
                        if (err) {
                                libxdp_strerror(err, errmsg, sizeof(errmsg));
                                AFXDP_LOG_WARN("Failed to detach XDP from Port 1: %s",
                                               errmsg);
                        }
                        xdp_program__close(ctx->xdp_prog_dpdk);
                        ctx->xdp_prog_dpdk = NULL;
                }

                /* Free DPDK mempool */
                if (ctx->dpdk_mempool) {
                        rte_mempool_free(ctx->dpdk_mempool);
                        ctx->dpdk_mempool = NULL;
                }

                AFXDP_LOG_INFO("Port 1 cleanup complete");
        }

        if (ctx->xsk_map_fd >= 0) {
                uint32_t queue = (uint32_t)ctx->cfg.xsk_if_queue;
                if (bpf_map_delete_elem(ctx->xsk_map_fd, &queue) != 0 &&
                    errno != ENOENT)
                        AFXDP_LOG_WARN("failed to remove Port 0 XSKMAP entry: %s",
                                       strerror(errno));
        }

        if (ctx->xsk_socket) {
                xsk_socket__delete(ctx->xsk_socket->xsk);
                afxdp_free_frame_allocator(ctx->xsk_socket);
#ifdef AFXDP_VALIDATION
                free(ctx->xsk_socket->frame_validation);
#endif
                free(ctx->xsk_socket);
                ctx->xsk_socket = NULL;
        }

        if (ctx->xdp_prog) {
                err = xdp_program__detach(ctx->xdp_prog, ctx->cfg.ifindex,
                                          ctx->cfg.attach_mode, 0);
                if (err) {
                        libxdp_strerror(err, errmsg, sizeof(errmsg));
                        AFXDP_LOG_WARN("Failed to detach XDP program: %s", errmsg);
                }
                xdp_program__close(ctx->xdp_prog);
                ctx->xdp_prog = NULL;
        }

        /* Delete UMEM */
        if (ctx->umem) {
                xsk_umem__delete(ctx->umem->umem);
                free(ctx->umem);
                ctx->umem = NULL;
        }

        /* Release packet buffer only on final process exit.
         * In mode-switch scenarios the hugepage mapping is kept alive
         * so it can be re-used when AF_XDP mode restarts. */
        if (final_cleanup && ctx->umem_memzone) {
                /* The kernel unpinned the UMEM in xsk_umem__delete() above. */
                rte_memzone_free((const struct rte_memzone *)ctx->umem_memzone);
                ctx->umem_memzone = NULL;
                ctx->packet_buffer = NULL;
        }
        if (final_cleanup && ctx->packet_buffer) {
                if (ctx->use_hugepages)
                        munmap(ctx->packet_buffer,
                               ctx->packet_buffer_size_aligned);
                else
                        free(ctx->packet_buffer);
                ctx->packet_buffer = NULL;
        }

        AFXDP_LOG_INFO("Cleanup complete");
}
