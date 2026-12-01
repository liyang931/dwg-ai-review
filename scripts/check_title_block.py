"""Read-only title candidate inventory across layouts and nested INSERTs.

Unknown templates are UNKNOWN, not missing drawing fields. Complete candidate
fields are not proof of complete drawing inventory or code compliance.
"""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from dwg_common import load_dxf
from title_inventory import extract_inventory,FIELDS

def extract_title_info(doc):
    inventory=extract_inventory(doc)
    candidates=inventory["candidates"]
    return candidates[0]["fields"] if len(candidates)==1 else dict.fromkeys(FIELDS)

def review_files(paths):
    files=[]
    issues=[]
    by_number={}
    uncertain=False
    for index,path in enumerate(paths):
        inventory=extract_inventory(load_dxf(path))
        candidates=inventory["candidates"]
        fields=candidates[0]["fields"] if len(candidates)==1 else dict.fromkeys(FIELDS)
        files.append({"file_index":index,"fields":fields,**inventory})
        if (not candidates or inventory["reasons"]
                or any(c["status"]!="CANDIDATE_COMPLETE" for c in candidates)):
            uncertain=True
        for candidate in candidates:
            if candidate["status"]!="CANDIDATE_COMPLETE":
                continue
            fields=candidate["fields"]
            by_number.setdefault(fields["图号"],[]).append(
                {"file_index":index,"layout":candidate["layout"],
                 "insert_path":candidate["insert_path"],"fields":fields,
                 "evidence":candidate["evidence"]})
    for number,items in by_number.items():
        for field in ("图名","比例"):
            if len({i["fields"][field] for i in items})>1:
                issues.append({"kind":"same_number_candidate_difference",
                     "number":number,"field":field,"message":f"图号 {number} 的{field}不一致",
                     "evidence":items,"requires_snapshot_identity_review":True})
    state="FLAG" if issues else "UNKNOWN" if uncertain else "NO_FLAG"
    return {"files":files,"issues":issues,"passed":None if state=="UNKNOWN" else state=="NO_FLAG",
            "screening_status":state,"compliance_status":"UNKNOWN",
            "scope":"candidate title fields only; drawing package identity and completeness not certified"}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dxf",nargs="+")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args(argv)
    result=review_files(args.dxf)
    if args.json:
        print(json.dumps(result,ensure_ascii=False,indent=2))
    else:
        for item in result["files"]:
            print(f"文件：{args.dxf[item['file_index']]}")
            for candidate in item["candidates"]:
                print(f"  {candidate['layout']} {candidate['status']}")
                for field,value in candidate["fields"].items():
                    print(f"  {field}：{value if value is not None else '（未识别，待核实）'}")
            for reason in item["reasons"]:
                print("  待核实："+reason)
        for issue in result["issues"]:
            print("候选差异："+issue["message"])
        print("结论："+result["screening_status"]+"；工程合规状态 UNKNOWN")
    return {"NO_FLAG":0,"FLAG":1,"UNKNOWN":2}[result["screening_status"]]

if __name__=="__main__":
    sys.exit(main())
