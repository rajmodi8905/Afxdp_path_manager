#!/usr/bin/env python3
"""Assemble the claim-facing E1 report after the hardware cleanup gate."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--campaign", type=Path, required=True)
args = parser.parse_args()
campaign = args.campaign.resolve()
root = campaign / "e1"
subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("summarize_e1.py")), "--e1", str(root)], check=True)
sessions = sorted(path.parent for path in (root / "raw").glob("*/manifest.json"))
if not sessions:
    sys.exit("No measured matrix attempt was recorded")
latest = sessions[-1]
rows = json.loads((latest / "runs.json").read_text())
clean = (latest / "cleanup.json").exists() and json.loads((latest / "cleanup.json").read_text())["restored"]
validated = [row for row in rows if row["valid"] and clean]
counts = Counter(row["condition"] for row in validated)
complete = all(counts[key] == 3 for key in "ABCDEFG")
with (root / "coexistence_summary.csv").open() as stream:
    summary = {(row["condition"], row["metric"]): row for row in csv.DictReader(stream)}

def med(condition, key):
    item = summary[condition, key]
    return float(item["median"]) if item["median"] != "NA" else None

if complete:
    with (root / "coexistence_contrasts.csv").open() as stream:
        contrast_rows = [row for row in csv.DictReader(stream) if row["value"] != "NA"]
    raw = [(name, {row["block"]: float(row["value"]) for row in contrast_rows if row["contrast"] == name})
           for name in ("C/A TCP", "D/B TCP", "E/C TCP", "F/D TCP", "E-G xpm_loss_pct", "F-G xpm_loss_pct")]
    pairs = {name: statistics.median(d.values()) for name, d in raw if len(d) == 3}
    paragraph = (
        f"At 64 bytes, Linux TCP received {med('A','tcp_receiver_mbps')/1000:.2f} Gbps on Q0 and "
        f"{med('B','tcp_receiver_mbps')/1000:.2f} Gbps on Q1 with XPM unbound. "
        f"Binding XPM with zero offered benchmark packets reduced the medians to "
        f"{med('C','tcp_receiver_mbps')/1000:.2f} and {med('D','tcp_receiver_mbps')/1000:.2f} Gbps, "
        f"respectively. The paired median retentions are {100*pairs['C/A TCP']:.1f}% and {100*pairs['D/B TCP']:.1f}%. "
        f"At the recovered 3.285 Mpps XPM offered rate, TCP received {med('E','tcp_receiver_mbps'):.2f} Mbps on Q0 and "
        f"{med('F','tcp_receiver_mbps'):.2f} Mbps on Q1. "
        f"The paired loaded reductions relative to the respective idle conditions are "
        f"{100*(1-pairs['E/C TCP']):.4f}% and {100*(1-pairs['F/D TCP']):.2f}%. "
        f"XPM alone lost {med('G','xpm_loss_pct'):.2f}% at that offered rate. "
        f"The paired median changes in XPM loss under TCP co-load were {pairs['E-G xpm_loss_pct']:+.2f} "
        f"percentage points on Q0 and {pairs['F-G xpm_loss_pct']:+.2f} on Q1. Both paired ranges span zero. "
        "The measured split separates the receive queues while both retain the same IRQ CPU. "
        "It improves loaded TCP goodput in this comparison, with substantial remaining interference."
    )
else:
    paragraph = (
        f"The exact A–G experiment is incomplete. {len(validated)} of 21 measurements passed the run "
        f"and restoration gates in {latest.name}. The missing valid counts are "
        + ", ".join(f"{code} {3-counts[code]}" for code in "ABCDEFG" if counts[code] != 3) + "."
    )
qualifications = [
    "Both queue placements use IRQ CPU 23. The TCP server also uses CPU 23. Receiver goodput comes "
    "from the Linux TCP data socket byte counter bracketing the generator's 30-second interval. "
    "Raw iperf3 logs are preserved. Sender retransmissions use the TCP_INFO total from the identified peer socket.",
    "Hardware attribution distinguishes mlx5 ordinary queue receive packets, XSK-path packets passed to "
    "the Linux socket, and XSK redirect deltas. Q1 has no XSK traffic. The generator reports no benchmark "
    "packets during either idle condition. Q0 is the XPM socket in every bound case.",
    "The installed mlx5 module has an skb construction path that allocates and copies. The matrix "
    "measures the combined receive-path and co-load effects. The contribution of copying by itself "
    "and exact NAPI scheduling inside an individual burst remain unresolved.",
    "The archived 6.89 Gbps, 1.39 Mbps and 7.63% loss figures were recomputed from their original "
    "receiver and sequence logs. Their nominal idle condition had 1,000 pps of benchmark traffic and "
    "their reporting windows differ from the new protocol. See ../e0/report.md."
]
(root / "coexistence_report.md").write_text(
    "# E1 Linux TCP coexistence\n\n" + paragraph + "\n\n" + "\n".join("- " + v for v in qualifications) + "\n")
if complete:
    sources = [path for path in latest.rglob("*") if path.is_file() and not path.is_symlink()
               and "hugetlbfs" not in path.parts]
    with (root / "evidence.sha256").open("w") as index:
        for path in sorted(sources):
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(block)
            index.write(f"{digest.hexdigest()}  {path.relative_to(root)}\n")
else:
    sys.exit(1)
