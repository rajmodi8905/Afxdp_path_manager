#ifndef _ONVM_COMBINED_COPY_H_
#define _ONVM_COMBINED_COPY_H_

#include <errno.h>
#include <stdint.h>
#include <string.h>

#include <rte_mbuf.h>
#include <rte_memcpy.h>

#define COMBINED_MAX_PACKET_SIZE 1024U

static inline int
combined_copy_frame_to_mbuf(struct rte_mbuf *mbuf, const void *frame,
                            uint32_t length) {
        void *destination;

        if (!mbuf || !frame || length == 0)
                return -EINVAL;
        if (length > COMBINED_MAX_PACKET_SIZE)
                return -EMSGSIZE;
        destination = rte_pktmbuf_append(mbuf, (uint16_t)length);
        if (!destination)
                return -ENOSPC;
        rte_memcpy(destination, frame, length);
        return 0;
}

/* Return the validated, contiguous payload length or a negative errno.
 * Multi-segment input is deliberately linearized for ONVM compatibility. */
static inline int
combined_mbuf_payload_length(struct rte_mbuf *mbuf) {
        uint32_t length;

        if (!mbuf)
                return -EINVAL;
        length = rte_pktmbuf_pkt_len(mbuf);
        if (length == 0)
                return -EINVAL;
        if (length > COMBINED_MAX_PACKET_SIZE)
                return -EMSGSIZE;
        if (mbuf->nb_segs > 1 && rte_pktmbuf_linearize(mbuf) != 0)
                return -ENOSPC;
        if (rte_pktmbuf_data_len(mbuf) != length)
                return -EIO;
        return (int)length;
}

static inline int
combined_copy_mbuf_to_frame(struct rte_mbuf *mbuf, void *frame,
                            uint32_t capacity) {
        int length;

        if (!frame)
                return -EINVAL;
        length = combined_mbuf_payload_length(mbuf);
        if (length < 0)
                return length;
        if ((uint32_t)length > capacity)
                return -ENOSPC;
        rte_memcpy(frame, rte_pktmbuf_mtod(mbuf, const void *),
                   (size_t)length);
        return length;
}

#endif
