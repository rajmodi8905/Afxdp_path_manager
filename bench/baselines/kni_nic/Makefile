CLANG ?= clang
CC ?= cc
ARCH_INC := -I/usr/include/$(shell uname -m)-linux-gnu
BPF_CFLAGS := -O2 -g -target bpf -D__BPF_TRACING__ $(ARCH_INC)
USER_CFLAGS := -O2 -g -std=c11 -Wall -Wextra -Werror
LIBBPF_CFLAGS := $(shell pkg-config --cflags libbpf)
LIBBPF_LIBS := $(shell pkg-config --libs libbpf)

.PHONY: all clean dpdk

all: dpdk kni_reflector_kern.o reflector_loader

dpdk:
	$(MAKE) -f Makefile.dpdk RTE_SDK=$(RTE_SDK) RTE_TARGET=$(RTE_TARGET)

kni_reflector_kern.o: kni_reflector_kern.c
	$(CLANG) $(BPF_CFLAGS) -c $< -o $@

reflector_loader: reflector_loader.c
	$(CC) $(USER_CFLAGS) $(LIBBPF_CFLAGS) $< -o $@ $(LIBBPF_LIBS) -lelf -lz

clean:
	$(MAKE) -f Makefile.dpdk RTE_SDK=$(RTE_SDK) RTE_TARGET=$(RTE_TARGET) clean
	rm -f kni_reflector_kern.o reflector_loader
