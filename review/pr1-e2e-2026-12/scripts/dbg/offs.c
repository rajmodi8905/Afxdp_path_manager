#include <stdio.h>
#include <stddef.h>
#include <rte_mempool.h>
int main(void) {
    printf("mem_list=%zu nb_mem_chunks=%zu populated_size=%zu size=%zu flags=%zu header_size=%zu elt_size=%zu trailer_size=%zu\n",
        offsetof(struct rte_mempool, mem_list), offsetof(struct rte_mempool, nb_mem_chunks),
        offsetof(struct rte_mempool, populated_size), offsetof(struct rte_mempool, size),
        offsetof(struct rte_mempool, flags), offsetof(struct rte_mempool, header_size),
        offsetof(struct rte_mempool, elt_size), offsetof(struct rte_mempool, trailer_size));
    printf("memhdr: next=%zu addr=%zu iova=%zu len=%zu\n", offsetof(struct rte_mempool_memhdr, next),
        offsetof(struct rte_mempool_memhdr, addr), offsetof(struct rte_mempool_memhdr, iova), offsetof(struct rte_mempool_memhdr, len));
    return 0;
}
