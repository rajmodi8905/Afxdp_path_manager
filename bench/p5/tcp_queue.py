#!/usr/bin/env python3
"""E4 queue separation: give Linux TCP its own DUT ingress queue (ROOT STEP).

With BENCH_QUEUE_COUNT=1 the DUT ingress port has one channel. Once the XPM
manager binds its zero-copy AF_XDP socket to queue 0, every TCP segment also
arrives in the XSK receive queue and reaches the stack only through XDP_PASS
(a copy out of the UMEM frame, on the XSK NAPI), which collapses TCP goodput.
This module gives the port a second channel and steers the iperf3 flow
(tcp4, destination DUT_IP:TCP_PORT) to queue 1 with an n-tuple rule, while
every other frame (the RSS table is pinned to queue 0) and the manager's XSK
(run.sh binds -Q 0) stay on queue 0. Queue 1 has no XSKMAP entry; the XDP
program's bpf_redirect_map(&xsks_map, index, XDP_PASS) falls back to XDP_PASS
there (and the configured pass rule returns XDP_PASS for TCP_PORT first), so
TCP takes the ordinary skb receive path.

The queue-1 completion IRQ goes to --cpu (the iperf3 server CPU), which must
lie in DUT_BENCH_CPUS: measure_point.py rejects any DUT NIC IRQ outside the
measured set, and the TCP work is then counted in the DUT CPU accounting.

  tcp_queue.py setup   --iface IF --pci PCI --cpu N --state DIR [--port P --dst-ip IP --loc L]
  tcp_queue.py restore --state DIR     (idempotent; reads everything back)
  tcp_queue.py verify  --state DIR     (read-only)

State (DIR/tcp-queue.json) is written before any change, so restore undoes a
partial setup; setup itself restores on failure. bench/p5/coexist_net.sh calls
this for `setup --tcp-queue CPU` and in `restore`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

STATE_NAME = "tcp-queue.json"
TCP_QUEUE = 1
DEFAULT_LOC = 200      # outside capacity_support's 100..155 Ethernet-flow locations
DEFAULT_PORT = 5201    # sequencer.TCP_PORT
DEFAULT_DST_IP = "10.77.0.1"
MANAGEMENT = "enp68s0f0np0"


# --------------------------------------------------------------------------
# Pure parsing and planning (unit-tested).

def parse_channels(text):
    """Current 'Combined:' count from `ethtool -l`."""
    current = text.split("Current hardware settings:")[-1]
    match = re.search(r"^Combined:\s*(\d+)\s*$", current, re.M)
    if not match:
        raise RuntimeError("cannot read the current combined channel count")
    return int(match.group(1))


def parse_ntuple(text):
    """'on' or 'off' from `ethtool -k` (ignores a trailing [fixed])."""
    match = re.search(r"^ntuple-filters:\s+(on|off)\b", text, re.M)
    if not match:
        raise RuntimeError("no n-tuple feature line")
    return match.group(1)


def parse_indirection(text):
    """RSS indirection table entries from `ethtool -x`, in order."""
    entries = []
    for line in text.splitlines():
        match = re.match(r"^\s*\d+:\s+((?:\d+\s*)+)$", line)
        if match:
            entries += [int(v) for v in match.group(1).split()]
    if not entries:
        raise RuntimeError("cannot read the RSS indirection table")
    return entries


def rule_count(text):
    match = re.search(r"Total (\d+) rules", text)
    if not match:
        raise RuntimeError("cannot read the n-tuple rule count")
    return int(match.group(1))


def rule_block(text, loc):
    """The `ethtool -n` block of filter LOC, or None."""
    blocks = re.split(r"^Filter:\s*(\d+)\s*$", text, flags=re.M)
    for i in range(1, len(blocks), 2):
        if int(blocks[i]) == loc:
            return blocks[i + 1]
    return None


def rule_matches(text, loc, port, queue, dst_ip):
    block = rule_block(text, loc)
    if block is None:
        return False
    lower = block.lower()
    return ("tcp over ipv4" in lower and
            re.search(rf"dest port:\s*{port}\b", lower) is not None and
            re.search(rf"dest ip addr:\s*{re.escape(dst_ip)}\b", lower) is not None and
            re.search(rf"action:\s*direct to queue {queue}\s*$", lower, re.M) is not None)


def comp_irq(interrupts, pci, queue):
    """IRQ number of mlx5_comp<queue>@pci:<pci> in /proc/interrupts, or None."""
    pattern = re.compile(rf"^\s*(\d+):.*\bmlx5_comp{queue}@pci:{re.escape(pci)}\b", re.M)
    match = pattern.search(interrupts)
    return int(match.group(1)) if match else None


def rule_argv(iface, port, dst_ip, queue, loc):
    return ["ethtool", "-N", iface, "flow-type", "tcp4", "dst-ip", dst_ip,
            "dst-port", str(port), "action", str(queue), "loc", str(loc)]


def setup_plan(iface, port, dst_ip, loc, queue=TCP_QUEUE):
    """Ordered (step, argv) changes; each step is recorded before it runs."""
    return [
        ("channels", ["ethtool", "-L", iface, "combined", str(queue + 1)]),
        # Everything not matched by the rule (the XPM frames) stays on queue 0.
        ("rss", ["ethtool", "-X", iface, "equal", "1"]),
        ("ntuple", ["ethtool", "-K", iface, "ntuple", "on"]),
        ("rule", rule_argv(iface, port, dst_ip, queue, loc)),
    ]


def setup_errors(observed, state):
    """Live state after setup vs the plan (empty list = verified)."""
    errors = []
    queue = state["queue"]
    if observed["channels"] != queue + 1:
        errors.append(f"channels {observed['channels']} != {queue + 1}")
    if observed["ntuple"] != "on":
        errors.append("n-tuple filtering is off")
    if not observed["rule_matches"]:
        errors.append(f"rule {state['loc']} missing or not tcp4 {state['dst_ip']}:{state['port']} -> queue {queue}")
    if observed["rule_count"] != 1:
        errors.append(f"{observed['rule_count']} n-tuple rules (expected only ours)")
    if set(observed["indirection"]) != {0}:
        errors.append("RSS indirection table does not keep all other traffic on queue 0")
    if observed["irq"] is None:
        errors.append(f"no completion IRQ for queue {queue}")
    elif observed["irq_affinity"] != str(state["cpu"]):
        errors.append(f"queue {queue} IRQ affinity {observed['irq_affinity']} != {state['cpu']}")
    return errors


def restore_errors(observed, state):
    """Live state after restore vs the pre-setup snapshot."""
    original, errors = state["original"], []
    if observed["channels"] != original["channels"]:
        errors.append(f"channels {observed['channels']} != original {original['channels']}")
    if observed["ntuple"] != original["ntuple"]:
        errors.append(f"n-tuple {observed['ntuple']} != original {original['ntuple']}")
    if observed["rule_present"]:
        errors.append(f"owned rule {state['loc']} remains")
    if observed["indirection"] != original["indirection"]:
        errors.append("RSS indirection table differs from the snapshot")
    irq = original.get("irq")
    if irq is not None and observed["irq"] == irq and observed["irq_affinity"] != original["irq_affinity"]:
        errors.append(f"IRQ {irq} affinity {observed['irq_affinity']} != original {original['irq_affinity']}")
    return errors


# --------------------------------------------------------------------------
# Host access (root for changes). Tests replace these five functions.

def run(argv):
    return subprocess.run([str(a) for a in argv], check=True, text=True, capture_output=True).stdout


def try_run(argv):
    """(returncode, stderr) without raising."""
    result = subprocess.run([str(a) for a in argv], capture_output=True, text=True)
    return result.returncode, result.stderr.strip()


def interrupts():
    return Path("/proc/interrupts").read_text()


def irq_affinity(irq):
    return Path(f"/proc/irq/{irq}/smp_affinity_list").read_text().strip()


def set_irq_affinity(irq, cpus):
    Path(f"/proc/irq/{irq}/smp_affinity_list").write_text(f"{cpus}\n")


def iface_pci(iface):
    return Path(f"/sys/class/net/{iface}/device").resolve().name


def save(path, value):
    pending = path.with_name(path.name + ".pending")
    pending.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    pending.replace(path)


def observe(iface, pci, loc, port, dst_ip, queue=TCP_QUEUE):
    rules = run(["ethtool", "-n", iface])
    irq = comp_irq(interrupts(), pci, queue)
    return {"channels": parse_channels(run(["ethtool", "-l", iface])),
            "ntuple": parse_ntuple(run(["ethtool", "-k", iface])),
            "indirection": parse_indirection(run(["ethtool", "-x", iface])),
            "rule_count": rule_count(rules), "rule_present": rule_block(rules, loc) is not None,
            "rule_matches": rule_matches(rules, loc, port, queue, dst_ip),
            "irq": irq, "irq_affinity": irq_affinity(irq) if irq is not None else None}


def observe_state(state):
    return observe(state["iface"], state["pci"], state["loc"], state["port"], state["dst_ip"], state["queue"])


def setup(iface, pci, cpu, state_dir, port=DEFAULT_PORT, dst_ip=DEFAULT_DST_IP, loc=DEFAULT_LOC):
    if iface == MANAGEMENT:
        raise RuntimeError("refusing the management NIC")
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / STATE_NAME
    if path.exists():
        raise RuntimeError(f"tcp-queue state exists; restore first: {path}")
    if iface_pci(iface) != pci:
        raise RuntimeError(f"{iface} is not PCI {pci}")
    listing = run(["ethtool", "-n", iface])
    if rule_count(listing) != 0:
        raise RuntimeError(f"refusing existing n-tuple rules on {iface}")
    before = observe(iface, pci, loc, port, dst_ip)
    if before["channels"] > TCP_QUEUE:
        raise RuntimeError(f"{iface} already has {before['channels']} channels; expected the 1-queue profile")
    # The snapshot and intent are durable before the first change.
    state = dict(iface=iface, pci=pci, cpu=cpu, port=port, dst_ip=dst_ip, loc=loc, queue=TCP_QUEUE,
                 original=dict(channels=before["channels"], ntuple=before["ntuple"],
                               indirection=before["indirection"], irq=before["irq"],
                               irq_affinity=before["irq_affinity"]),
                 steps=[], restored=False)
    save(path, state)
    try:
        for step, argv in setup_plan(iface, port, dst_ip, loc):
            state["steps"].append(step)
            save(path, state)
            run(argv)
        # The queue-1 IRQ can be (re)created by the channel change: look it up now.
        irq = comp_irq(interrupts(), pci, TCP_QUEUE)
        if irq is None:
            raise RuntimeError(f"no mlx5_comp{TCP_QUEUE} IRQ for {pci}")
        if state["original"]["irq"] != irq:
            state["original"].update(irq=irq, irq_affinity=irq_affinity(irq))
        state["steps"].append("irq")
        save(path, state)
        set_irq_affinity(irq, cpu)
        observed = observe_state(state)
        errors = setup_errors(observed, state)
        state["after_setup"] = observed
        save(path, state)
        if errors:
            raise RuntimeError("tcp-queue setup readback failed: " + "; ".join(errors))
    except BaseException:
        try:
            restore(state_dir)
        except Exception as error:  # report both; the original failure propagates
            print(f"tcp-queue: restore after failed setup also failed: {error}", file=sys.stderr)
        raise
    return state


def restore(state_dir):
    """Undo every recorded step (in reverse) and verify against the snapshot.

    Idempotent: steps already undone are no-ops, a restored state returns at
    once, and the readback decides success.
    """
    path = Path(state_dir) / STATE_NAME
    if not path.exists():
        return None
    state = json.loads(path.read_text())
    if state.get("restored"):
        return state
    iface, original, errors = state["iface"], state["original"], []
    steps = state.get("steps", [])

    def attempt(argv, what):
        code, stderr = try_run(argv)
        if code:
            errors.append(f"{what}: {stderr}")

    if "irq" in steps and original.get("irq") is not None:
        irq = comp_irq(interrupts(), state["pci"], state["queue"])
        if irq == original["irq"]:
            try:
                set_irq_affinity(irq, original["irq_affinity"])
            except OSError as error:
                errors.append(f"IRQ {irq}: {error}")
    if "rule" in steps and rule_block(run(["ethtool", "-n", iface]), state["loc"]) is not None:
        attempt(["ethtool", "-N", iface, "delete", str(state["loc"])], "rule delete")
    if "ntuple" in steps:
        attempt(["ethtool", "-K", iface, "ntuple", original["ntuple"]], "n-tuple feature")
    if "rss" in steps:
        attempt(["ethtool", "-X", iface, "default"], "RSS default")
    if "channels" in steps and parse_channels(run(["ethtool", "-l", iface])) != original["channels"]:
        attempt(["ethtool", "-L", iface, "combined", str(original["channels"])], "channels")
    observed = observe_state(state)
    state["after_restore"] = observed
    errors += restore_errors(observed, state)
    if errors:
        save(path, state)
        raise RuntimeError("tcp-queue restore failed: " + "; ".join(errors))
    state["restored"] = True
    save(path, state)
    return state


def verify(state_dir, check_irq=True):
    """Read-only: the live NIC still has the separated-queue configuration.

    check_irq=False tolerates a moved queue-1 IRQ (irqbalance runs between
    points; reassert_irq puts it back before the next one).
    """
    path = Path(state_dir) / STATE_NAME
    state = json.loads(path.read_text())
    if state.get("restored"):
        raise RuntimeError("tcp-queue configuration was already restored")
    errors = setup_errors(observe_state(state), state)
    if not check_irq:
        errors = [e for e in errors if "IRQ affinity" not in e]
    if errors:
        raise RuntimeError("tcp-queue configuration drifted: " + "; ".join(errors))
    return state


def reassert_irq(state_dir):
    """Put the owned queue-1 IRQ back on the recorded CPU; returns the prior affinity.

    The original affinity stays in the state file for restore.
    """
    state = json.loads((Path(state_dir) / STATE_NAME).read_text())
    if state.get("restored") or "irq" not in state.get("steps", []):
        raise RuntimeError("no active tcp-queue IRQ placement")
    irq = comp_irq(interrupts(), state["pci"], state["queue"])
    if irq is None:
        raise RuntimeError("queue-1 IRQ disappeared")
    previous = irq_affinity(irq)
    if previous != str(state["cpu"]):
        set_irq_affinity(irq, state["cpu"])
    return previous


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("setup", "restore", "verify"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--iface")
    parser.add_argument("--pci")
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--dst-ip", default=DEFAULT_DST_IP)
    parser.add_argument("--loc", type=int, default=DEFAULT_LOC)
    args = parser.parse_args()
    if args.command == "setup":
        if not (args.iface and args.pci and args.cpu is not None):
            parser.error("setup needs --iface --pci --cpu")
        state = setup(args.iface, args.pci, args.cpu, args.state, args.port, args.dst_ip, args.loc)
        print(f"tcp queue ready: {args.iface} tcp4 {args.dst_ip}:{args.port} -> queue {TCP_QUEUE} "
              f"(IRQ {state['after_setup']['irq']} on CPU {args.cpu}); XPM keeps queue 0")
    elif args.command == "restore":
        state = restore(args.state)
        print("tcp queue: nothing to restore" if state is None else
              f"tcp queue restored: {state['iface']} back to {state['original']['channels']} channel(s)")
    else:
        verify(args.state)
        print("tcp queue configuration present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
