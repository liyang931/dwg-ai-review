"""Public synthetic *scenario-level* screening benchmark.

Expected labels are fixed by construction, not the checker output. Width
threshold=900 mm; egress threshold=25 m is a legacy checker test parameter,
not a claim about GB applicability. Unknown positives count as misses.
"""
import argparse
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import ezdxf

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def create_case(case, path):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = case.get("units", 4)
    for name in ("WALL", "ROOM", "EXIT"):
        doc.layers.new(name)
    model = doc.modelspace()
    kind = case["kind"]
    angle = math.radians(case.get("rotation", 0))
    dx, dy = case.get("offset", [0, 0])

    def point(x, y):
        return (dx + x*math.cos(angle) - y*math.sin(angle),
                dy + x*math.sin(angle) + y*math.cos(angle))

    def line(a, b):
        if case.get("polyline"):
            model.add_lwpolyline([point(*a), point(*b)], dxfattribs={"layer":"WALL"})
        else:
            model.add_line(point(*a), point(*b), dxfattribs={"layer":"WALL"})

    if kind == "door":
        width = case["width"]
        line((0, 0), (1000, 0))
        line((1000+width, 0), (3000+width, 0))
        if case.get("marker"):
            block = doc.blocks.new("M0921")
            block.add_line((0,0),(10,0))
            model.add_blockref("M0921", point(1000+width/2, 0))
    elif kind == "corridor":
        line((0,0),(5000,0))
        line((0,case["width"]),(5000,case["width"]))
    elif kind == "egress":
        s = case["side"]
        vertices = [(0,0),(s,0),(s,s),(0,s)]
        model.add_lwpolyline(vertices, close=not case.get("open",False),
                             dxfattribs={"layer":"ROOM"})
        if not case.get("no_exit"):
            for vertex in vertices:
                model.add_point(vertex, dxfattribs={"layer":"EXIT"})
    elif kind != "empty":
        raise ValueError("unknown synthetic fixture kind")
    doc.saveas(path)


def execute(case, path, engine_root):
    egress = case["kind"] == "egress"
    script = "check_egress_distance.py" if egress else "check_clear_width.py"
    args = (["--category","甲类","--fire-rating","一级","--floors","多层"]
            if egress else ["--min-width","900"])
    try:
        p = subprocess.run([sys.executable, str(engine_root/"scripts"/script),
                            str(path), *args, "--json"], capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        data = json.loads(p.stdout)
        state = data.get("screening_status")
        if p.returncode not in (0,1,2) or state not in ("FLAG","NO_FLAG","UNKNOWN"):
            return "ERROR"
        if data.get("compliance_status") != "UNKNOWN":
            return "UNSAFE_CERTIFICATION"
        if p.returncode != {"FLAG":1,"NO_FLAG":0,"UNKNOWN":2}[state]:
            return "ERROR"
        return state
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return "ERROR"


def metrics(rows):
    pos = [r for r in rows if r["expected"] == "FLAG"]
    neg = [r for r in rows if r["expected"] == "NO_FLAG"]
    uncertain = [r for r in rows if r["expected"] == "UNKNOWN"]
    tp = sum(r["actual"] == "FLAG" for r in pos)
    fp = sum(r["actual"] == "FLAG" for r in neg)
    fn = len(pos)-tp
    tn = sum(r["actual"] == "NO_FLAG" for r in neg)
    # Unknown/error on negative does not count as a true negative.
    return {"scenarios":len(rows), "positive":len(pos), "negative":len(neg),
            "expected_unknown":len(uncertain), "tp":tp,"fp":fp,"fn":fn,"tn":tn,
            "precision_on_labeled_positive_negative":tp/(tp+fp) if tp+fp else None,
            "recall_including_unknown_misses":tp/len(pos) if pos else None,
            "negative_no_flag_rate":tn/len(neg) if neg else None,
            "unknown_rate":sum(r["actual"] == "UNKNOWN" for r in rows)/len(rows)
                           if rows else None,
            "unknown_input_handling":sum(r["actual"]=="UNKNOWN" for r in uncertain),
            "miss_ids":[r["id"] for r in pos if r["actual"]!="FLAG"]}


def run(engine_root):
    cases = json.loads((HERE/"synthetic_cases.json").read_text(encoding="utf-8"))
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            p = Path(tmp)/(case["id"]+".dxf")
            create_case(case,p)
            rows.append({"id":case["id"],"expected":case["expected"],
                         "actual":execute(case,p,engine_root),
                         "known_gap":case.get("known_gap",False)})
    return {"metrics":metrics(rows),"cases":rows}


def violations(report):
    # No new regression on the declared supported cases; known limitations
    # remain visible in metrics and cannot hide crashes or unsafe outputs.
    return [r["id"] for r in report["cases"]
            if r["actual"] in ("ERROR","UNSAFE_CERTIFICATION")
            or (r["actual"] != r["expected"]
                and not (r["known_gap"] and r["expected"]=="FLAG"
                         and r["actual"] in ("UNKNOWN","NO_FLAG")))]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine-root",type=Path,default=ROOT)
    parser.add_argument("--baseline-root",type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--gate",action="store_true")
    args = parser.parse_args(argv)
    current = run(args.engine_root.resolve())
    report = {"current":current,"release_gate_violations":violations(current)}
    if args.baseline_root:
        baseline = run(args.baseline_root.resolve())
        report["baseline"] = baseline
        report["newly_detected"] = [r["id"] for r,b in zip(current["cases"],baseline["cases"])
                                    if r["expected"]=="FLAG" and r["actual"]=="FLAG"
                                    and b["actual"]!="FLAG"]
        report["regressions"] = [r["id"] for r,b in zip(current["cases"],baseline["cases"])
                                 if b["actual"]==b["expected"] and r["actual"]!=r["expected"]]
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    print(serialized)
    if args.output:
        args.output.write_text(serialized+"\n",encoding="utf-8")
    return int(args.gate and bool(report["release_gate_violations"] or report.get("regressions")))


if __name__ == "__main__":
    sys.exit(main())
