// SPDX-License-Identifier: BSD-3-Clause
#include <errno.h>
#include <linux/bpf.h>
#include <linux/if_link.h>
#include <net/if.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <bpf/bpf.h>
#include <bpf/libbpf.h>

extern int bpf_set_link_xdp_fd(int ifindex, int fd, uint32_t flags);
extern int bpf_get_link_xdp_id(int ifindex, uint32_t *prog_id, uint32_t flags);

enum counter_index {
    COUNTER_BENCHMARK_RX = 0,
    COUNTER_RECIRC_TRANSITIONS = 1,
    COUNTER_FINAL_PACKETS = 2,
    COUNTER_INVALID_STATE = 3,
    COUNTER_NON_BENCHMARK = 4,
    COUNTER_COUNT = 5,
};

static volatile sig_atomic_t stop;

static void
handle_signal(int signal_number)
{
    (void)signal_number;
    stop = 1;
}

static int
read_counter(int map_fd, uint32_t key, uint64_t *total)
{
    int cpu_count = libbpf_num_possible_cpus();
    uint64_t *values;

    if (cpu_count <= 0)
        return -1;
    values = calloc((size_t)cpu_count, sizeof(*values));
    if (!values)
        return -1;
    if (bpf_map_lookup_elem(map_fd, &key, values) != 0) {
        free(values);
        return -1;
    }
    *total = 0;
    for (int cpu = 0; cpu < cpu_count; cpu++)
        *total += values[cpu];
    free(values);
    return 0;
}

static int
write_stats(const char *path, int map_fd, const char *interface,
            uint32_t program_id)
{
    uint64_t values[COUNTER_COUNT] = {};
    FILE *stream;

    for (uint32_t key = 0; key < COUNTER_COUNT; key++) {
        if (read_counter(map_fd, key, &values[key]) != 0)
            return -1;
    }
    stream = fopen(path, "w");
    if (!stream)
        return -1;
    fprintf(stream,
            "{\n"
            "  \"interface\": \"%s\",\n"
            "  \"program_id\": %u,\n"
            "  \"benchmark_rx\": %llu,\n"
            "  \"recirculation_transitions\": %llu,\n"
            "  \"final_packets\": %llu,\n"
            "  \"invalid_state\": %llu,\n"
            "  \"non_benchmark_packets\": %llu\n"
            "}\n",
            interface, program_id,
            (unsigned long long)values[COUNTER_BENCHMARK_RX],
            (unsigned long long)values[COUNTER_RECIRC_TRANSITIONS],
            (unsigned long long)values[COUNTER_FINAL_PACKETS],
            (unsigned long long)values[COUNTER_INVALID_STATE],
            (unsigned long long)values[COUNTER_NON_BENCHMARK]);
    return fclose(stream);
}

static void
usage(const char *program)
{
    fprintf(stderr,
            "usage: %s --interface IFACE --object FILE --stats FILE "
            "[--duration SEC]\n",
            program);
}

int
main(int argc, char **argv)
{
    const char *interface = NULL;
    const char *object_path = NULL;
    const char *stats_path = NULL;
    unsigned int duration = 60;
    uint32_t existing_id = 0;
    uint32_t own_id = 0;
    uint32_t current_id = 0;
    const uint32_t flags = XDP_FLAGS_DRV_MODE | XDP_FLAGS_UPDATE_IF_NOEXIST;
    struct bpf_object *object = NULL;
    struct bpf_program *program;
    struct bpf_map *stats_map;
    struct bpf_prog_info info = {};
    uint32_t info_length = sizeof(info);
    int ifindex = 0;
    int program_fd;
    int stats_fd;
    int result = EXIT_FAILURE;
    bool attached = false;

    for (int index = 1; index < argc; index++) {
        if (strcmp(argv[index], "--interface") == 0 && index + 1 < argc)
            interface = argv[++index];
        else if (strcmp(argv[index], "--object") == 0 && index + 1 < argc)
            object_path = argv[++index];
        else if (strcmp(argv[index], "--stats") == 0 && index + 1 < argc)
            stats_path = argv[++index];
        else if (strcmp(argv[index], "--duration") == 0 && index + 1 < argc) {
            char *end = NULL;
            unsigned long parsed = strtoul(argv[++index], &end, 10);

            if (!end || *end != '\0' || parsed == 0 || parsed > UINT32_MAX) {
                usage(argv[0]);
                return EXIT_FAILURE;
            }
            duration = (unsigned int)parsed;
        } else {
            usage(argv[0]);
            return EXIT_FAILURE;
        }
    }
    if (!interface || !object_path || !stats_path) {
        usage(argv[0]);
        return EXIT_FAILURE;
    }
    ifindex = (int)if_nametoindex(interface);
    if (ifindex == 0) {
        fprintf(stderr, "unknown interface %s\n", interface);
        goto cleanup;
    }
    if (bpf_get_link_xdp_id(ifindex, &existing_id, XDP_FLAGS_DRV_MODE) != 0) {
        fprintf(stderr, "cannot query XDP state on %s: %s\n",
                interface, strerror(errno));
        goto cleanup;
    }
    if (existing_id != 0) {
        fprintf(stderr, "refusing to replace XDP program %u on %s\n",
                existing_id, interface);
        goto cleanup;
    }
    object = bpf_object__open_file(object_path, NULL);
    if (libbpf_get_error(object)) {
        object = NULL;
        fprintf(stderr, "cannot open BPF object %s\n", object_path);
        goto cleanup;
    }
    program = bpf_object__find_program_by_name(
            object, "kni_recirculation_reflector");
    stats_map = bpf_object__find_map_by_name(object, "counters");
    if (!program || !stats_map || bpf_object__load(object) != 0) {
        fprintf(stderr, "cannot load reflector BPF object: %s\n",
                strerror(errno));
        goto cleanup;
    }
    program_fd = bpf_program__fd(program);
    stats_fd = bpf_map__fd(stats_map);
    if (program_fd < 0 || stats_fd < 0)
        goto cleanup;
    if (bpf_set_link_xdp_fd(ifindex, program_fd, flags) != 0) {
        fprintf(stderr, "native XDP reflector attach failed on %s: %s\n",
                interface, strerror(errno));
        goto cleanup;
    }
    attached = true;
    if (bpf_obj_get_info_by_fd(program_fd, &info, &info_length) != 0)
        goto cleanup;
    own_id = info.id;
    printf("REFLECTOR_READY interface=%s program_id=%u\n",
           interface, own_id);
    fflush(stdout);

    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);
    for (unsigned int second = 0; second < duration && !stop; second++)
        sleep(1);
    if (write_stats(stats_path, stats_fd, interface, own_id) != 0) {
        fprintf(stderr, "cannot write reflector stats: %s\n", strerror(errno));
        goto cleanup;
    }
    result = EXIT_SUCCESS;

cleanup:
    if (attached) {
        if (bpf_get_link_xdp_id(ifindex, &current_id, XDP_FLAGS_DRV_MODE) == 0 &&
            current_id == own_id) {
            if (bpf_set_link_xdp_fd(ifindex, -1, XDP_FLAGS_DRV_MODE) != 0)
                result = EXIT_FAILURE;
        } else {
            fprintf(stderr, "XDP ownership changed; refusing detach\n");
            result = EXIT_FAILURE;
        }
    }
    bpf_object__close(object);
    return result;
}
