ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif

RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

APP = kni_smoke
SRCS-y := kni_smoke.c
CFLAGS += -O2 -g -Wall -Wextra -Werror

include $(RTE_SDK)/mk/rte.extapp.mk
