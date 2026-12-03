ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif

RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

APP = crosschain_ipc_test
VPATH += $(SRCDIR)/../../onvm/onvm_mgr/afxdp
SRCS-y := main.c onvm_afxdp_frames.c onvm_crosschain_ipc.c
CFLAGS += -O1 -g3 -Wall -Wextra -Werror -DAFXDP_VALIDATION=1 -DUSE_COMBINED
CFLAGS += -DAFXDP_IPC_RING_SIZE=8 -DAFXDP_IPC_BURST=4
CFLAGS += -DAFXDP_IPC_DESC_POOL_SIZE=31
CFLAGS += -DALLOW_EXPERIMENTAL_API
CFLAGS += -DAFXDP_IPC_SLICE_A_FREE_RESERVE=2
CFLAGS += -I$(SRCDIR)/../../onvm/onvm_mgr/afxdp
CFLAGS += -I$(SRCDIR)/../../onvm/onvm_nflib
CFLAGS += -I$(SRCDIR)/../../onvm/lib
CFLAGS += -I$(SRCDIR)/../../bench/common

include $(RTE_SDK)/mk/rte.extapp.mk
