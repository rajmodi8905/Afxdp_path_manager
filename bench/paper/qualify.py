#!/usr/bin/env python3
"""Qualify the integrated measurement path; these are not final paper points."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_point import ROOT, RUNNERS
from contract import onvm_frame_limit_evidence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--sizes",default="64,1518")
    parser.add_argument("--rate-pps",type=int,default=100000)
    parser.add_argument("--duration",type=int,default=5)
    parser.add_argument("--resume",action="store_true")
    args=parser.parse_args()
    if os.geteuid()!=0: parser.error("hardware qualification requires root")
    output=args.output.resolve()
    if (ROOT/"bench/results").resolve() not in output.parents:
        parser.error("output must be under repository benchmark results")
    if output.exists() and not args.resume: parser.error("choose a new qualification output directory")
    sizes=[int(item) for item in args.sizes.split(',')]
    if any(size<64 or size>1518 for size in sizes): parser.error("invalid frame size")
    output.mkdir(parents=True,exist_ok=True)
    status={"capacity_claim":False,"final_benchmarks_completed":0,
            "planned_points":len(sizes)*len(RUNNERS),"passed_points":0,"unsupported_points":0,"points":[]}
    status_path=output/"qualification-status.json"
    status_path.write_text(json.dumps(status,indent=2)+'\n')
    for variant in RUNNERS:
        for size in sizes:
            directory=output/variant/f"frame-{size}"
            directory.parent.mkdir(parents=True,exist_ok=True)
            log_path=directory.parent/f"frame-{size}.log"
            print(f"qualifying {variant} {size}B",flush=True)
            exitcode=0
            if not (args.resume and (directory/"point.json").exists()):
                with log_path.open('w') as log:
                    process=subprocess.run([sys.executable,str(ROOT/"bench/paper/run_point.py"),
                        "--variant",variant,"--frame-size",str(size),"--offered-pps",str(args.rate_pps),
                        "--duration",str(args.duration),"--repetition","1","--output",str(directory)],
                        stdout=log,stderr=subprocess.STDOUT)
                exitcode=process.returncode
            point=json.loads((directory/"point.json").read_text()) if (directory/"point.json").exists() else {}
            accepted=(exitcode==0 and point.get('correctness_pass') is True and
                      point.get('generator_rate_pass') is True and point.get('zero_loss') is True and
                      point.get('cleanup_verified') is True)
            unsupported=onvm_frame_limit_evidence(directory) if not accepted else None
            status['points'].append({'variant':variant,'frame_size':size,'passed':accepted,
                                     'unsupported':unsupported,
                                     'exitcode':exitcode,'directory':str(directory),'log':str(log_path)})
            status['passed_points']+=int(accepted)
            status['unsupported_points']+=int(unsupported is not None)
            status_path.write_text(json.dumps(status,indent=2)+'\n')
            print(f"qualification {'PASS' if accepted else 'UNSUPPORTED' if unsupported else 'FAIL'}: {variant} {size}B; "
                  f"{status['passed_points']}/{status['planned_points']}",flush=True)
            if not accepted and not unsupported:
                print(log_path.read_text()[-6000:],flush=True)
                return 1
    status['passed']=True
    status_path.write_text(json.dumps(status,indent=2)+'\n')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
