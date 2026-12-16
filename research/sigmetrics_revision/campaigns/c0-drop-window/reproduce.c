/* Exercise the production drop helper with a deterministic allocator boundary. */
#include <assert.h>
#include <signal.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

#include "onvm_pkt_common.h"

struct shared_frame {
        struct rte_mbuf mbuf;
        unsigned returned;
};

static struct shared_frame *frame;
static int stop_before_return;

static void test_free(struct rte_mbuf *mbuf);
#define rte_pktmbuf_free test_free
#include "onvm_pkt_common.c"
#undef rte_pktmbuf_free

static void
test_free(struct rte_mbuf *mbuf) {
        assert(mbuf == &frame->mbuf);
        if (stop_before_return)
                assert(raise(SIGSTOP) == 0);
        frame->returned++;
}

static void
run_case(const char *name, int stop_before_drop, int stop_in_free,
          uint8_t expected_owner, unsigned expected_returns) {
        int status;
        pid_t child;

        onvm_get_pkt_meta(&frame->mbuf)->owner = 7;
        frame->returned = 0;
        child = fork();
        assert(child >= 0);
        if (child == 0) {
                stop_before_return = stop_in_free;
                if (stop_before_drop)
                        assert(raise(SIGSTOP) == 0);
                assert(onvm_pkt_drop(&frame->mbuf) == 1);
                _exit(0);
        }
        if (stop_before_drop || stop_in_free) {
                assert(waitpid(child, &status, WUNTRACED) == child);
                assert(WIFSTOPPED(status) && WSTOPSIG(status) == SIGSTOP);
                assert(kill(child, SIGKILL) == 0);
                assert(waitpid(child, &status, 0) == child);
                assert(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
        } else {
                assert(waitpid(child, &status, 0) == child);
                assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
        }
        assert(onvm_get_pkt_meta(&frame->mbuf)->owner == expected_owner);
        assert(frame->returned == expected_returns);
        printf("%s,owner=%u,returns=%u\n", name, (unsigned)expected_owner, frame->returned);
}

int
main(void) {
        frame = mmap(NULL, sizeof(*frame), PROT_READ | PROT_WRITE,
                     MAP_SHARED | MAP_ANONYMOUS, -1, 0);
        assert(frame != MAP_FAILED);
        run_case("before_drop_sigkill", 1, 0, 7, 0);
        run_case("after_tag_clear_before_return_sigkill", 0, 1, 0, 0);
        run_case("completed_drop", 0, 0, 0, 1);
        assert(munmap(frame, sizeof(*frame)) == 0);
        return 0;
}
