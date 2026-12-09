"""Local, adjudicated four-arm field acceptance scoring. No network or CAD reads.

A hash binds submitted predictions to the adjudication file, not to a trusted
timestamp. Independence and truth require an external reviewer and custody.
Never commit private submissions or adjudications.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ARMS = {"A":["model"], "B":["model","skill"],
        "C":["model","skill","native_cad"],
        "D":["model","skill","native_cad","engine"]}
TOOL_ARMS = {"A": ["model"], "N": ["model", "skill", "native_cad"],
             "E": ["model", "skill", "engine"], "C": ["model", "skill", "native_cad", "engine"]}
FROZEN_ENGINE = "9179417b2284a1f715b377164eb7242bb9d0b101"
SHA = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")

def require(ok,message):
    if not ok:
        raise ValueError(message)

def nonempty(x):
    return isinstance(x,str) and bool(x.strip()) and len(x)<=20000

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False,
        separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()

def hash_string(x):
    return isinstance(x,str) and SHA.fullmatch(x) is not None

def ratio(n,d):
    return n/d if d else None

def number(x):
    return type(x) in (float,int) and math.isfinite(x) and x>=0

def indexed(rows,label):
    require(isinstance(rows,list) and len(rows)<=10000,"invalid "+label)
    out={}
    for row in rows:
        require(isinstance(row,dict) and nonempty(row.get("id")),"invalid "+label+" ID")
        require(row["id"] not in out,"duplicate "+label+" ID")
        out[row["id"]]=row
    return out

def score(bundle, expected_engine=None):
    require(isinstance(bundle,dict),"invalid bundle")
    protocol=bundle.get("protocol")
    require(isinstance(protocol,dict),"missing protocol")
    require(protocol.get("dataset_kind") in ("development","held_out"),"invalid dataset kind")
    require(nonempty(protocol.get("case_id")) and nonempty(protocol.get("model_id"))
            and hash_string(protocol.get("input_manifest_sha256"))
            and hash_string(protocol.get("common_task_sha256"))
            and number(protocol.get("budget_seconds")) and protocol["budget_seconds"]>0,
            "incomplete shared protocol")
    version = protocol.get("version", 1)
    require(type(version) is int and version in (1, 2), "unsupported protocol version")
    if version == 2:
        require(isinstance(expected_engine, str) and COMMIT.fullmatch(expected_engine),
                "version 2 requires an independently supplied frozen engine commit")
        require(hash_string(protocol.get("reference_sha256"))
                and protocol["reference_sha256"] == digest(bundle.get("reference")),
                "reference hash mismatch")
        arms = TOOL_ARMS
        pairs = (("A", "N"), ("A", "E"), ("N", "C"), ("E", "C"))
    else:
        expected_engine = FROZEN_ENGINE
        arms = ARMS
        pairs = (("A", "B"), ("B", "C"), ("C", "D"))
    require(protocol.get("engine_commit") == expected_engine, "engine version differs from freeze")
    reference=indexed(bundle.get("reference"),"reference")
    for r in reference.values():
        require(r.get("status") in ("confirmed","unresolved","rejected")
                and nonempty(r.get("evidence")),"invalid reference adjudication")
    confirmed={i for i,r in reference.items() if r["status"]=="confirmed"}
    # Novel IDs must refer to a separately adjudicated finding; do not silently
    # enlarge the predeclared reference denominator with discoveries by a group.
    novel=indexed(bundle.get("novel"),"novel")
    require(not set(novel)&set(reference),"overlapping reference/novel IDs")
    for r in novel.values():
        require(r.get("status")=="confirmed" and nonempty(r.get("evidence")),"invalid novel adjudication")
    runs=bundle.get("runs")
    require(isinstance(runs,dict) and set(runs)==set(arms),"four arms required")
    results={}
    for arm,tools in arms.items():
        run=runs[arm]
        require(isinstance(run,dict) and run.get("tools")==tools,"wrong tool set in "+arm)
        require(all(run.get(k)==protocol[k] for k in
                    ("model_id","input_manifest_sha256","common_task_sha256","budget_seconds")),
                    "shared protocol mismatch in "+arm)
        require(run.get("completed") is True and number(run.get("elapsed_seconds"))
                and number(run.get("review_minutes")),"incomplete run "+arm)
        require(run["elapsed_seconds"]<=protocol["budget_seconds"],"budget exceeded in "+arm)
        predictions=run.get("predictions")
        pred=indexed(predictions,"prediction")
        require(run.get("predictions_sha256")==digest(predictions),"prediction hash mismatch in "+arm)
        for p in pred.values():
            require(nonempty(p.get("finding")) and nonempty(p.get("locator"))
                    and type(p.get("cited_rule")) is bool,"invalid prediction")
        decisions=run.get("adjudications")
        require(isinstance(decisions,dict) and set(decisions)==set(pred),
                "every prediction must be adjudicated exactly once in "+arm)
        hits=set(); new=set(); false=unknown=duplicate=0
        traceable = 0
        citations={"correct":0,"incorrect":0,"unresolved":0,"not_cited":0}
        for pid,d in decisions.items():
            require(isinstance(d,dict) and nonempty(d.get("evidence")),"missing adjudication evidence")
            status=d.get("status"); target=d.get("target_id")
            rule=d.get("citation")
            require(rule in citations,"invalid citation adjudication")
            require((rule!="not_cited")==pred[pid]["cited_rule"],"citation status mismatch")
            citations[rule]+=1
            if version == 2:
                require(type(d.get("locator_reproduced")) is bool,
                        "missing independent locator verification")
                traceable += int(d["locator_reproduced"])
            if status=="reference_match":
                require(target in confirmed,"reference match must be confirmed")
                duplicate+=int(target in hits)
                hits.add(target)
            elif status=="novel_confirmed":
                require(target in novel,"novel target not independently confirmed")
                duplicate+=int(target in new)
                new.add(target)
            elif status=="false":
                require(target is None,"false claim cannot have a target")
                false+=1
            elif status=="unresolved":
                require(target is None or target in reference and reference[target]["status"]=="unresolved",
                        "invalid unresolved target")
                unknown+=1
            else:
                raise ValueError("invalid disposition")
        total=len(pred); distinct=len(hits)+len(new)
        require(distinct+duplicate+false+unknown==total,"inconsistent counts")
        cited=total-citations["not_cited"]
        results[arm]={
            "issued_findings":total,"confirmed_reference_hits":len(hits),
            "reference_misses":len(confirmed-hits),"reference_hit_ids":sorted(hits),
            "reference_miss_ids":sorted(confirmed-hits),"novel_confirmed_ids":sorted(new),
            "unique_confirmed_findings":distinct,"duplicate_findings":duplicate,
            "false_findings":false,"unresolved_findings":unknown,
            "reference_recall":ratio(len(hits),len(confirmed)),
            "reference_miss_rate":ratio(len(confirmed-hits),len(confirmed)),
            "false_findings_fraction_issued":ratio(false,total),
            "false_findings_fraction_adjudicated":ratio(false,total-unknown),
            "evidence_traceable_fraction":ratio(traceable,total) if version == 2 else None,
            "verified_unique_yield":ratio(distinct,total),
            "adjudicated_unique_precision":ratio(distinct,total-unknown),
            "potential_unique_precision_upper_bound":ratio(distinct+unknown,total),
            "citations":citations,"citation_correct_fraction_all_cited":ratio(citations["correct"],cited),
            "citation_correct_fraction_adjudicated":ratio(citations["correct"],citations["correct"]+citations["incorrect"]),
            "elapsed_seconds":run["elapsed_seconds"],"review_minutes":run["review_minutes"]}
    comparisons={}
    for left,right in pairs:
        a,b=results[left],results[right]
        comparisons[right+"_vs_"+left]={
            "added_reference_hits":sorted(set(b["reference_hit_ids"])-set(a["reference_hit_ids"])),
            "lost_reference_hits":sorted(set(a["reference_hit_ids"])-set(b["reference_hit_ids"])),
            "unique_confirmed_delta":b["unique_confirmed_findings"]-a["unique_confirmed_findings"],
            "false_findings_delta":b["false_findings"]-a["false_findings"],
            "unresolved_findings_delta":b["unresolved_findings"]-a["unresolved_findings"],
            "review_minutes_delta":b["review_minutes"]-a["review_minutes"],
            "elapsed_seconds_delta":b["elapsed_seconds"]-a["elapsed_seconds"]}
    return {"case_id":protocol["case_id"],"dataset_kind":protocol["dataset_kind"],
            "confirmed_reference_count":len(confirmed),
            "unresolved_reference_count":sum(r["status"]=="unresolved" for r in reference.values()),
            "rejected_reference_count":sum(r["status"]=="rejected" for r in reference.values()),
            "novel_confirmed_pool_count":len(novel),"arms":results,"comparisons":comparisons,
            "scope":"finite adjudicated reference only; true project recall unknown",
            "independence_verified_by_program":False,"release_decision":"MANUAL_REVIEW_REQUIRED"}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("bundle",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--expected-engine", help="independently frozen v2 engine commit SHA")
    args=p.parse_args(argv)
    try:
        require(args.bundle.stat().st_size<=20*1024*1024,"bundle too large")
        result=score(json.loads(args.bundle.read_text(encoding="utf-8")), args.expected_engine)
        payload=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
        if args.output:
            with args.output.open("x",encoding="utf-8") as fp:
                fp.write(payload+"\n")
        else:
            print(payload)
        return 0
    except (ValueError,TypeError,KeyError,OSError,OverflowError) as exc:
        print("Invalid acceptance bundle: "+str(exc),file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
