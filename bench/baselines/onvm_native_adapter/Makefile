# SPDX-License-Identifier: BSD-3-Clause
# P4 adapter host NF (or, with ADAPTER_TEST=1, its NIC-free test) built with
# the pinned stock OpenNetVM SDK, like bench/baselines/open_netvm/Makefile.
# build.sh supplies every variable; XPM_ADAPTER_LIBS are the XPM-side archives.
RTE_SDK ?= $(error RTE_SDK must point to pinned DPDK)
RTE_TARGET ?= x86_64-afxdp-onvm-linuxapp-gcc
ONVM_HOME ?= $(error ONVM_HOME must point to pinned OpenNetVM)
REPO_DIR ?= $(abspath ../../..)
XPM_ADAPTER_LIBS ?= $(error XPM_ADAPTER_LIBS must name the XPM-side archives)

ifeq ($(ADAPTER_TEST),1)
APP := test_adapter
SRCS-y := test_adapter.c
else
APP := onvm_native_adapter_nf
SRCS-y := onvm_native_adapter_nf.c
endif

include $(RTE_SDK)/mk/rte.vars.mk

CFLAGS += -O3 -fcommon -Wall -Wno-error
CFLAGS += -I$(ONVM_HOME)/onvm/onvm_nflib
CFLAGS += -I$(ONVM_HOME)/onvm/lib
CFLAGS += -I$(REPO_DIR)/bench/common
LDFLAGS += $(XPM_ADAPTER_LIBS)
ifneq ($(ADAPTER_TEST),1)
LDFLAGS += $(ONVM_HOME)/onvm/onvm_nflib/$(RTE_TARGET)/libonvm.a
LDFLAGS += $(ONVM_HOME)/onvm/lib/$(RTE_TARGET)/lib/libonvmhelper.a -lm
endif

include $(RTE_SDK)/mk/rte.extapp.mk
