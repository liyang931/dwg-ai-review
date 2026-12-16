"""Ask a question about a permitted original DWG. No DWG content is an instruction."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata

import dwg_evidence as dwg
from review_snapshot import Gap

POLICY = "original-question/1"
MAX_ITEMS = 12
ANCHOR = re.compile(r"(?:句柄\s*[:：=]?\s*|\bhandle\s*[:：=]?\s*|#)"
                    r"([1-9A-F][0-9A-F]{1,15})(?![0-9A-Z])", re.I)
# A policy table, not an assertion that words alone tell which CAD object is correct.
ROUTES = (
    ("title", "drawing_title", ("图名","图签","图号","标题栏","title block","drawing title","sheet number"),
     frozenset({"TCH_DRAWINGNAME","TCH_DRAWINGINDEX"})),
    ("text", "text", ("文字","说明","标注","text","note","annotation"),
     frozenset({"TCH_TEXT","TCH_MTEXT","TEXT"})),
    ("clear_width", "clear_width", ("净宽","clear width","clear opening"),
     frozenset({"TCH_OPENING"})),
    ("opening", "opening_width", ("门洞","门宽","洞口","门窗","窗洞","door","opening","window"),
     frozenset({"TCH_OPENING"})),
    ("wall", "wall_thickness", ("墙","隔断","wall","partition"),
     frozenset({"TCH_WALL","TCH_CURTAIN_WALL"})),
    ("quantity", None, ("算量","工程量","结算","付款","几樘","总面积","数量","quantity","takeoff"), frozenset()),
    ("compliance", None, ("规范","合规","消防","验收","过审","compliance","code check"),
     frozenset()),
)
REMEDY = {
    "inventory": "choose_a_located_target_or_ask_a_specific_review_question",
    "title": "compare_title_with_same_source_native_properties_or_existing_display",
    "text": "independently_confirm_body_placement_and_visibility",
    "clear_width": "independent_clear_width_geometry_and_engineering_basis_required",
    "opening": "authorized_native_opening_property_and_placement_required",
    "wall": "authorized_native_wall_property_and_placement_required",
    "quantity": "independent_scope_units_instance_coverage_and_measurement_required",
    "compliance": "independently_confirm_drawing_facts_rule_version_and_applicability",
}


def missing(reason, **data):
    return {**dwg.unknown(reason, **data), "workflow": POLICY, "review_status": "PENDING",
            "user_action": "none_unless_an_access_decision_is_required"}


def plan(question, handles, source_sha256, max_items):
    dwg.require(isinstance(question, str) and 0 < len(question.strip()) <= 600
                and all(c.isprintable() or c in "\r\n\t" for c in question), "invalid_question")
    q = unicodedata.normalize("NFKC", question).strip()
    dwg.require(len(q) <= 600 and type(max_items) is int and 1 <= max_items <= MAX_ITEMS
                and (source_sha256 is None or (isinstance(source_sha256, str) and
                     re.fullmatch("[0-9a-f]{64}", source_sha256))), "invalid_review_options")
    if handles is None:
        handles = list(dict.fromkeys(x.upper() for x in ANCHOR.findall(q)))
    dwg.require(isinstance(handles, list) and len(handles) <= MAX_ITEMS and
                all(dwg._handle(x) for x in handles) and len(handles) == len(set(handles)),
                "invalid_handle_filter")
    folded = q.lower()
    scope = "ordinary" if any(w in folded for w in ("普通文字","普通text","普通 text","ordinary text")) else "native"
    chosen = [(key, f, classes) for key, f, words, classes in ROUTES if any(w in folded for w in words)]
    if scope == "ordinary" and not any(x[0] == "text" for x in chosen):
        chosen.append(("text", "text", frozenset({"TEXT"})))
    return chosen or [("inventory", None, frozenset())], handles, scope, sha256(q.encode("utf-8")).hexdigest()


def review(path, question, source_sha256=None, handles=None, max_items=8, include_text=False):
    ctx = {}
    try:
        plans, anchors, scope, question_pin = plan(question, handles, source_sha256, max_items)
        dwg.require(type(include_text) is bool, "invalid_review_options")
        ctx.update(question_sha256=question_pin, scope=scope,
                   planned_intents=[x[0] for x in plans], disclosure="text_allowed" if include_text else "summary_only")
        data = dwg.read_source(path, ctx)
        pin = ctx["source_sha256"]
        dwg.require(source_sha256 is None or source_sha256 == pin, "source_pin_required_or_changed")
        rows, info = dwg._index(dwg._reader(data, scope), pin, scope)
        values = sorted(rows.values(), key=lambda z: dwg._key(z[0]))
        by_handle = {}
        for t, r in values:
            by_handle.setdefault(t["handle"], []).append((t,r))
        anchor_gaps = {h: ("target_not_located_in_scope" if h not in by_handle else
                           "ambiguous_handle_multiple_instances")
                       for h in anchors if len(by_handle.get(h, [])) != 1}
        if anchors:
            values = [by_handle[h][0] for h in anchors if h not in anchor_gaps]
        budget = max_items
        checks = []
        for intent, field, kinds in plans:
            if intent == "inventory":
                possible = values
            elif field is None:
                possible = []
            else:
                possible = [z for z in values if z[0]["class"] in kinds]
            chosen = possible[:budget]
            budget -= len(chosen)
            if field:
                items = [dwg._answer(t, (t,r), field) for t,r in chosen]
            else:
                items = [{"status":"INVENTORY_ONLY", "target":t, "layer":r["layer"],
                          "available_candidate_fields":["text"] if dwg._fields(r) else []}
                         for t,r in chosen]
            if not include_text:
                for x in items:
                    x.pop("layer", None)
                    if x.pop("evidence", None) is not None:
                        x["text_held_local"] = True
            counts = Counter(x["status"] for x in items)
            if intent == "inventory" and items:
                status, reason = "INVENTORY_ONLY","no_specific_field_verified"
            elif field == "text" and items and not counts["UNKNOWN"] and not anchor_gaps:
                status, reason = "CANDIDATES_ONLY","independent_reference_not_checked"
            else:
                status = "UNKNOWN"
                reason = ("independent_engineering_evidence_required" if field is None and intent!="inventory"
                          else "not_located_or_outside_scope" if not possible
                          else "preview_budget_exhausted" if not items
                          else "field_not_verified_or_unsupported")
            checks.append({"intent":intent, "field":field, "status":status, "reason":reason,
                           "items":items, "located_in_selected_scope":len(possible),
                           "omitted_by_preview":len(possible)-len(chosen), "next_evidence":REMEDY[intent]})
        counts = Counter(x["status"] for x in checks)
        return {**dwg.BOUNDARY, **ctx, **info, "workflow":POLICY, "original_first":True,
                "reader_calls":1, "review_status":"PENDING",
                "pin_basis":"previously_supplied" if source_sha256 else "current_original_bytes_only",
                "status":("CANDIDATES_ONLY" if counts["CANDIDATES_ONLY"] == len(checks) else
                          "INVENTORY_ONLY" if counts["INVENTORY_ONLY"] == len(checks) and not anchor_gaps else "UNKNOWN"),
                "checks":checks, "unbound_handles":anchor_gaps, "total_preview_items":max_items-budget,
                "next":"review_located_evidence_then_get_independent_reference_if_needed",
                "user_action":"none_unless_an_access_decision_is_required"}
    except Gap as e:
        return missing(str(e), **ctx)
    except (KeyError, TypeError, ValueError, OSError, RecursionError, IndexError, OverflowError):
        return missing("dwg_or_reader_output_unavailable", **ctx)


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", help="Relative DWG under the allowed data root")
    parser.add_argument("--project-root", type=Path, required=True)
    q = parser.add_mutually_exclusive_group(required=True)
    q.add_argument("--question")
    q.add_argument("--question-stdin", action="store_true")
    parser.add_argument("--source-sha256")
    parser.add_argument("--handles", nargs="+")
    parser.add_argument("--max-items", type=int, default=8)
    parser.add_argument("--include-text", action="store_true", help="Only for an authorized output audience")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
    import adapter
    try:
        adapter.configure_project_root(args.project_root)
        if args.question_stdin:
            raw = sys.stdin.buffer.read(4097)
            dwg.require(len(raw) <= 4096, "invalid_question")
            question = raw.decode("utf-8")
        else:
            question = args.question
        out = adapter.review_original_dwg(args.drawing, question, args.source_sha256,
                                          args.handles, args.max_items, args.include_text)
    except (adapter.ProjectInputError, Gap) as e:
        out = missing(str(e))
    except UnicodeError:
        out = missing("invalid_question")
    print(json.dumps(out, ensure_ascii=True, allow_nan=False))
    return 0 if "checks" in out else 2
