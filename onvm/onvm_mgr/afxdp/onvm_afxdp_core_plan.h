/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef ONVM_AFXDP_CORE_PLAN_H
#define ONVM_AFXDP_CORE_PLAN_H

#include <errno.h>
#include <sched.h>
#include <stdlib.h>

/* Empty settings preserve defaults. Enabled/online/overlap checks remain in
 * afxdp_configure_core_plan, after all roles have been resolved. */
static inline int
afxdp_override_core(const char *name, int *core) {
        const char *text = getenv(name);
        char *end = NULL;
        long value;
        if (!text || !*text)
                return 0;
        errno = 0;
        value = strtol(text, &end, 10);
        if (errno || !end || *end || value < 0 || value >= CPU_SETSIZE)
                return -EINVAL;
        *core = (int)value;
        return 0;
}

#endif
