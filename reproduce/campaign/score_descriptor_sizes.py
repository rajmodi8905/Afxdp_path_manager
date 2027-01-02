#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""How many copied frames the mlx5 driver puts into one transmit descriptor.

  score_descriptor_sizes.py CALIBRATION.csv [TESTED.csv]
Both files have one row per trial with the transmit counters of the egress port
(xmit, inlnw, mpwqe), as score_copy_states.py --csv and run_descriptor_sizes.py write them.

The driver (Linux 6.8, mlx5/core/en/xdp.h) opens a multi-packet descriptor of at
most 60 segments of 16 bytes. Two hold its header. A copied frame needs its length
without the FCS plus 4 bytes, so ceil(S/16) segments for a frame of S bytes. The
driver closes the descriptor once fewer than 16 segments are left, and also after
64 frames, the budget of one transmit poll.
"""
import argparse
import csv
from math import ceil, floor
from statistics import median

SEGMENT, LIMIT, HEADER, RESERVE, BUDGET = 16, 60, 2, 16, 64
IN_PLACE_FRAMES = 32     # frames per descriptor when no frame is copied, from the trials at 320 and 1024 bytes
COPIED_MAX = 256


def packed(size):
    """Frames in a descriptor that the driver closes because it is full."""
    segments = ceil(size / SEGMENT)
    return floor((LIMIT - RESERVE - HEADER) / segments) + 1


def frames_per_descriptor(size):
    """The same, averaged over a poll of 64 frames, whose last descriptor may be partial."""
    return BUDGET / ceil(BUDGET / packed(size))


def copying(row, fast_mpps, seconds=10):
    """Rate and packing while the driver copies. A trial may spend its first part sending in place at the fast rate."""
    xmit, copied, descriptors = (int(row[key]) / 1e6 for key in ('xmit', 'inlnw', 'mpwqe'))
    in_place = xmit - copied
    time = float(row.get('seconds') or seconds) - in_place / fast_mpps
    rate, frames = copied / time, copied / (descriptors - in_place / IN_PLACE_FRAMES)
    return {'share': copied / xmit, 'rate_mpps': rate, 'frames': frames, 'descriptors_mps': rate / frames}


def sizes(path, system='xpm-redirect'):
    with open(path) as stream:
        return [dict(row, frame_bytes=int(row['frame_bytes'])) for row in csv.DictReader(stream)
                if row['part'] == 'sizes' and row['flag'] == 'on' and row.get('system', 'xpm-redirect') == system]


def fast_rate(rows):
    return median(int(row['xmit']) / float(row.get('seconds') or 10) for row in rows if row['frame_bytes'] == 1024) / 1e6


def medians(rows, least_share=.5):
    fast, found = fast_rate(rows), {}
    for row in rows:
        if row['frame_bytes'] <= COPIED_MAX and int(row['inlnw']) > least_share * int(row['xmit']):
            found.setdefault(row['frame_bytes'], []).append(copying(row, fast))
    return {size: {key: median(trial[key] for trial in trials) for key in trials[0]} | {'trials': len(trials)}
            for size, trials in sorted(found.items())}


def calibrate(rows):
    """Copied descriptors per microsecond: one constant from the calibration trials."""
    fast = fast_rate(rows)
    return median(copying(row, fast)['rate_mpps'] / frames_per_descriptor(row['frame_bytes'])
                  for row in rows if row['frame_bytes'] in (160, 192, 224, 256))


def alternatives(size, at_256):
    """Earlier explanations, calibrated at 256 bytes: time per 64-byte line, per 16-byte segment, per byte."""
    return {'line': at_256 * 4 / ceil(size / 64), 'segment': at_256 * 16 / ceil(size / 16), 'byte': at_256 * 256 / size}


BOUND = {128: 10}        # percent, 5 elsewhere


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('calibration')
    parser.add_argument('tested', nargs='?')
    args = parser.parse_args()
    known = sizes(args.calibration)
    per_us = calibrate(known)
    print(f'{per_us:.4f} copied descriptors per us, {1 / per_us:.3f} us each')
    for label, rows in (('calibration', known), ('tested', sizes(args.tested) if args.tested else [])):
        if not rows:
            continue
        found = medians(rows)
        for size, value in found.items():
            model = per_us * frames_per_descriptor(size)
            other = alternatives(size, medians(known)[256]['rate_mpps'])
            print(f"{label} {size} B ({value['trials']} trials, {100 * value['share']:.0f}% copied): {value['frames']:.2f} frames per descriptor, "
                  f"rule {frames_per_descriptor(size):.2f}; {value['rate_mpps']:.3f} Mpps, model {model:.3f} ({100 * (value['rate_mpps'] / model - 1):+.1f}%); "
                  + ', '.join(f'{name} {100 * (value["rate_mpps"] / rate - 1):+.0f}%' for name, rate in other.items()))
        if label == 'tested':
            new = [size for size in (128, 144, 176, 208, 232, 240) if size in found]
            print('P1', 'holds' if len(new) == 6 and all(abs(found[s]['frames'] / frames_per_descriptor(s) - 1) <= .03 for s in new) else 'REFUTED')
            print('P2', 'holds' if len(new) == 6 and all(abs(found[s]['rate_mpps'] / per_us / frames_per_descriptor(s) - 1) <= BOUND.get(s, 5) / 100 for s in new) else 'REFUTED')
            step = 100 * (1 - found[232]['rate_mpps'] / found[224]['rate_mpps'])
            flat = 100 * (found[224]['rate_mpps'] / found[176]['rate_mpps'] - 1)
            adapter = medians(sizes(args.tested, 'adapter-fused'))
            drop = 100 * (1 - adapter[232]['rate_mpps'] / adapter[224]['rate_mpps'])
            packing = [adapter[size]['frames'] / frames_per_descriptor(size) - 1 for size in (224, 232)]
            print(f'P4: fused adapter, 224 to 232 B {-drop:+.1f}%, packing error {[round(100 * value, 1) for value in packing]}%',
                  'holds' if 20 <= drop <= 35 and all(abs(value) <= .03 for value in packing) else 'REFUTED')
            print(f'P3: 224 to 232 B {-step:+.1f}%, 176 to 224 B {flat:+.1f}%', 'holds' if 20 <= step <= 35 and abs(flat) <= 5 else 'REFUTED')


if __name__ == '__main__':
    main()
