# Zero-copy proof experiments. Build on the DUT:
#   make RTE_SDK=$HOME/Afxdp_path_manager/dpdk
APPS := zc_nf zc_mech zc_dp
all: $(APPS)
zc_nf zc_mech:
	$(MAKE) -f app.mk CONFIG_RTE_LIBRTE_MLX5_PMD=n RTE_EXTMK=$(CURDIR)/app.mk APP=$@ SRC=$@.c O=$(CURDIR)/build/$@
zc_dp:
	$(MAKE) -f app.mk CONFIG_RTE_LIBRTE_MLX5_PMD=n RTE_EXTMK=$(CURDIR)/app.mk APP=$@ SRC=$@.c XDP=1 O=$(CURDIR)/build/$@
clean:
	rm -rf build
.PHONY: all clean $(APPS)
