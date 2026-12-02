ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif

RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

APP = zc_feasibility
SRCS-y := main.c
CFLAGS += -O1 -g3 -Wall -Wextra -Werror -DALLOW_EXPERIMENTAL_API

include $(RTE_SDK)/mk/rte.extapp.mk
