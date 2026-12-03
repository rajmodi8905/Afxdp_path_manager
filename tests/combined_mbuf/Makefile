ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif

RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

APP = combined_mbuf_test
VPATH += $(SRCDIR)/../../onvm/onvm_mgr/afxdp
SRCS-y := main.c onvm_afxdp_frames.c
CFLAGS += -O1 -g3 -Wall -Wextra -Werror
CFLAGS += -DAFXDP_VALIDATION=1
CFLAGS += -DALLOW_EXPERIMENTAL_API
CFLAGS += -I$(SRCDIR)/../../onvm/onvm_mgr/afxdp

include $(RTE_SDK)/mk/rte.extapp.mk
