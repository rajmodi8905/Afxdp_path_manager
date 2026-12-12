SHELL := /bin/bash
.DEFAULT_GOAL := build

.PHONY: build test analysis analysis-review analysis-handover verify-release clean
build:
	./scripts/build.sh

test:
	./scripts/test.sh

analysis:
	python3 analysis/results.py --check
	python3 analysis/ab_results.py --check
	python3 analysis/review_evidence.py

# Partial new acquisition; separate from the historical 96-run release matrix.
analysis-review:
	python3 analysis/review_ndrpdr.py results/review-progress

analysis-handover:
	python3 analysis/chain_checkpoint.py results/chain-sweep-handover --check

# Opt-in check of the frozen release sources; ordinary fixes may change them.
verify-release:
	python3 analysis/results.py --check --verify-release

clean:
	$(MAKE) -C onvm/onvm_mgr/afxdp clean
	@for path in onvm/lib onvm/onvm_nflib onvm/onvm_mgr examples/simple_forward examples/bridge tests/combined_mbuf tests/crosschain_ipc; do rm -rf "$$path/build"; done
