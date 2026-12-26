/* SPDX-License-Identifier: BSD-3-Clause */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "onvm_afxdp_core_plan.h"

int main(void) {
        const char *name = "AFXDP_TEST_WORKER_CORE";
        int core = 23;
        assert(unsetenv(name) == 0);
        assert(afxdp_override_core(name, &core) == 0 && core == 23);
        assert(setenv(name, "", 1) == 0);
        assert(afxdp_override_core(name, &core) == 0 && core == 23);
        assert(setenv(name, "25", 1) == 0);
        assert(afxdp_override_core(name, &core) == 0 && core == 25);
        const char *invalid[] = {"-1", "25x", "25,26", "9999999999999999999999999999"};
        for (unsigned i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) {
                assert(setenv(name, invalid[i], 1) == 0);
                assert(afxdp_override_core(name, &core) == -EINVAL && core == 25);
        }
        char outside[32];
        snprintf(outside, sizeof(outside), "%d", CPU_SETSIZE);
        assert(setenv(name, outside, 1) == 0);
        assert(afxdp_override_core(name, &core) == -EINVAL && core == 25);
        assert(unsetenv(name) == 0);
        return 0;
}
