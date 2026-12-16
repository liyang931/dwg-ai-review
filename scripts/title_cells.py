"""Calibrated spatial title extraction from explicitly declared sheet frames.

A calibration is a caller-supplied observation, not an approval manifest.
No automatic frame discovery or claims of complete sheet inventory.
Coordinates are drawing/layout units; no engineering unit conversion.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from itertools import chain, combinations

from ezdxf.xclip import XClip
from shapely.geometry import Polygon
from title_inventory import FIELDS, TAGS, tag_key, normalize, parse_value, LABEL_RE
from dwg_common import load_dxf, opaque_hint

MAX_FRAMES = 100
MAX_VISITS = 100000
MAX_DEPTH = 16
MAX_RECORDS_PER_CELL = 12
MAX_CALIBRATION_BYTES = 1024*1024


def require(ok,message):
    if not ok:
        raise ValueError(message)


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def identifier(v):
    return isinstance(v,str) and 0<len(v)<=100 and v==v.strip()


def point(v):
    require(isinstance(v,list) and len(v)==2
            and all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=1e12 for x in v),
            "invalid frame point")
    return tuple(v)


def rect(v):
    require(isinstance(v,list) and len(v)==4
            and all(type(x) in (float,int) and math.isfinite(x) and 0<=x<=1 for x in v)
            and v[0]<v[2] and v[1]<v[3],"invalid normalized cell bounds")
    return tuple(v)


def overlap(a,b):
    return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])


def calibrate(doc,spec):
    require(isinstance(spec,dict),"calibration must be an object")
    templates=spec.get("templates")
    frames=spec.get("frames")
    require(isinstance(templates,dict) and 0<len(templates)<=100,"invalid templates")
    require(isinstance(frames,list) and 0<len(frames)<=MAX_FRAMES,"invalid frames")
    cells={}
    for name,t in templates.items():
        require(identifier(name) and isinstance(t,dict) and set(t)==set(FIELDS),"invalid field template")
        boxes={}
        for field,record in t.items():
            require(isinstance(record,dict) and set(record)=={"label","value"},"invalid cell pair")
            for role in ("label","value"):
                boxes[(field,role)]=rect(record[role])
        require(not any(overlap(a,b) for a,b in combinations(boxes.values(),2)),
                "overlapping template cells")
        cells[name]=boxes
    known={layout.name for layout in doc.layouts}
    result=[]
    ids=set()
    for frame in frames:
        require(isinstance(frame,dict),"invalid frame")
        fid,layout,name=(frame.get(k) for k in ("frame_id","layout","template"))
        require(all(identifier(v) for v in (fid,layout,name))
                and fid not in ids and layout in known and name in cells,
                "unknown layout/template or duplicate frame ID")
        ids.add(fid)
        o,x,y=(point(frame.get(k)) for k in ("origin","x_corner","y_corner"))
        u=(x[0]-o[0],x[1]-o[1]); v=(y[0]-o[0],y[1]-o[1])
        lu,lv=math.hypot(*u),math.hypot(*v)
        require(lu>1e-6 and lv>1e-6 and
                abs(u[0]*v[0]+u[1]*v[1])<=1e-8*lu*lv,"frame must be nondegenerate and rectangular")
        det=u[0]*v[1]-u[1]*v[0]
        require(abs(det)>1e-12,"degenerate frame")
        poly=Polygon([o,x,(x[0]+v[0],x[1]+v[1]),y])
        require(poly.is_valid and poly.area>0,"invalid frame polygon")
        for other in result:
            require(other["layout"]!=layout or not poly.intersection(other["polygon"]).area>0,
                    "overlapping declared frames in layout")
        result.append({"frame_id":fid,"layout":layout,"template":name,
            "origin":o,"u":u,"v":v,"det":det,"polygon":poly,"cells":cells[name],
            "hits":{k:[] for k in cells[name]},"overflow":set()})
    return result


def world_anchor(entity, matrices):
    kind=entity.dxftype()
    if tuple(entity.dxf.extrusion)!=(0,0,1):
        raise ValueError("nonplanar text extrusion")
    if kind=="MTEXT":
        p=entity.dxf.insert
    else:
        align,p1,p2=entity.get_placement()
        if align.name in ("ALIGNED","FIT"):
            raise ValueError("two-anchor text placement unsupported")
        p=p1
    for matrix in reversed(matrices):
        p=matrix.transform(p)
    if not all(math.isfinite(a) for a in p) or abs(p.z)>1e-8:
        raise ValueError("nonplanar or invalid text anchor")
    return (p.x,p.y)


def content(entity):
    kind=entity.dxftype()
    if kind=="MTEXT":
        return entity.plain_text()
    if kind=="ATTRIB" and entity.has_embedded_mtext_entity:
        return entity.plain_mtext()
    return entity.dxf.text


def extract_cells(doc,spec):
    frames=calibrate(doc,spec)
    by_layout={}
    for frame in frames:
        by_layout.setdefault(frame["layout"],[]).append(frame)
    notes=[]
    visits=0

    def note(reason):
        if reason not in notes and len(notes)<100:
            notes.append(reason)

    def collect(entity,layout,path,matrices):
        if entity.dxftype()=="ATTRIB" and entity.dxf.flags & 1:
            return
        # Do not pretend an insertion anchor is a rendered glyph boundary.
        try:
            p=world_anchor(entity,matrices)
        except (ValueError,ArithmeticError):
            note("unresolved text placement")
            return
        raw=str(content(entity))
        if not raw.strip():
            return
        for frame in by_layout[layout]:
            o,u,v,det=(frame[k] for k in ("origin","u","v","det"))
            dx,dy=p[0]-o[0],p[1]-o[1]
            a,b=(dx*v[1]-dy*v[0])/det,(u[0]*dy-u[1]*dx)/det
            for key,(left,bottom,right,top) in frame["cells"].items():
                if left<a<right and bottom<b<top:
                    hits=frame["hits"][key]
                    if len(hits)>=MAX_RECORDS_PER_CELL:
                        frame["overflow"].add(key)
                        continue
                    hits.append({"handle":entity.dxf.handle,"entity_type":entity.dxftype(),
                                 "raw":raw[:512],"truncated":len(raw)>512,
                                 "layout":layout,"insert_path":list(path),
                                 "anchor_xy":list(p),"normalized_anchor":[a,b]})

    def walk(entities,layout,path,matrices,ancestors):
        nonlocal visits
        for e in entities:
            visits+=1
            if visits>MAX_VISITS:
                raise ValueError("entity visit budget exceeded")
            kind=e.dxftype()
            hint = opaque_hint(e)
            if hint:
                note(hint)
                continue
            if kind=="ACAD_PROXY_ENTITY":
                note("unresolved proxy entity")
            if kind in ("TEXT","MTEXT","ATTRIB"):
                collect(e,layout,path,matrices)
            if kind!="INSERT":
                continue
            name=e.dxf.name
            block=e.block()
            if (len(path)>=MAX_DEPTH or name.casefold() in ancestors or block is None
                    or block.block_record.is_xref or e.dxf.row_count!=1
                    or e.dxf.column_count!=1 or XClip(e).has_clipping_path
                    or tuple(e.dxf.extrusion)!=(0,0,1)):
                note("unresolved block instance")
                continue
            if not all(math.isfinite(n) and n!=0 for n in (e.dxf.xscale,e.dxf.yscale,e.dxf.zscale)):
                note("invalid block scale")
                continue
            new_path=path+({"insert_handle":e.dxf.handle,"block_name":name},)
            # Attached ATTRIB coordinates are in the parent coordinate system;
            # applying this INSERT's matrix again would double-transform them.
            walk(e.attribs,layout,new_path,matrices,ancestors)
            try:
                matrix=e.matrix44()
            except (ValueError,ArithmeticError):
                note("unresolved block matrix")
                continue
            walk(block,layout,new_path,matrices+(matrix,),ancestors+(name.casefold(),))

    try:
        for layout in doc.layouts:
            if layout.name in by_layout:
                walk(layout,layout.name,(),(),())
    except (ValueError,RecursionError) as exc:
        note(str(exc))
    output=[]
    for frame in frames:
        fields={}
        evidence={}
        for field in FIELDS:
            labels,values=(frame["hits"][(field,k)] for k in ("label","value"))
            value=None
            reason="unresolved_or_ambiguous_cell"
            if (len(labels)==len(values)==1 and not labels[0]["truncated"] and not values[0]["truncated"]
                    and not any((field,k) in frame["overflow"] for k in ("label","value"))):
                label=normalize(labels[0]["raw"]).rstrip(":：").strip()
                raw=normalize(values[0]["raw"])
                if TAGS.get(tag_key(label))==field and tag_key(raw) not in TAGS and not LABEL_RE.fullmatch(raw):
                    value=parse_value(field,raw)
                    if value is not None:
                        reason="candidate"
            fields[field]=value
            evidence[field]={"status":reason,"label_cell":labels,"value_cell":values,
                             "label_bounds":frame["cells"][(field,"label")],
                             "value_bounds":frame["cells"][(field,"value")]}
        output.append({"frame_id":frame["frame_id"],"layout":frame["layout"],
                       "template":frame["template"],"fields":fields,"evidence":evidence,
                       "status":"CANDIDATE_COMPLETE" if all(fields.values()) else "PARTIAL"})
    recognized=sum(v is not None for row in output for v in row["fields"].values())
    return {"screening_status":"UNKNOWN","compliance_status":"UNKNOWN",
            "inventory_complete":False,"frames":output,"declared_frame_count":len(output),
            "recognized_fields":recognized,"declared_field_slots":len(output)*len(FIELDS),
            "coverage_basis":"caller-declared frames; candidate text anchors, not validated sheet inventory",
            "reasons":notes}


def run(drawing,calibration):
    require(calibration.stat().st_size<=MAX_CALIBRATION_BYTES,"calibration too large")
    data=calibration.read_bytes()
    spec=json.loads(data.decode("utf-8"))
    h=digest(drawing)
    require(isinstance(spec,dict) and spec.get("drawing_sha256")==h,
            "calibration drawing digest mismatch")
    result=extract_cells(load_dxf(str(drawing)),spec)
    require(digest(drawing)==h,"drawing changed during extraction")
    result["drawing_sha256"]=h
    result["calibration_sha256"]=hashlib.sha256(data).hexdigest()
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("drawing",type=Path)
    p.add_argument("--calibration",type=Path,required=True)
    p.add_argument("--json",action="store_true")
    args=p.parse_args(argv)
    try:
        result=run(args.drawing,args.calibration)
    except (OSError,ValueError,TypeError,ArithmeticError) as exc:
        result={"screening_status":"UNKNOWN","compliance_status":"UNKNOWN",
                "reason":"calibration_or_extraction_failed","frames":[]}
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 2

if __name__=="__main__":
    sys.exit(main())
