# SPDX-License-Identifier: BSD-3-Clause
RTE_SDK ?= $(abspath ../../../dpdk)
RTE_TARGET ?= x86_64-generator-linuxapp-gcc
APP := bench_dpdk_l2fwd
SRCS-y := main.c

include $(RTE_SDK)/mk/rte.vars.mk
CFLAGS += -O3 -Wno-error
include $(RTE_SDK)/mk/rte.extapp.mk
