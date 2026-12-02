#!/bin/bash
# Copy the experiment sources to the DUT (outside the repo checkout there).
set -euo pipefail
cd "$(dirname "$0")"
rsync -rlpD --checksum --delete --exclude build --exclude results ./ raj.modi@amma.iitgn.ac.in:zc_proof/
