"""Read-only first pass on exact files, before anyone has issued a case manifest."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import io
import json
import math
from pathlib import Path
import re
import statistics
import warnings
import zipfile

from owner_review import DISCLAIMER, VERSION, _row, _state, serial
from owner_sources import (CAD_LIMIT, XLSX_LIMIT, FIELDS, InputError, _xref_issues, canonical,
                           checked, local_bytes, norm, sha)

MAX_NATIVE = 48 * 1024 * 1024
SUFFIXES = {".dwg", ".dxf", ".xlsx"}
META_ALIASES = {
    "图号": "drawing", "图纸编号": "drawing", "楼层": "floor",
    "轴线": "axes", "轴线范围": "axes", "发行批次": "issue", "图纸发行批次": "issue",
    "版本": "revision", "修订": "revision", "修订号": "revision",
}
META = re.compile(r"(?P<key>" + "|".join(META_ALIASES) + r")\s*[:=]\s*(?P<value>.{1,70})\Z")
PARAMS = {name: kind for name, (kind, dimension) in FIELDS.items() if dimension is not None}
PROPERTY = "|".join(PARAMS)
OBJECT_PATTERN = r"[A-Za-z][A-Za-z0-9_.+/-]{1,39}"
VALUE_PATTERN = r"[+-]?(?:[0-9]{1,14}(?:\.[0-9]{0,8})?|\.[0-9]{1,8})"
NOTE = re.compile(r"(?:[\u3400-\u9fff]{1,20}\s+)?(?P<object>" + OBJECT_PATTERN +
                  r")\s*(?:[|:：,，；]\s*|\s+)"
                  r"(?P<field>" + PROPERTY + r")(?:\s*[:=]\s*|\s+)(?P<amount>" + VALUE_PATTERN +
                  r")\s*(?P<unit>[^\s;；]{1,14})\Z")
FIELD_HEADER = re.compile(r"(?P<field>" + PROPERTY + r")\s*(?:\((?P<unit>[^()\s]{1,14})\))?\Z")
VALUE = re.compile(r"(?P<amount>" + VALUE_PATTERN + r")\s*(?P<unit>[^\s;；]{0,14})\Z")
ID_HEADER = {"设备编号", "对象编号", "设备代号", "设备标号", "设备位号"}
BOOK_HEADERS = {"object": ID_HEADER | {"对象代号"}, "name": {"项目名称", "清单名称"},
                "feature": {"项目特征", "项目特征描述"}, "unit": {"单位", "计量单位"},
                "quantity": {"工程量", "数量", "清单量"}}
BOOK_ISSUE = {"发行批次", "图纸发行批次", "对应图纸批次"}
HANDLE = re.compile(r"[0-9A-Fa-f]{1,16}\Z")


def _norm(value):
    try:
        return norm(value)
    except InputError:
        return ""


def _label(ent):
    typ = ent.dxftype()
    if typ not in {"TEXT", "MTEXT"} or ent.dxf.get("invisible", 0):
        return None
    turn = getattr(ent.dxf, "rotation", 0) if typ == "TEXT" else ent.get_rotation()
    # A rotated, multiline or transformed table has its own registration problem.
    if abs(float(turn) % 360) >= 1e-5:
        return None
    value = ent.dxf.text if typ == "TEXT" else ent.plain_text()
    if not value or len(value) > 180 or "\n" in value or "\r" in value:
        return None
    clean = _norm(value)
    if not clean:
        return None
    x,y = float(ent.dxf.insert[0]), float(ent.dxf.insert[1])
    h = float(ent.dxf.get("height", 1)) if typ == "TEXT" else float(ent.dxf.char_height)
    handle = ent.dxf.get("handle")
    if not all(math.isfinite(n) and abs(n) < 1e10 for n in (x, y, h)) or h <= 0 or \
            not isinstance(handle, str) or not HANDLE.fullmatch(handle):
        return None
    return {"x": x, "y": y, "h": h, "handle": handle, "layer": ent.dxf.layer, "raw": value, "text": clean}


def _can_id(value):
    # Never interpret a generic numeric Bill code as a device.
    if not re.fullmatch(OBJECT_PATTERN,value) or not any(c.isdigit() for c in value):
        return None
    return value.upper()


def _bands(items):
    if not items:
        return [], 0
    h = statistics.median(c["h"] for c in items)
    rows = []
    for item in sorted(items, key=lambda c: (-c["y"], c["x"], c["handle"])):
        if not rows or rows[-1][0]["y"] - item["y"] > 0.38*h:
            rows.append([])
        rows[-1].append(item)
    return rows, h


def _table(items, ambiguous, deferred):
    """Exact horizontal text-cell candidates, no layer or title template."""
    bands, h = _bands(items)
    for i, row in enumerate(bands):
        keys = [c for c in row if c["text"] in ID_HEADER]
        headers = [(c, FIELD_HEADER.fullmatch(c["text"])) for c in row]
        headers = [(c,m) for c,m in headers if m]
        if len(keys) != 1 or not headers or len(headers) > 4:
            continue
        h = statistics.median([keys[0]["h"], *(c["h"] for c, _ in headers)])
        id_col = keys[0]["x"]
        xs = [id_col] + [c["x"] for c, _ in headers]
        if min(abs(x - y) for p,x in enumerate(xs) for y in xs[p+1:]) <= 1.3*h:
            continue
        tol = min(min(abs(x-y) for p,x in enumerate(xs) for y in xs[p+1:])*0.22, 1.25*h)

        def row_id(cells):
            found=[c for c in cells if abs(c["x"]-id_col)<=tol and _can_id(c["text"])]
            return found[0] if len(found)==1 else None

        def values_at(cells, header):
            return [c for c in cells if abs(c["x"]-header["x"])<=tol]

        def read_value(c, header):
            value=VALUE.fullmatch(c["text"])
            if not value:
                return None
            tail,head=value["unit"],header["unit"]
            if not (head or tail) or head and tail and head!=tail:
                return "unit_pending"
            try:
                canonical(value["amount"],head or tail,FIELDS[header["field"]][1])
            except InputError:
                return "unit_pending"
            return value["amount"],head or tail

        def corroborated_columns(cells):
            common=set()
            for header,m in headers:
                values=values_at(cells,header)
                # Two numeric readings may establish a column's presence,
                # not the meaning or the correct value of that cell.
                if values and len(values)<=6 and all(isinstance(read_value(v,m),tuple) for v in values):
                    common.add(header["handle"])
            return common

        prev_y = row[0]["y"]
        body=bands[i+1:i+41]
        cadence=None
        seen=set()
        for j,next_row in enumerate(body):
            if any(x["text"] in ID_HEADER for x in next_row):
                break
            device=row_id(next_row)
            if device is None:
                break
            gap=prev_y-next_row[0]["y"]
            if cadence is not None:
                if abs(gap-cadence) > 0.65*h or _can_id(device["text"]) in seen:
                    deferred.add("cold_table_spacing_unproved")
                    break
            elif gap > 4.5*h:
                # Never jump over a line or extend a dense table into a
                # distant fragment. A wider stride needs a header and two
                # distinct, immediately adjacent aligned item rows.
                look=body[j+1] if j==0 and len(body)>1 else None
                one=corroborated_columns(next_row)
                next_device=row_id(look) if look else None
                gap2=next_row[0]["y"]-look[0]["y"] if look else None
                if (gap>7.5*h or not next_device or any(c["text"] in ID_HEADER for c in look)
                        or _can_id(device["text"])==_can_id(next_device["text"])
                        or not (4.5*h < gap2 <= 7.5*h) or abs(gap2-gap)>0.65*h
                        or not (one & corroborated_columns(look))):
                    deferred.add("cold_table_spacing_unproved")
                    break
                cadence=gap
            for header, m in headers:
                values=values_at(next_row,header)
                if len(values) != 1:
                    if len(values)>1 and len(ambiguous)<30:
                        ambiguous.append((device,header,m["field"],"cold_table_cell_ambiguous",values[:6]))
                    continue
                value=read_value(values[0],m)
                if not value:
                    continue
                if value=="unit_pending":
                    if len(ambiguous)<30:
                        ambiguous.append((device,header,m["field"],"cold_table_unit_not_proven",values))
                    continue
                yield device, values[0], header, m["field"], *value
            seen.add(_can_id(device["text"]))
            prev_y = next_row[0]["y"]


def _cad(root, name, ext):
    info, candidates, hints = {"file": name, "issues": []}, [], set()
    try:
        limit=MAX_NATIVE if ext==".dwg" else CAD_LIMIT
        raw = local_bytes(root,name,{ext},limit,size_reason="cold_selected_file_too_large")
        info["sha256"] = sha(raw)
        if ext == ".dwg":
            info["issues"] = ["native_dwg_semantics_pending"]
            return info, candidates, hints
        checked(not raw.startswith(b"AutoCAD Binary DXF"), "binary_dxf_pending")
        import ezdxf
        from ezdxf.entities import DXFTagStorage
        from ezdxf.filemanagement import dxf_stream_info
        codec = dxf_stream_info(io.StringIO(raw.decode("latin1"))).encoding
        d = ezdxf.read(io.StringIO(raw.decode(codec)))
        checked(len(d.entitydb) <= 45000 and len(d.layouts) <= 7, "cold_drawing_budget")
        opaque = any((isinstance(e, DXFTagStorage) or
                      e.dxftype().startswith(("TCH","ACAD_PROXY","AEC")))
                     for e in d.entitydb.values() if e.is_alive)
        opaque = opaque or any(("PROXY" in c.dxf.name.upper() or
                                c.dxf.name.upper().startswith(("TCH","AEC"))) for c in d.classes)
        global_counts = Counter()
        layout_info = []
        for layout in d.layouts:
            checked(len(layout) <= 18000, "cold_layout_budget")
            blockers = _xref_issues(d, layout)
            if opaque:
                blockers.add("opaque_entities_not_resolved")
            text = []
            for e in layout:
                if e.dxftype() not in {"MTEXT","TEXT"}:
                    continue
                layer = d.layers.get(getattr(e.dxf,"layer","0"))
                if not layer.is_on() or layer.is_frozen():
                    continue
                selected = _label(e)
                if selected is not None:
                    text.append(selected)
            checked(len(text) <= 3000, "cold_text_budget")
            meta = defaultdict(set)
            for c in text:
                match = META.fullmatch(c["text"])
                if match:
                    meta[META_ALIASES[match["key"]]].add(match["value"])
            m = {k: next(iter(v)) for k,v in meta.items() if len(v) == 1}
            if "issue" in m:
                hints.add(m["issue"])
            if any(len(vals)>1 for k,vals in meta.items() if k in ("drawing","issue","floor","axes")):
                blockers.add("multiple_title_scope_values")
            info_line = dict(layout=layout.name, **m, issues=sorted(blockers), text_scanned=len(text))
            info_line["recognized_fields"] = 0

            def locate(c, unit, origin, id_cell=None, header=None):
                loc = {"file": name, "sha256": info["sha256"], "layout": layout.name,
                       "xy": [round(c["x"],4),round(c["y"],4)], "handle": c["handle"], "layer": c["layer"],
                       **m, "method": origin, "observed_text": c["raw"], "observed_unit": unit}
                if id_cell is not None:
                    loc["object_cell_handle"] = id_cell["handle"]
                    loc["unit_header_handle"] = header["handle"]
                    loc["observed_object_text"] = id_cell["raw"]
                    loc["observed_header_text"] = header["raw"]
                return loc

            def save(c, symbol, field, value, unit, origin, id_cell=None, header=None):
                obj = _can_id(symbol)
                if obj is None:
                    return
                try:
                    n, _, u = canonical(value, unit, FIELDS[field][1])
                except InputError:
                    global_counts["unsupported_values"] += 1
                    return
                loc = locate(c,unit,origin,id_cell,header)
                candidates.append({"object":obj,"field":FIELDS[field][0],"value":n,"unit":u,"source":loc,
                                   "contaminated":bool(blockers)})
                info_line["recognized_fields"] += 1
                checked(len(candidates) <= 120, "cold_candidate_budget")

            for c in text:
                match = NOTE.fullmatch(c["text"])
                if match:
                    save(c, match["object"], match["field"], match["amount"], match["unit"], "ordinary_parameter_note")
            ambiguous=[]; deferred=set()
            for id_cell,c,header,field,value,unit in _table(text,ambiguous,deferred):
                save(c,id_cell["text"],field,value,unit,"horizontal_equipment_table",id_cell,header)
            info_line["issues"]=sorted(blockers|deferred)
            info_line["ambiguous_cells"]=[
                {"object":_can_id(a["text"]), "reason":why,"field":FIELDS[f][0],
                 "evidence":[locate(x,None,"horizontal_equipment_table",a,h) for x in vals]}
                for a,h,f,why,vals in ambiguous]
            layout_info.append(info_line)
        info.update(layouts=layout_info, unsupported_values=global_counts["unsupported_values"])
    except InputError as exc:
        info["issues"].append(str(exc)); candidates, hints = [], set()
        if str(exc)=="cold_selected_file_too_large":
            info["reading_limit_bytes"]=limit
    except Exception:
        info["issues"].append("cold_dxf_not_readable"); candidates, hints = [], set()
    return info, candidates, hints


def _drawing_out(sources, observations):
    result, groups = [], defaultdict(list)
    for s in sources:
        for problem in s.get("issues", []):
            result.append(_row("PENDING","COLD_DRAWING_SOURCE_PENDING", evidence=[s], reason=problem))
        for part in s.get("layouts", []):
            for a in part.get("ambiguous_cells",[]):
                result.append(_row("PENDING","COLD_TABLE_AMBIGUOUS",object_id=a["object"],
                                   evidence=a["evidence"],reason=a["reason"],field=a["field"]))
            if part["issues"] and (part["text_scanned"] or part["issues"] != ["opaque_entities_not_resolved"]):
                result.append(_row("PENDING","COLD_DRAWING_SOURCE_PENDING",
                                   evidence=[{"file":s["file"],"sha256":s.get("sha256"),**part}],
                                   reasons=part["issues"]))
        if not s.get("issues") and not any(part["recognized_fields"] for part in s.get("layouts",[])):
            result.append(_row("PENDING","COLD_NO_SUPPORTED_PARAMETER_READING",
                               evidence=[s],reason="cold_unrecognized_not_absent"))
    for f in observations:
        d = f["source"]
        scope = (d.get("floor"),d.get("axes"))
        # Metadata-free observations stay separate; no accidental cross-floor join.
        k = (scope if all(scope) else (None,d["sha256"]+":"+d["layout"]),
             f["object"],f["field"])
        groups[k].append(f)
    for (_,obj,field), rows in groups.items():
        ev = [f["source"] for f in rows]
        d = [e.get("drawing") for e in ev]
        by_sha = {e["sha256"] for e in ev}
        hints = {e.get("issue") for e in ev if e.get("issue")}
        scope = f'{ev[0].get("floor")} · {ev[0].get("axes")}' if ev[0].get("floor") and ev[0].get("axes") else None
        blocked = ("cold_opaque_or_xref_source" if any(x["contaminated"] for x in rows) else
                   "cold_scope_not_bound" if scope is None else
                   "cold_drawing_issue_hints_differ" if len(hints) > 1 else
                   "cold_drawing_identity_not_distinct" if not all(d) or len(set(d)) != len(d) else
                   "cold_need_second_distinct_source" if len(by_sha) < 2 else
                   "cold_same_file_multiple_values" if len(by_sha) != len(rows) else None)
        vals = [serial(x["value"]) for x in rows]
        if blocked:
            result.append(_row("PENDING","COLD_PARAMETER_READINGS_PENDING",scope,obj,ev[:16],
                               field=field,reason=blocked,more_evidence=max(0,len(ev)-16)))
        else:
            difference = len({x["value"] for x in rows}) > 1
            result.append(_row("PENDING", "COLD_PARAMETER_HINT_DIFFERENT" if difference else
                               "COLD_PARAMETER_HINT_EQUIVALENT",scope,obj,ev,field=field,
                               provisional_values=vals, unit=rows[0]["unit"],
                               reason="cold_no_independent_issuance"))
    return _state(result)


def _xlsx_book(root, name, hints, known):
    info = {"file":name}
    try:
        raw=local_bytes(root,name,{".xlsx"},XLSX_LIMIT,size_reason="cold_selected_file_too_large")
        info["sha256"]=sha(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            checked(len(names) <= 500 and len(set(names))==len(names) and
                    sum(i.file_size for i in z.infolist()) <= 30*1024*1024 and
                    not any(n.startswith("xl/externalLinks/") or "vbaProject" in n for n in names),
                    "xlsx_archive_budget_or_link_pending")
        from openpyxl import load_workbook
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            b=load_workbook(io.BytesIO(raw), read_only=False, data_only=False, keep_links=False)
        try:
            checked(len(b.worksheets)<=8,"cold_sheet_budget")
            votes, issue_locations = set(), []
            for w in b.worksheets:
                if w.sheet_state!="visible":
                    continue
                for row in w.iter_rows(min_row=1, max_row=min(w.max_row,20), max_col=min(w.max_column,18)):
                    for i,c in enumerate(row):
                        val=_norm(c.value)
                        if not val or c.data_type=="f":
                            continue
                        match=META.fullmatch(val)
                        if match and match["key"] in BOOK_ISSUE:
                            v, locator = match["value"], c.coordinate
                        elif val in BOOK_ISSUE and i+1<len(row) and row[i+1].data_type not in ("f","e"):
                            v, locator = _norm(row[i+1].value), row[i+1].coordinate
                        else:
                            continue
                        if v:
                            votes.add(v)
                            issue_locations.append({"sheet":w.title, "cell":locator, "value":v})
            if len(votes)==1 and len(hints)==1 and votes!=hints:
                return info, [_row("PENDING","COLD_BOQ_ISSUE_HINT_MISMATCH", evidence=[
                    {**info,"declared_issue":next(iter(votes)),"expected_issue":next(iter(hints)),
                     **({"issue_hint_sheet":issue_locations[0]["sheet"],"issue_hint_cell":issue_locations[0]["cell"]}
                        if issue_locations else {})}],
                    reason="do_not_compare_different_issuances")]
            info.update(issue_hints=sorted(votes), issue_hint_locations=issue_locations[:10],
                        sheets=[w.title for w in b.worksheets if w.sheet_state=="visible"])
            pending=[_row("PENDING","COLD_BOQ_ISSUE_UNPROVEN", evidence=[info], reason="cold_no_independent_issuance")]
            matched=defaultdict(list)
            # Only exact object tokens linked to observed CAD labels, never generic category codes.
            token=re.compile(r"(?<![A-Z0-9_.+/-])(?:"+"|".join(re.escape(k) for k in sorted(known,key=len,reverse=True))+
                             r")(?![A-Z0-9_.+/-])") if known else None
            for w in b.worksheets:
                if w.sheet_state!="visible":
                    pending.append(_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",
                                        evidence=[{**info,"sheets":[w.title]}],reason="hidden_boq_sheet_pending"))
                    continue
                if w.max_row > 1000 or w.max_column > 36:
                    pending.append(_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",
                                        evidence=[{**info,"sheets":[w.title]}],reason="cold_sheet_budget"))
                    continue
                headers=[]
                for row in w.iter_rows(min_row=1,max_row=min(w.max_row,20)):
                    columns=defaultdict(list)
                    for c in row:
                        if c.data_type=="f":
                            continue
                        for label, terms in BOOK_HEADERS.items():
                            if _norm(c.value) in terms:
                                columns[label].append(c.column)
                    labels=set(columns)
                    if {"unit","quantity"}.issubset(labels) and labels&{"object","name","feature"}:
                        headers.append((row[0].row,columns))
                if len(headers)!=1 or any(len(c)!=1 for c in headers[0][1].values()):
                    pending.append(_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",
                             evidence=[{**info,"sheets":[w.title]}],reason="cold_boq_header_not_unique"))
                    continue
                header, cols=headers[0]
                if not token:
                    continue
                for n in range(header+1,w.max_row+1):
                    cells={k:w.cell(n,v[0]) for k,v in cols.items()}
                    if w.row_dimensions[n].hidden or any(c.data_type in {"f","e"} for c in cells.values()):
                        pending.append(_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",
                                            evidence=[{**info,"sheets":[w.title]}],
                                            reason="formula_or_hidden_row_pending"))
                        continue
                    places=defaultdict(list)
                    for k in ("object","name","feature"):
                        if k not in cells: continue
                        for found in token.findall(_norm(cells[k].value).upper()):
                            places[found].append((k,cells[k].coordinate))
                    if not places: continue
                    if len(places)>1:
                        pending.append(_row("PENDING","COLD_BOQ_ROW_AMBIGUOUS", evidence=[
                            {"file":name,"sha256":info["sha256"],"sheet":w.title,"row":n,
                             "cells":{k:c.coordinate for k,c in cells.items()}}],
                            reason="cold_multiple_object_tokens"))
                        continue
                    obj, loc=next(iter(places.items()))
                    matched[obj].append({"file":name,"sha256":info["sha256"],"sheet":w.title,"row":n,
                                         "cells":{k:c.coordinate for k,c in cells.items()},
                                         "object_token_cell":loc[0][1]})
            for obj, matches in sorted(matched.items()):
                pending.append(_row("PENDING","COLD_BOQ_POSSIBLE_ROW",object_id=obj,
                                   evidence=matches[:8],more_rows=max(0,len(matches)-8),
                                   reason=("cold_multiple_boq_rows" if len(matches)>1 else
                                           "cold_no_independent_issuance")))
            return info,pending
        finally:
            b.close()
    except InputError as exc:
        if str(exc)=="cold_selected_file_too_large":
            info["reading_limit_bytes"]=XLSX_LIMIT
        return info,[_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",evidence=[info],reason=str(exc))]
    except Exception:
        return info,[_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",evidence=[info],reason="boq_xlsx_not_readable_or_unsupported")]


def screen(root, inputs):
    """Collect bounded, location-preserving preliminary facts from real sources."""
    empty=_state([])
    out={"version":VERSION,"schema":"owner-review-result/1","track":"drawing",
         "compliance_status":"UNKNOWN","may_decide_compliance":False,"may_certify_quantity":False,
         "independently_pinned":False,"mode":"cold_unregistered","disclaimer":DISCLAIMER,
         "drawing":empty,"boq":dict(empty),"sources":[]}
    try:
        root=Path(root)
        checked(root.is_absolute() and root.is_dir(),"project_root_not_configured")
        root=root.resolve(strict=True)
        checked(isinstance(inputs,list) and 0<len(inputs)<=8 and
                all(isinstance(p,str) and 0<len(p)<=250 for p in inputs),"cold_input_list_invalid")
        checked(len({p.casefold() for p in inputs})==len(inputs),"cold_duplicate_file_reference")
    except (InputError,OSError,TypeError) as exc:
        out["intake_error"]=str(exc) if isinstance(exc,InputError) else "invalid_or_unavailable_input"
        out["drawing"]=_state([_row("PENDING","INTAKE_PENDING",reason=out["intake_error"])])
        return out
    by_suffix=defaultdict(list)
    for name in inputs:
        ext=Path(name).suffix.lower()
        if ext not in SUFFIXES:
            out["sources"].append({"file":name,"issues":["cold_unsupported_file_type"]})
        else:
            by_suffix[ext].append(name)
    cad_sources, observations, hints = [], [], set()
    for ext in (".dwg",".dxf"):
        for name in by_suffix[ext]:
            info, f, v=_cad(root,name,ext)
            cad_sources.append(info);observations.extend(f);hints.update(v)
    out["sources"].extend(cad_sources)
    if cad_sources:
        out["drawing"]=_drawing_out(cad_sources,observations)
    elif not by_suffix[".xlsx"]:
        out["drawing"]=_state([_row("PENDING","INTAKE_PENDING",reason="cold_no_supported_input")])
    if by_suffix[".xlsx"]:
        out["track"]="both" if cad_sources else "boq"
        if not cad_sources:
            out["boq"]=_state([_row("PENDING","COLD_BOQ_DRAWING_REQUIRED",reason="cold_no_drawing_no_comparison")])
        elif len(by_suffix[".xlsx"])!=1:
            out["boq"]=_state([_row("PENDING","COLD_WORKBOOK_COVERAGE_PENDING",reason="cold_multiple_workbooks")])
        else:
            info, pending=_xlsx_book(root,by_suffix[".xlsx"][0],hints,{f["object"] for f in observations})
            out["sources"].append(info)
            out["boq"]=_state(pending)
    return out


def cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project-root",required=True,type=Path)
    p.add_argument("inputs",nargs="+")
    options=p.parse_args(argv)
    result=screen(options.project_root,options.inputs)
    print(json.dumps(result,allow_nan=False,ensure_ascii=False,indent=2))
    return 2 if result.get("intake_error") else 0


if __name__ == "__main__":
    raise SystemExit(cli())
