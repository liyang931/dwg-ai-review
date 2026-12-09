"""Local, deterministic SVG evidence card for a width screening candidate.

Not a full CAD drawing or independent geometric adjudicator. The CLI reruns
the existing checker on the specified DXF instead of trusting agent-made JSON.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)
HERE = Path(__file__).resolve().parent


def node(parent, tag, **attrs):
    return ET.SubElement(parent, "{"+SVG+"}"+tag,
                         {k.replace("_","-"):str(v) for k,v in attrs.items()})


def label(parent, x, y, value, **attrs):
    n = node(parent,"text",x=x,y=y,**attrs)
    n.text = str(value)
    return n


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def render_candidate(candidate, threshold, drawing_sha256):
    """Render source endpoints with uniform scaling and an explicit y flip."""
    sources = candidate["source_segments"]
    if len(sources) != 2:
        raise ValueError("expected exactly two source segments")
    points = []
    for source in sources:
        if not source.get("handle") or len(source["endpoints_xy_mm"]) != 2:
            raise ValueError("missing source locator")
        for p in source["endpoints_xy_mm"]:
            if len(p)!=2 or not all(type(v) in (int,float) and math.isfinite(v) for v in p):
                raise ValueError("invalid coordinates")
            points.append(p)
    value = candidate["measured_mm"]
    if not all(type(v) in (int,float) and math.isfinite(v) and v>0
               for v in (value,threshold)):
        raise ValueError("invalid measurements")
    if type(candidate.get("below_min_width")) is not bool or candidate["below_min_width"] != (value<threshold):
        raise ValueError("inconsistent screening flag")
    if len(drawing_sha256)!=64 or any(c not in "0123456789abcdef" for c in drawing_sha256):
        raise ValueError("invalid drawing digest")
    xmin,xmax=min(p[0] for p in points),max(p[0] for p in points)
    ymin,ymax=min(p[1] for p in points),max(p[1] for p in points)
    span=max(xmax-xmin,ymax-ymin)
    if not math.isfinite(span) or span<=0:
        raise ValueError("invalid extent")
    scale=min(660/max(xmax-xmin,1e-9),230/max(ymax-ymin,1e-9))
    def xy(p):
        return (50+(p[0]-xmin)*scale, 125+(ymax-p[1])*scale)

    root=ET.Element("{"+SVG+"}svg",{"viewBox":"0 0 760 480","width":"760","height":"480",
                                   "role":"img"})
    node(root,"title").text="CAD width candidate evidence — not a full drawing"
    node(root,"metadata").text=json.dumps({"source_sha256":drawing_sha256,
        "candidate":candidate,"threshold_mm":threshold,
        "compliance_status":"UNKNOWN"},ensure_ascii=False,sort_keys=True,allow_nan=False)
    node(root,"rect",width=760,height=480,fill="#ffffff")
    label(root,24,30,"WIDTH SCREENING / CANDIDATE ONLY",font_size=17,font_weight="bold",fill="#18212b")
    flag=candidate["below_min_width"]
    label(root,24,60,f"Geometric value: {value:.8g} mm | test threshold: {threshold:.8g} mm",
          font_size=15,fill="#18212b")
    label(root,24,83,"FLAG — review required" if flag else "NO FLAG in supported scope",
          font_size=14,fill="#b42318" if flag else "#344054")
    for idx, source in enumerate(sources):
        a,b=map(xy,source["endpoints_xy_mm"])
        line=node(root,"line",x1=a[0],y1=a[1],x2=b[0],y2=b[1],
                  stroke="#344054",stroke_width=4,stroke_linecap="round")
        path = source.get("insert_path", [])
        lineage = "/".join(str(item["insert_handle"]) for item in path)
        locator = (lineage + "/" if lineage else "") + str(source["handle"])
        node(line,"title").text=f"Source {idx+1}: {locator}; segment {source.get('segment_index')}"
        for x,y in (a,b):
            node(root,"circle",cx=x,cy=y,r=3,fill="#667085")
        label(root,24,385+idx*19,
              f"Source {idx+1}: {locator[:55]}, segment {source.get('segment_index')}",
              font_size=12,fill="#344054")
    # Highlight actual gap midpoint when present; never invent a dimension
    # arrow for corridor pairs whose measurement endpoints are not recorded.
    mid=candidate.get("midpoint")
    if isinstance(mid,list) and len(mid)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in mid):
        x,y=xy(mid)
        node(root,"circle",cx=x,cy=y,r=7,fill="none",stroke="#b42318",stroke_width=2)
        node(root,"line",x1=x-10,y1=y,x2=x+10,y2=y,stroke="#b42318",stroke_width=1)
    label(root,24,428,"Selected source segments only; not a full CAD view or effective clear width.",
          font_size=12,fill="#475467")
    label(root,24,451,"DXF SHA-256: "+drawing_sha256,font_size=11,fill="#475467")
    label(root,24,469,"Engineering compliance: UNKNOWN",font_size=12,fill="#475467")
    return ET.tostring(root,encoding="unicode",xml_declaration=False)


def build(drawing, threshold, kind, index, wall_layer):
    if drawing.suffix.lower()!=".dxf" or not drawing.is_file() or drawing.stat().st_size>50*1024*1024:
        raise ValueError("expected local DXF <= 50 MiB")
    before=sha256_file(drawing)
    p=subprocess.run([sys.executable,str(HERE/"check_clear_width.py"),str(drawing),
                      f"--min-width={threshold}",f"--wall-layer={wall_layer}","--json"],
                     capture_output=True,encoding="utf-8",timeout=45,
                     env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if p.returncode not in (0,1) or before!=sha256_file(drawing):
        raise ValueError("checker unavailable or input changed")
    data=json.loads(p.stdout)
    if data.get("compliance_status")!="UNKNOWN":
        raise ValueError("invalid checker output")
    candidates=data["doors" if kind=="door" else "corridors"]
    if not 0<=index<len(candidates):
        raise ValueError("candidate index not found")
    return render_candidate(candidates[index],threshold,before)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--min-width",type=float,required=True)
    parser.add_argument("--kind",choices=("door","corridor"),default="door")
    parser.add_argument("--index",type=int,default=0,help="zero-based checker candidate index")
    parser.add_argument("--wall-layer",default="WALL")
    args=parser.parse_args(argv)
    try:
        if args.output.suffix.lower()!=".svg":
            raise ValueError("output must be .svg")
        svg=build(args.drawing.resolve(),args.min_width,args.kind,args.index,args.wall_layer)
        with args.output.open("x",encoding="utf-8") as fp:
            fp.write(svg)
        return 0
    except (OSError,ValueError,KeyError,TypeError,IndexError,subprocess.TimeoutExpired) as exc:
        print("Evidence render failed: "+str(exc),file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
