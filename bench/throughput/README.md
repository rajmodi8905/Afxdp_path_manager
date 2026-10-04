# Sustainable-throughput search

`search.py` runs the required 10/25/50/75/90/100 percent coarse sweep and
then automatically tests the unmeasured 1% loads between the highest passing
coarse point and the next failure. It repeats this independently for every
configured Ethernet frame size.

The point runner is architecture-specific and has this interface:

```text
runner --frame-size N --load-percent P --duration S --output DIR --repetition N
```

It must create `DIR/point.json` with schema version 1, the requested frame
size/load, duration, offered and received packet counts, and a boolean
`correctness_pass`. A completed measurement returns zero even when it has
loss; non-zero means the measurement itself failed and aborts the search.

The search recomputes offered load and loss from counts. A point is reportable
only when its actual offered load is within the configured tolerance of the
request and its correctness gate passes. A load is sustainable only when
every repetition has at most 0.01% loss. Zero-loss loads are retained
separately. Output includes every raw point plus maximum observed, highest
sustainable, and highest zero-loss throughput in Mpps and true Ethernet wire
Gbps, using `(frame_size + 8-byte preamble/SFD + 12-byte IFG) * 8`.

Example:

```bash
bench/throughput/search.py --point-runner /path/to/architecture-point-runner \
  --output bench/results/throughput-search
```
