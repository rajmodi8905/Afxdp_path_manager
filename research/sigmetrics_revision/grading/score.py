#!/usr/bin/env python3
"""Check review JSON files and compute the panel score of RUBRIC.md.

score.py REVIEW.json...
"""
import json
from pathlib import Path
from statistics import median
import sys

WEIGHTS = {'C1': 15, 'C2': 20, 'C3': 10, 'C4': 25, 'C5': 15, 'C6': 10, 'C7': 5}
CAPS = {'K1': 1.0, 'K2': 2.0, 'K3': 2.5, 'K4': 2.5, 'K5': 3.0}
VERDICTS = ((4.2, 'strong accept'), (3.6, 'weak accept'), (3.0, 'borderline'), (2.4, 'weak reject'), (0, 'reject'))


def check(review, name):
    if review['rubric_version'] != '1.0':
        raise ValueError(f'{name}: different rubric version')
    if set(review['scores']) != set(WEIGHTS):
        raise ValueError(f'{name}: scores must cover {", ".join(WEIGHTS)}')
    for key, value in review['scores'].items():
        if not 1 <= value <= 5 or value * 2 != int(value * 2):
            raise ValueError(f'{name}: {key} must be 1 to 5 in steps of 0.5')
        if not review['evidence'].get(key, '').strip():
            raise ValueError(f'{name}: {key} has no evidence')
    for cap in review['caps']:
        if cap['id'] not in CAPS or not cap['evidence'].strip():
            raise ValueError(f'{name}: cap needs a known id and evidence')


def total(scores, caps):
    """Return the weighted total, the capped total, and the caps that hold."""
    weighted = sum(WEIGHTS[key] * value for key, value in scores.items()) / 100
    held = set(caps) - {'K5'}
    if sum(value <= 2 for value in scores.values()) >= 2:
        held.add('K5')
    capped = min([weighted] + [CAPS[cap] for cap in held])
    return round(weighted + 1e-9, 1), round(capped + 1e-9, 1), sorted(held)


def verdict(value):
    return next(label for limit, label in VERDICTS if value >= limit)


def panel(reviews):
    """Median per criterion. A cap holds when at least half the panel found it."""
    scores = {key: median(review['scores'][key] for review in reviews) for key in WEIGHTS}
    found = [{cap['id'] for cap in review['caps']} for review in reviews]
    caps = [cap for cap in CAPS if 2 * sum(cap in ids for ids in found) >= len(reviews)]
    return scores, caps


def main(paths):
    reviews = []
    for path in paths:
        review = json.loads(Path(path).read_text())
        check(review, path)
        weighted, capped, held = total(review['scores'], [cap['id'] for cap in review['caps']])
        counted = not review['wrote_any_part_of_paper']
        print(f"{review['reviewer']}: {review['scores']} weighted {weighted}, caps {held or 'none'}, "
              f"total {capped} ({verdict(capped)}){'' if counted else ', not counted'}")
        if counted:
            reviews.append(review)
    if len({review['paper_commit'] for review in reviews}) > 1:
        raise ValueError('The reviews cover different versions of the paper')
    if len(reviews) < 3:
        print('A panel score needs at least three independent reviews')
        return
    scores, caps = panel(reviews)
    weighted, capped, held = total(scores, caps)
    print(f'PANEL: {scores} weighted {weighted}, caps {held or "none"}, total {capped} ({verdict(capped)})')


if __name__ == '__main__':
    main(sys.argv[1:])
