"""Original DWG discovery and object-bound candidate reads, never an engineering decision."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from review_snapshot import Gap, document, limited_bytes

AC = "32185cbea2a697a1ff985798fc9318f902a9e592"
CS = "a6505ab24bb45eac91e912179b2049136b7e88af"
RUNTIME = Path(__file__).resolve().parents[1] / "native" / "runtime"
FILES = {"ACadSharp.dll", "DwgEvidence.deps.json", "DwgEvidence.dll", "DwgEvidence.runtimeconfig.json"}
MAX_BYTES = 32 * 1024 * 1024
PAGE, BATCH, MAX_DEPTH = 64, 24, 12
TEXT = {"TCH_TEXT", "TCH_MTEXT", "TEXT"}
FIELDS = {"text", "opening_width", "wall_thickness", "clear_width", "drawing_title"}
BOUNDARY = {"schema": "original-evidence/1", "screening_status": "UNKNOWN",
            "compliance_status": "UNKNOWN", "may_count": False, "may_decide": False,
            "coverage": "UNVERIFIED", "coordinate_basis": "owner_local_not_world",
            "visibility": "UNVERIFIED", "reader_commit": AC}


def unknown(reason, **context):
    return {**BOUNDARY, **context, "status": "UNKNOWN", "reason": reason,
            "next": "inspect_reader_or_authorized_native_properties"}


def require(test, reason="invalid_reader_output"):
    if not test:
        raise Gap(reason)


def _reader(data, scope):
    # Trusted local installation only, never a path supplied by a drawing or tool caller.
    if not (RUNTIME / "build.json").is_file():
        raise Gap("reader_not_built")
    try:
        seal = document(limited_bytes(RUNTIME / "build.json", 4096))
        require(not RUNTIME.is_symlink() and seal["acadsharp"] == AC and seal["csutilities"] == CS
                and set(seal["files"]) == FILES)
        for name in FILES:
            require(sha256(limited_bytes(RUNTIME / name, 16 << 20)).hexdigest() == seal["files"][name])
    except (KeyError, ValueError, TypeError, OSError, RecursionError):
        raise Gap("reader_integrity_failed") from None
    exe = shutil.which("dotnet")
    if not exe:
        raise Gap("dotnet_unavailable")
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "SYSTEMROOT", "TMP", "TEMP", "TMPDIR", "LANG", "DOTNET_ROOT"}}
    env.update(DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1", DOTNET_EnableDiagnostics="0",
               DOTNET_GCHeapHardLimit="20000000", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true")
    try:
        proc = subprocess.run([exe, str(RUNTIME / "DwgEvidence.dll"), scope], cwd=RUNTIME, env=env,
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except subprocess.TimeoutExpired:
        raise Gap("reader_timeout") from None
    except OSError:
        raise Gap("reader_launch_failed") from None
    if proc.returncode == 3 or len(proc.stdout) > (8 << 20):
        raise Gap("reader_limit")
    require(proc.returncode == 0, "reader_rejected_input")
    return document(proc.stdout)


def _handle(x):
    return isinstance(x, str) and bool(re.fullmatch("[1-9A-F][0-9A-F]{0,15}", x))


def _label(x, length=128):
    return isinstance(x, str) and 0 < len(x) <= length and all(c.isprintable() for c in x)


def _key(target):
    return (target["source_sha256"], target["space"], tuple(target["insert_path"]),
            target["owner"], target["handle"], target["class"])


def _plan(req, pin):
    require(isinstance(req, dict) and set(req) <=
            {"scope", "offset", "source_sha256", "targets", "field"}, "bad_request")
    scope, offset = req.get("scope", "native"), req.get("offset", 0)
    require(isinstance(scope, str) and scope in ("native", "ordinary")
            and type(offset) is int and 0 <= offset <= 100000, "bad_request")
    query = "field" in req or "targets" in req
    if offset or query or "source_sha256" in req:
        require(req.get("source_sha256") == pin, "source_pin_required_or_changed")
    if query:
        field, targets = req.get("field"), req.get("targets")
        require("offset" not in req and isinstance(field, str) and field in FIELDS
                and isinstance(targets, list) and 1 <= len(targets) <= BATCH, "bad_field_request")
        seen = set()
        for t in targets:
            require(isinstance(t, dict) and set(t) ==
                    {"source_sha256", "space", "insert_path", "owner", "handle", "class"}
                    and t["source_sha256"] == pin and _label(t["class"])
                    and all(_handle(t[k]) for k in ("space", "owner", "handle"))
                    and isinstance(t["insert_path"], list) and len(t["insert_path"]) <= MAX_DEPTH
                    and all(map(_handle, t["insert_path"])), "unbound_target")
            require(_key(t) not in seen, "duplicate_target")
            seen.add(_key(t))
    return scope, offset, query


def _index(raw, pin, scope):
    require(type(raw["schema"]) is int and raw["schema"] == 1 and raw["sha"] == pin and raw["mode"] == scope,
            "reader_source_or_scope_mismatch")
    classes = raw["declarations"]
    require(type(raw["notices"]) is int and raw["notices"] >= 0
            and type(raw["tangentWarnings"]) is int and 0 <= raw["tangentWarnings"] <= raw["notices"]
            and isinstance(classes, dict)
            and len(classes) <= 512 and all(_label(k) and k.startswith("TCH_")
            and type(v) is int and v >= 0 for k, v in classes.items()))
    require(isinstance(raw["blocks"], list) and len(raw["blocks"]) <= 8192 and
            isinstance(raw["records"], list) and len(raw["records"]) <= 50000)
    blocks, used, by_owner, observed = {}, set(), defaultdict(list), Counter()
    for b in raw["blocks"]:
        h = b["id"]
        require(_handle(h) and h not in used and b["role"] in ("model", "paper", "definition")
                and type(b["xref"]) is bool)
        blocks[h] = b
        used.add(h)
    require(sum(b["role"] == "model" for b in blocks.values()) == 1)
    for r in raw["records"]:
        h, kind, owner = r["handle"], r["kind"], r["owner"]
        require(_handle(h) and h not in used and owner in blocks and _label(kind) and
                (not r["layer"] or _label(r["layer"], 255)) and isinstance(r["layer"], str)
                and type(r["array"]) is bool)
        used.add(h)
        if kind.startswith("TCH_") and raw["tangentWarnings"]:
            r = {**r, "fields": None}
        if kind.startswith("TCH_"):
            observed[kind] += 1
        if r["child"] is not None:
            require(kind in ("INSERT", "MINSERT") and
                    (r["child"] == "" or _handle(r["child"])) and r["fields"] is None)
        else:
            require(not r["array"])
        by_owner[owner].append(r)
    gaps = set()
    if dict(observed) != {k: v for k, v in classes.items() if v}:
        gaps.add("class_counts_differ_not_proof_of_absence")
    if raw["tangentWarnings"]:
        gaps.add("native_decoder_warning_text_withheld")
    if raw["notices"]:
        gaps.add("reader_notices")
    rows, visited, steps = {}, set(), 0

    def visit(space, owner, path):
        nonlocal steps
        if len(path) > MAX_DEPTH:
            gaps.add("nested_depth_limit")
            return
        b = blocks.get(owner)
        if not b or b["xref"] or (owner != space and b["role"] != "definition"):
            gaps.add("unresolved_or_external_reference")
            return
        for r in by_owner[owner]:
            steps += 1
            require(steps <= 100000, "expansion_limit")
            if r["child"] is not None:
                if r["array"] or r["kind"] == "MINSERT":
                    gaps.add("array_placement_unresolved")
                elif r["handle"] in path or r["child"] == space:
                    gaps.add("cyclic_reference")
                else:
                    visit(space, r["child"], path + [r["handle"]])
                continue
            visited.add(r["handle"])
            if (r["kind"] == "TEXT") != (scope == "ordinary"):
                continue
            t = {"source_sha256": pin, "space": space, "insert_path": path, "owner": owner,
                 "handle": r["handle"], "class": r["kind"]}
            rows[_key(t)] = (t, {**r, "space_role": blocks[space]["role"]})

    for space, b in blocks.items():
        if b["role"] != "definition":
            visit(space, space, [])
    if any(r["child"] is None and r["handle"] not in visited for r in raw["records"]):
        gaps.add("unplaced_or_unresolved_records")
    info = {"tch_class_declarations": classes, "tch_traversed_records": dict(observed),
            "reader_notices": raw["notices"], "limitations": sorted(gaps),
            "located_candidates": len(rows)}
    return rows, info


def _fields(r):
    f = r["fields"]
    if r["kind"] not in TEXT or not isinstance(f, dict) or set(f) != {"text", "xyz", "height", "scale"}:
        return None
    text, xyz = f["text"], f["xyz"]
    if not (isinstance(text, str) and text.strip() and len(text) <= 4096 and "\ufffd" not in text
            and all(c in "\n\r\t" or c.isprintable() for c in text)
            and isinstance(xyz, list) and len(xyz) == 3 and
            all(type(x) in (float, int) and math.isfinite(x) for x in [*xyz, f["height"], f["scale"]])
            and f["height"] > 0 and f["scale"] > 0
            and math.isfinite(f["height"] * f["scale"])):
        return None
    return f


def _answer(t, pair, field):
    row = {"target": t, "field": field, "status": "UNKNOWN", "next": "inspect_authorized_native_property"}
    if not pair:
        return {**row, "reason": "target_not_located_in_scope"}
    r = pair[1]
    if field != "text" or r["kind"] not in TEXT:
        return {**row, "reason": "field_not_supported_for_class"}
    f = _fields(r)
    if f is None:
        return {**row, "reason": "missing_or_invalid_text_fields"}
    return {**row, "status": "CANDIDATE", "evidence": f, "layer": r["layer"], "space_role": r["space_role"],
            "next": "independently_check_text_placement_and_visibility"}


def read_source(path, context):
    """Read the original bytes once; mutate only the call-local audit context."""
    require(path.suffix.lower() == ".dwg", "expected_dwg")
    data = limited_bytes(path, MAX_BYTES)
    context["source_sha256"] = sha256(data).hexdigest()
    require(re.fullmatch(rb"AC10[0-9]{2}", data[:6]), "invalid_dwg_header")
    context["dwg_header"] = data[:6].decode("ascii")
    return data


def inspect(path, request=None):
    context = {}
    try:
        data = read_source(path, context)
        pin = context["source_sha256"]
        req = {} if request is None else request
        scope, offset, query = _plan(req, pin)
        context["scope"] = scope
        rows, info = _index(_reader(data, scope), pin, scope)
        result = {**BOUNDARY, **context, **info}
        if not query:
            require(offset == 0 or offset < len(rows), "inventory_offset_out_of_range")
            page = list(rows.values())[offset:offset + PAGE]
            result.update(status="INVENTORY_ONLY" if page else "UNKNOWN",
                          items=[{"target": t, "layer": r["layer"], "space_role": r["space_role"],
                                  "available_candidate_fields": ["text"] if _fields(r) else []}
                                 for t, r in page],
                          next_offset=offset + PAGE if offset + PAGE < len(rows) else None,
                          next="query_bound_fields_or_check_native_properties")
            if not page:
                result["reason"] = "no_located_candidates_not_absence"
        else:
            answers = [_answer(t, rows.get(_key(t)), req["field"]) for t in req["targets"]]
            result.update(status="CANDIDATES_ONLY" if all(x["status"] == "CANDIDATE" for x in answers)
                          else "UNKNOWN", items=answers,
                          next="follow_each_item_never_promote_to_decision")
        require(len(json.dumps(result, ensure_ascii=False).encode("utf-8")) <= (1 << 20), "report_limit")
        return result
    except Gap as exc:
        return unknown(str(exc), **context)
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        return unknown("dwg_or_reader_output_unavailable", **context)


def cli(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", type=Path)
    parser.add_argument("--request", default="{}", help="JSON object or '-' for UTF-8 stdin")
    args = parser.parse_args(argv)
    try:
        data = sys.stdin.buffer.read(65537) if args.request == "-" else args.request.encode("utf-8")
        require(len(data) <= 65536, "request_limit")
        out = inspect(args.drawing, document(data))
    except (ValueError, RecursionError, OSError):
        out = unknown("invalid_request_json")
    print(json.dumps(out, ensure_ascii=True, allow_nan=False))
    return 0 if "items" in out else 2  # completed request ≠ passed check


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
