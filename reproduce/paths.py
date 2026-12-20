"""Resolve testbed checkouts and relocated raw records without editing evidence."""
from contextlib import ExitStack, contextmanager
import fcntl
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def location(name, default):
    return Path(os.environ.get(name, default)).expanduser().resolve()


HARNESS = location("XPM_HARNESS", ROOT)
ADAPTER = location("XPM_ADAPTER_HARNESS", HARNESS)
RESULTS = location("XPM_RESULTS", ROOT / "bench/results")
CAMPAIGN = location("XPM_CAMPAIGN", RESULTS / "sigmetrics2027-remaining")
P4_INPUTS = location("XPM_ADAPTER_INPUTS", ADAPTER / "bench/results/p4-redirect/main/inputs")
INGRESS = location("XPM_INGRESS_HARNESS", ROOT / "bench/.build/sigmetrics2027-p0-resume")


@contextmanager
def hardware_lock():
    locks = {path.resolve() / ".paper-hardware.lock"
             for path in (RESULTS, HARNESS / "bench/results", ADAPTER / "bench/results")}
    with ExitStack() as stack:
        for lock in sorted(locks):
            lock.parent.mkdir(parents=True, exist_ok=True)
            fd = stack.enter_context(lock.open("a"))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def recorded_path(value, base=None):
    """Map the longest matching absolute prefix using XPM_PATH_MAP JSON."""
    path = Path(value)
    if not path.is_absolute():
        return Path(base) / path if base is not None else path
    config = os.environ.get("XPM_PATH_MAP")
    if config:
        mappings = json.loads(Path(config).read_text())
        for old, new in sorted(mappings.items(), key=lambda item: len(Path(item[0]).parts), reverse=True):
            try:
                relative = path.relative_to(old)
            except ValueError:
                continue
            return Path(new) / relative
    return path
