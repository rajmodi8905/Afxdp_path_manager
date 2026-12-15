# Model predictions, recorded during the perturbation campaign

`e3-t1-prediction.json` was committed before any spin campaign with W > 0
(`e3-spin-100` .. `e3-spin-400`) was read. The commit records the hypotheses; the 100 ns run had
already completed, and the 200–400 ns runs completed after it. It records three hypotheses for the PDR of the two-NF
native chain with W ns of spin per packet in its second NF:

- H1, the model as designed (`model.py t1` on the demand counters of the
  10%-of-PDR points of `e3-demand`): the NF never becomes the bottleneck up to
  W = 400 ns, so the PDR stays flat. Its absolute capacity (1.58 Mpps) is
  already 2.5x below the measured W = 0 PDR (3.93 Mpps).
- H2, calibrated: the other stages' capacity is the measured W = 0 PDR, the
  NF's demand is its 10%-load demand (142 ns): knee at 112 ns.
- H3, calibrated with the NF's 90%-load (batched) demand (33 ns): knee at
  221 ns.

Decision rule: a hypothesis survives if every measured PDR(W) is within 10% of
its prediction. The paper reports which survive, including none.

`e3d-model-10pct-*.json` are `model.py predict` outputs (experiments-final,
`paper/analysis/model.py` from `5c21ede`) on the 10%-of-PDR points of each
variant, as registered inputs. Observation from the same data, recorded here
before the test: per-packet demand of every busy-polling stage falls steeply
with load (port0-tx 634 ns at 10% of PDR, 257 ns at 50%, 97 ns at 90%), and at
90% of the PDR no modelled core is more than about 35% busy. Low-load demands
therefore do not give saturation capacity on this system.
