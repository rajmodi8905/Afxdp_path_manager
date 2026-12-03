# SPDX-License-Identifier: BSD-3-Clause
RTE_SDK ?= $(error RTE_SDK must point to pinned DPDK)
RTE_TARGET ?= x86_64-open-netvm-linuxapp-gcc
ONVM_HOME ?= $(error ONVM_HOME must point to pinned OpenNetVM)
REPO_DIR ?= $(abspath ../../..)
APP := amma_onvm_l2fwd
SRCS-y := amma_onvm_l2fwd.c

include $(RTE_SDK)/mk/rte.vars.mk

CFLAGS += -O3 -fcommon -Wno-error
CFLAGS += -I$(ONVM_HOME)/onvm/onvm_nflib
CFLAGS += -I$(ONVM_HOME)/onvm/lib
CFLAGS += -I$(REPO_DIR)/bench/common
LDFLAGS += $(ONVM_HOME)/onvm/onvm_nflib/$(RTE_TARGET)/libonvm.a
LDFLAGS += $(ONVM_HOME)/onvm/lib/$(RTE_TARGET)/lib/libonvmhelper.a -lm

include $(RTE_SDK)/mk/rte.extapp.mk
