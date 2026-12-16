"""Bounded title-block candidate extraction, not a complete sheet inventory.

Use explicit labeled text and known attribute tags, grouped by layout and
INSERT instance. Never join values across unrelated instances or infer
missing labels from nearby arbitrary text.
"""
import re
import unicodedata
from ezdxf.xclip import XClip
from dwg_common import opaque_hint
from shapely.errors import GEOSException
from title_grid import extract_directory_rows, extract_grid_titles

FIELDS=("图名","图号","比例")
ALIASES={
    "图名":("图名","图纸名称","DRAWING_TITLE","DRAWING_NAME","SHEET_TITLE"),
    "图号":("图号","图纸编号","DRAWING_NO","DRAWING_NUMBER","SHEET_NO"),
    "比例":("比例","绘图比例","DRAWING_SCALE","SHEET_SCALE","SCALE"),
}
MAX_DEPTH=16
MAX_VISITS=100000
MAX_CANDIDATES=500
MAX_EVIDENCE=3000

def normalize(text):
    return unicodedata.normalize("NFKC",str(text)).strip()

def tag_key(text):
    return re.sub(r"[\s_.-]+","",normalize(text)).casefold()

TAGS={tag_key(a):k for k,aliases in ALIASES.items() for a in aliases}
LABELS=sorted((a for aliases in ALIASES.values() for a in aliases),key=len,reverse=True)
LABEL_RE=re.compile(r"^("+"|".join(map(re.escape,LABELS))+r")\s*[:：]\s*(.+)$",re.I)
SCALE_RE=re.compile(r"^([1-9]\d*)\s*[:/]\s*([1-9]\d*)$")

def parse_value(field,value):
    value=normalize(value)
    if not value or len(value)>512 or "\n" in value or "\r" in value:
        return None
    if field=="比例":
        match=SCALE_RE.fullmatch(value)
        if match:
            return match[1]+":"+match[2]
        if value.casefold() in ("nts","n.t.s.","不按比例","无比例","见图"):
            return value
        return None
    if field=="图号" and (len(value)>100 or re.search(r"\s",value)):
        return None
    return value

def text_values(entity):
    kind=entity.dxftype()
    if kind=="ATTRIB":
        field=TAGS.get(tag_key(entity.dxf.tag))
        if field:
            if entity.has_embedded_mtext_entity:
                value=entity.plain_mtext()
            else:
                value=entity.dxf.text
            yield field,value,"attribute_tag"
            return
    if kind not in ("TEXT","MTEXT","ATTRIB"):
        return
    content=entity.plain_text() if kind=="MTEXT" else entity.dxf.text
    for line in normalize(content).splitlines():
        match=LABEL_RE.fullmatch(line.strip())
        if match:
            yield TAGS[tag_key(match[1])],match[2],"explicit_label"

def grid_label(raw):
    key = tag_key(raw.rstrip(":："))
    # In bilingual frame templates, sheet sequence is distinct from drawing ID.
    return "sheet_sequence" if key in {"sheetno", "sheetnumber", "张号"} else TAGS.get(key)


def extract_inventory(doc):
    candidates=[]
    reasons=[]
    visits=0
    evidence_count=0

    def note(reason):
        if reason not in reasons and len(reasons)<100:
            reasons.append(reason)

    def group(entities,attributes,layout,path,ancestors):
        nonlocal visits,evidence_count
        evidence={k:[] for k in FIELDS}
        nested=[]
        for entity in list(attributes)+list(entities):
            visits+=1
            if visits>MAX_VISITS:
                raise ValueError("entity visit budget exceeded")
            kind=entity.dxftype()
            if kind=="INSERT":
                nested.append(entity)
                continue
            if kind=="ACAD_PROXY_ENTITY":
                note("unresolved proxy entity; inventory not complete")
            hint = opaque_hint(entity)
            if hint:
                note(hint)
                continue
            for field,raw,method in text_values(entity):
                evidence_count+=1
                if evidence_count>MAX_EVIDENCE:
                    raise ValueError("title evidence budget exceeded")
                evidence[field].append({"value":parse_value(field,raw),
                    "raw":str(raw)[:512],"method":method,"handle":entity.dxf.handle,
                    "layer":entity.dxf.layer,"layout":layout,"insert_path":list(path)})
        if any(evidence.values()):
            # An ungrouped layout may contain several frames. Do not combine
            # repeated fields, even identical ones, into a fictitious sheet.
            ambiguous=any(len(v)>1 and (not path or len({r["value"] for r in v})>1)
                          for v in evidence.values())
            fields={k:(v[0]["value"] if v and not ambiguous
                      and all(r["value"]==v[0]["value"] for r in v) else None)
                    for k,v in evidence.items()}
            if len(candidates)>=MAX_CANDIDATES:
                raise ValueError("title candidate budget exceeded")
            candidates.append({"layout":layout,"insert_path":list(path),
                 "fields":fields,"evidence":evidence,
                 "status":"AMBIGUOUS" if ambiguous else
                    "CANDIDATE_COMPLETE" if all(fields.values()) else "PARTIAL",
                 "recognized_fields":sum(v is not None for v in fields.values())})
        for entity in nested:
            name=entity.dxf.name
            handle=entity.dxf.handle
            key=name.casefold()
            block=entity.block()
            if len(path)>=MAX_DEPTH or key in ancestors:
                note("block recursion or depth limit")
                continue
            if (block is None or block.block_record.is_xref
                    or entity.dxf.row_count!=1 or entity.dxf.column_count!=1
                    or XClip(entity).has_clipping_path):
                note("unresolved external, array or clipped block")
                continue
            group(block,entity.attribs,layout,
                  path+({"insert_handle":handle,"block_name":name},),ancestors+(key,))
    try:
        for layout in doc.layouts:
            group(layout,[],layout.name,(),())
    except (ValueError,RecursionError) as exc:
        note(str(exc))
    existing = {(candidate["layout"], tuple(item["insert_handle"] for item in candidate["insert_path"]))
                for candidate in candidates if candidate["status"] == "CANDIDATE_COMPLETE"}
    try:
        grid = extract_grid_titles(doc, FIELDS, grid_label, parse_value)
        directory = extract_directory_rows(doc, tag_key, parse_value)
    except GEOSException:
        note("title grid geometry could not be resolved")
        grid, directory = [], []
    candidates.extend(candidate for candidate in grid if (candidate["layout"], tuple(
        item["insert_handle"] for item in candidate["insert_path"])) not in existing)
    complete=sum(c["status"]=="CANDIDATE_COMPLETE" for c in candidates)
    if not complete:
        note("no complete title candidate; not proof of missing drawing fields")
    return {"candidates":candidates,"candidate_count":len(candidates),
            "complete_candidate_count":complete,"recognized_fields":sum(c["recognized_fields"] for c in candidates),
            "candidate_field_slots":len(candidates)*len(FIELDS),
            "directory_rows": directory, "directory_row_count": len(directory),
            "inventory_complete":False,"coverage_basis":"recognized candidates only; actual sheet count unknown",
            "reasons":reasons}
