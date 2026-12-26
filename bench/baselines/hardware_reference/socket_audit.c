/* SPDX-License-Identifier: BSD-3-Clause */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <linux/if_xdp.h>
#include <net/if.h>
#include <stdio.h>
#include <sys/socket.h>

/* Record the actual socket mode once at bind time, outside the traffic loop. */
int bind(int fd, const struct sockaddr *address, socklen_t length) {
        int (*real_bind)(int, const struct sockaddr *, socklen_t) = dlsym(RTLD_NEXT, "bind");
        if (!real_bind) {
                errno = ENOSYS;
                return -1;
        }
        int rc = real_bind(fd, address, length);
        int saved_errno = errno;
        if (rc == 0 && address && length >= sizeof(struct sockaddr_xdp) && address->sa_family == AF_XDP) {
                const struct sockaddr_xdp *xdp = (const struct sockaddr_xdp *)address;
                struct xdp_options options = {0};
                socklen_t size = sizeof(options);
                char iface[IF_NAMESIZE] = "unknown";
                int status = getsockopt(fd, SOL_XDP, XDP_OPTIONS, &options, &size);
                if_indextoname(xdp->sxdp_ifindex, iface);
                fprintf(stderr, "XPM_AF_XDP_SOCKET iface=%s queue=%u fd=%d zc=%d shared=%d options_ok=%d\n",
                        iface, xdp->sxdp_queue_id, fd, status == 0 && !!(options.flags & XDP_OPTIONS_ZEROCOPY),
                        !!(xdp->sxdp_flags & XDP_SHARED_UMEM), status == 0);
        }
        errno = saved_errno;
        return rc;
}
