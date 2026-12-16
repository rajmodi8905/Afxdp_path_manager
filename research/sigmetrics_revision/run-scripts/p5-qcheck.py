"""Pass/fail for P5 step Q (plan section 3). Prints one line per check; exit 1 on any failure."""
import json, sys
from pathlib import Path
q = Path(sys.argv[1])
bad = []
def load(p):
    try: return json.loads(p.read_text())
    except Exception as e: bad.append(f"{p}: {e}"); return {}
for d in sorted(x for x in q.iterdir() if x.is_dir()):
    f = d / "point.json"
    if not f.exists(): f = d / "measurement-summary.json"
    rec = load(f); s = rec.get("summary", rec)
    ok = s.get("correctness_pass") is True and not s.get("errors")
    print(d.name, "correctness_pass", s.get("correctness_pass"), "errors", s.get("errors"))
    if not ok: bad.append(d.name)
log = q / "q1-pass-rules/raw/manager.log"
n = log.read_text(errors="replace").count('"readback_verified":true') if log.exists() else 0
print("q1 readback_verified", n); n == 2 or bad.append("q1-readback")
acc = load(q / "q4-e5/raw/e5-accounting.json")
fig = acc.get("figures", {})
print("q4 accounting", acc.get("errors"), fig.get("blocked_delivered_packets"), fig.get("payload_mismatches"))
if acc.get("errors") or fig.get("blocked_delivered_packets") or fig.get("payload_mismatches"): bad.append("q4-accounting")
print("FAILED: " + ", ".join(bad) if bad else "Q PASS")
sys.exit(1 if bad else 0)
