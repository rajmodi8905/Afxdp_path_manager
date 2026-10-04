# Latency under load

`run.py` consumes the sustainable-throughput summary and runs timestamped
benchmark probes at low rate and at 50%, 90%, and 99% of each frame size's
sustainable throughput. The architecture point runner must produce raw
microsecond samples, actual offered-load evidence, and strict benchmark
sequence/path/hop validation.

The driver recomputes p50, p95, p99, and p99.9 from raw samples. It rejects an
empty distribution, a generator rate outside tolerance, any malformed or
incorrect benchmark header, sequence anomalies, or a mismatch between valid
packet and latency-sample counts. Results are explicitly end-to-end
closed-loop latency, not synchronized one-way latency or Linux ping.
