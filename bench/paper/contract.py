"""Explicit hardware-supported exceptions; never convert an unexplained failure."""
import json
from pathlib import Path
import re


def onvm_frame_limit_evidence(directory: Path):
    point_path=directory/"point.json"
    if not point_path.exists(): return None
    point=json.loads(point_path.read_text())
    if (point.get("variant")!="combined_manager_onvm_only" or
        point.get("frame_size")!=1518 or point.get("cleanup_verified") is not True or
        point.get("correctness_pass") is not True or point.get("generator_rate_pass") is not True or
        point.get("received_packets")!=0 or point.get("offered_packets",0)<=0):
        return None
    root=Path(__file__).resolve().parents[2]
    header=root/"onvm/onvm_mgr/afxdp/onvm_combined_copy.h"
    # The zero-copy manager has no copy buffer (packets up to the 4 KiB UMEM
    # frame minus headroom are supported), so this exception no longer applies.
    if not header.exists(): return None
    match=re.search(r"#define\s+COMBINED_MAX_PACKET_SIZE\s+(\d+)U",header.read_text())
    if not match or int(match.group(1))!=1024: return None
    generator=json.loads((directory/"generator/result.json").read_text())
    total=generator["offered_packets"]+generator["warmup_offered_packets"]
    if generator["received_packets"] or generator["warmup_received_packets"]: return None
    rejected=0
    for line in (directory/"raw/manager.log").read_text(errors="replace").splitlines():
        try: record=json.loads(line)
        except json.JSONDecodeError: continue
        if isinstance(record,dict) and record.get("port")=="port1":
            rejected=max(rejected,record.get("copy_rx_failures",0))
    if rejected!=total: return None
    return {"status":"unsupported","reason":"1514-byte packet data exceeds the existing 1024-byte compatibility copy limit",
            "source":str(header),"packet_data_limit":1024,"controlled_rejections":rejected,
            "offered_measured_packets":generator["offered_packets"],
            "measured_loss_pct":100.0,"directory":str(directory)}
