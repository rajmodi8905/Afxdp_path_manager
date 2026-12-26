"""Bounded offered-load surveys for a deadline-driven single-session evaluation."""
import math


def search(measure, seed, maximum, threshold, *, known=None, probes=5):
    from ndrpdr import SourceCensored, loss_pass
    verdicts = dict(known or {})
    tested = []
    low = max((rate for rate, passed in verdicts.items() if passed is True), default=None)
    high = min((rate for rate, passed in verdicts.items() if passed is False and (low is None or rate > low)), default=None)
    for attempt in range(probes):
        if low is not None and high is not None:
            if high - low <= max(1000, math.ceil(low * .05)):
                break
            rate = (low + high) // 2
        elif low is not None:
            rate = min(maximum, max(low + 1000, round(low * 1.25)))
            if rate <= low:
                break
        elif high is not None:
            rate = max(1000, round(high * .65))
            if attempt == probes - 1:
                rate = min(rate, 100000)
        else:
            rate = min(maximum, max(1000, round(seed)))
        if rate in verdicts:
            break
        try:
            passed = loss_pass(measure(rate), threshold)
        except SourceCensored:
            passed = None
        verdicts[rate] = passed
        tested.append({'rate_pps': rate, 'pass': passed})
        if passed is True:
            low = rate if low is None else max(low, rate)
            if high is not None and high <= low:
                high = None
        elif passed is False:
            high = rate if high is None else min(high, rate)
        else:
            # The censored candidate cannot establish a loss boundary. Preserve
            # the evidence and retain the best passing observation so far.
            if low is not None:
                break
            high = rate if high is None else min(high, rate)
    return {'passing_pps': low, 'upper_pps': high, 'relative_resolution': .05,
            'survey_limit': probes, 'new_probes': tested,
            'source_limited': any(v is None for v in verdicts.values())}
