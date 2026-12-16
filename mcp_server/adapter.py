"""Read-only, local MCP adapter; delegates to existing checkers.

This is not a process sandbox. The operator must configure a dedicated project
directory containing only data permitted for disclosure to the MCP client.
"""
import json
import math
import os
import subprocess
import sys
from stat import S_ISDIR, S_ISREG
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from review_engine import digest, screening_to_decision, summarize
from design_relations import review_package

MAX_DXF_BYTES = 50 * 1024 * 1024
MAX_RESULT_BYTES = 1024 * 1024
MAX_ITEMS = 8
REVIEW_ACTIONS = {"inspect_views", "expand_views", "measure_plan", "submit", "stop"}
PREVIEW_FIELDS = {"candidates", "doors", "corridors", "rooms", "findings", "frames", "groups",
                  "issues", "unknown_layers", "noncompliant_layers", "unknown_signatures",
                  "rejected", "duplicate_groups", "unmapped_boq_items", "paper_layouts",
                  "directory_rows", "directory_links", "view_measurements", "observations",
                  "views", "cross_view_links", "other_view_reference_candidates",
                  "matched", "unresolved", "missing", "extra", "reference_ids"}
CHECKERS = {"check_input_gates.py", "check_semantics.py",
            "check_clear_width.py", "check_egress_distance.py", "check_title_block.py"}
_LAUNCH_PROJECT_ROOT = None
_OWNER_REVIEW_PIN = None


class ProjectInputError(ValueError):
    """A client-safe diagnostic without filesystem paths."""


def unknown(reason):
    return {"screening_status": "UNKNOWN", "compliance_status": "UNKNOWN",
            "reason": reason}


def resolve_drawing(relative_path):
    return resolve_project_file(relative_path, ".dxf", MAX_DXF_BYTES)


def project_root():
    configured = _LAUNCH_PROJECT_ROOT or os.environ.get("DWG_REVIEW_ROOT")
    if not configured:
        raise ProjectInputError("project_root_not_configured")
    try:
        root = Path(configured).resolve(strict=True)
        if not S_ISDIR(root.stat().st_mode):
            raise ProjectInputError("project_root_not_directory")
    except PermissionError:
        raise ProjectInputError("project_root_access_denied") from None
    except (OSError, RuntimeError, TypeError):
        raise ProjectInputError("project_root_unavailable") from None
    return root


def configure_project_root(root):
    """A trusted launch argument takes precedence over inherited variables."""
    global _LAUNCH_PROJECT_ROOT
    if not root.is_absolute():
        raise ProjectInputError("project_root_must_be_absolute")
    _LAUNCH_PROJECT_ROOT = root
    try:
        _LAUNCH_PROJECT_ROOT = project_root()
    except ProjectInputError:
        _LAUNCH_PROJECT_ROOT = None
        raise


def resolve_project_file(relative_path, suffix, max_bytes):
    return _resolve_project_input(relative_path, suffix, max_bytes)


def _resolve_project_input(relative_path, suffix=None, max_bytes=None):
    """Resolve a directory, or a regular file of the specified type and size."""
    if not isinstance(relative_path, str) or not relative_path.strip() or "\x00" in relative_path:
        raise ProjectInputError("unexpected_input_path")
    supplied = Path(relative_path)
    if (supplied.anchor or ".." in supplied.parts or ":" in relative_path
            or (suffix is not None and supplied.suffix.lower() != suffix)):
        raise ProjectInputError("unexpected_input_path")
    root = project_root()
    try:
        path = (root / supplied).resolve(strict=True)
        if not path.is_relative_to(root) or (suffix is not None and path.suffix.lower() != suffix):
            raise ProjectInputError("input_outside_project")
        info = path.stat()
        if suffix is None:
            if not S_ISDIR(info.st_mode):
                raise ProjectInputError("input_not_directory")
            return path
        if not S_ISREG(info.st_mode):
            raise ProjectInputError("input_not_regular_file")
        if info.st_size > max_bytes:
            raise ProjectInputError("input_too_large")
        with path.open("rb"):
            pass
    except FileNotFoundError:
        raise ProjectInputError("input_not_found_in_project") from None
    except PermissionError:
        raise ProjectInputError("input_access_denied") from None
    except (OSError, RuntimeError):
        raise ProjectInputError("input_unavailable") from None
    return path


def run_json(script, args):
    """Run a fixed repository script; no shell, caller-controlled script or raw options."""
    try:
        proc = subprocess.run(
            [sys.executable, str(script), *args], cwd=ROOT,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=45, check=False,
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        if len(proc.stdout) > MAX_RESULT_BYTES:
            return None, proc.returncode, "output_limit"
        if proc.returncode not in (0, 1, 2):
            return None, proc.returncode, "checker_failed"
        try:
            data = json.loads(proc.stdout.decode("utf-8-sig"))
            # A decoder can emit unpaired surrogate escapes from source CAD
            # bytes. JSON accepts them in escape form; MCP clients may not.
            json.dumps(data, ensure_ascii=False).encode("utf-8")
        except UnicodeError:
            return None, proc.returncode, "checker_report_contains_undecodable_text"
        except ValueError:
            return None, proc.returncode, "no_structured_result"
        return data, proc.returncode, None
    except subprocess.TimeoutExpired:
        return None, None, "checker_timeout"
    except OSError:
        return None, None, "checker_start_failed"


def configure_owner_review_pin(pin):
    from owner_sources import digest, InputError
    global _OWNER_REVIEW_PIN
    try:
        _OWNER_REVIEW_PIN = digest(pin)
    except InputError as exc:
        raise ProjectInputError(str(exc)) from None


def review_owner_package(case, track="auto"):
    """Delegate to the exact local owner CLI. Caller cannot set issuance trust."""
    from owner_sources import CASE_LIMIT
    if track not in ("auto", "drawing", "boq", "both"):
        return unknown("unsupported_review_track")
    try:
        resolve_project_file(case, ".json", CASE_LIMIT)
        root = project_root()
    except ProjectInputError as exc:
        return unknown(str(exc))
    args = ["--project-root", str(root), "--track", track]
    if _OWNER_REVIEW_PIN is not None:
        args += ["--pin", _OWNER_REVIEW_PIN]
    data, _, error = run_json(ROOT / "scripts" / "owner_review.py", [*args, "--", case])
    return unknown(error) if error else data


def screen_owner_inputs(inputs):
    """Read only named files inside the operator-approved project root."""
    if (not isinstance(inputs, list) or not 0 < len(inputs) <= 8 or
            not all(isinstance(p,str) and 0 < len(p) <= 250 for p in inputs)):
        return unknown("cold_input_list_invalid")
    try:
        root = project_root()
    except ProjectInputError as exc:
        return unknown(str(exc))
    data, _, error = run_json(ROOT / "scripts" / "owner_cold.py",
                              ["--project-root",str(root),"--",*inputs])
    return unknown(error) if error else data


def compact(data):
    """Bound collections while retaining complete candidate records and original counts."""
    if isinstance(data, list):
        return [compact(item) for item in data]
    if not isinstance(data, dict):
        return data
    result = {}
    omitted = {}
    for key, value in data.items():
        if key in PREVIEW_FIELDS and isinstance(value, list) and len(value) > MAX_ITEMS:
            omitted[key] = len(value) - MAX_ITEMS
            value = value[:MAX_ITEMS]
        result[key] = compact(value)
    if omitted:
        result["omitted_counts"] = omitted
    return result


def check(name, drawing, options=()):
    if name not in CHECKERS:
        return unknown("unsupported_checker")
    try:
        path = resolve_drawing(drawing)
    except (ValueError, OSError, RuntimeError, TypeError):
        return unknown("drawing_unavailable_or_outside_project")
    if name == "check_input_gates.py":
        options = (*options, "--summary")
    data, code, error = run_json(ROOT / "scripts" / name,
                                 [str(path), *options, "--json"])
    if error or not isinstance(data, dict):
        if error == "no_structured_result" and code == 2:
            return unknown("dxf_unreadable_or_checker_rejected_input")
        return unknown(error or "invalid_checker_result")
    # Input gate reports may contain external reference paths. Do not return
    # these paths or free-form diagnostics to the client.
    if name == "check_input_gates.py":
        data = {k: data[k] for k in ("insunits", "unit_name", "xref_inserts", "xref_definition_count",
                "proxy_entities", "max_nesting_depth", "cyclic_block_reference",
                "modelspace_entities", "paperspace_entities", "paper_layout_count", "paper_layouts",
                "duplicate_extra")
                if k in data}
        data["scope"] = "input quality report only"
    else:
        data = {k: v for k, v in data.items() if k != "passed"}
    if name == "check_semantics.py":
        data.pop("warnings", None)
    flag = data.get("screening_status")
    if code == 2 or flag not in ("FLAG", "NO_FLAG", "UNKNOWN"):
        flag = "UNKNOWN"
    return {"screening_status": flag, "compliance_status": "UNKNOWN",
            "checker_exit_code": code, "details": compact(data)}


def inspect(drawing, profile=None):
    try:
        drawing_path = resolve_drawing(drawing)
    except ProjectInputError as exc:
        failure = {**unknown("drawing_unavailable_or_outside_project"), "input_diagnostic": str(exc)}
        return {**failure, "input_quality": failure, "semantics": failure}
    options = ()
    if profile is not None:
        try:
            path = resolve_project_file(profile, ".json", 1024 * 1024)
        except (ValueError, OSError, RuntimeError, TypeError):
            return unknown("profile_unavailable_or_outside_project")
        options = (f"--config={path}",)
    data, code, error = run_json(ROOT / "scripts" / "check_semantics.py",
        [str(drawing_path), *options, "--with-input-quality", "--json"])
    if error or code != 0 or not isinstance(data, dict):
        if error == "no_structured_result" and code == 2:
            error = "dxf_unreadable_or_checker_rejected_input"
        failure = unknown(error or "invalid_checker_result")
        return {**failure, "input_quality": failure, "semantics": failure}
    return {"compliance_status": "UNKNOWN",
            **{section: {"screening_status": "UNKNOWN", "compliance_status": "UNKNOWN",
                         "checker_exit_code": code, "details": compact(data[section])}
               for section in ("input_quality", "semantics")}}


def width(drawing, min_width_mm, wall_layer, small_gap_register=None, small_gap_pin=None):
    if (not isinstance(min_width_mm, (int, float)) or isinstance(min_width_mm, bool)
            or not math.isfinite(min_width_mm) or min_width_mm <= 0
            or not isinstance(wall_layer, str) or not 0 < len(wall_layer) <= 255):
        return unknown("invalid_screening_parameters")
    options = (f"--min-width={min_width_mm}", f"--wall-layer={wall_layer}")
    if small_gap_register is not None or small_gap_pin is not None:
        if not digest(small_gap_pin):
            return unknown("external_register_pin_required")
        try:
            ref = resolve_project_file(small_gap_register, ".json", 1024 * 1024)
        except (ValueError, OSError, RuntimeError, TypeError):
            return unknown("register_unavailable_or_outside_project")
        options += (f"--small-gap-register={ref}", f"--small-gap-pin={small_gap_pin}")
    return check("check_clear_width.py", drawing, options)


def egress(drawing, category, fire_rating, floors, room_layer, exit_layer):
    if (category not in ("甲类", "乙类", "丙类")
            or fire_rating not in ("一级", "二级", "三级")
            or floors not in ("单层", "多层", "高层", "地下")
            or not all(isinstance(x, str) and 0 < len(x) <= 255
                       for x in (room_layer, exit_layer))):
        return unknown("invalid_screening_parameters")
    return check("check_egress_distance.py", drawing,
                 (f"--category={category}", f"--fire-rating={fire_rating}",
                  f"--floors={floors}", f"--room-layer={room_layer}",
                  f"--exit-layer={exit_layer}"))


def search(query, limit):
    if (not isinstance(query, str) or not query.strip() or len(query) > 500
            or query.lstrip().startswith("--")
            or type(limit) is not int or not 1 <= limit <= 20):
        return {"status": "UNKNOWN", "reason": "invalid_query", "candidates": []}
    data, code, error = run_json(ROOT / "rules" / "retrieve.py",
                                 ["--json", "--limit", str(limit), "--", query])
    if error:
        return {"status": "UNKNOWN", "reason": error, "candidates": []}
    if code == 1 and isinstance(data, dict) and data.get("status") in (
            "NO_EXACT_MATCH", "NO_CANDIDATES"):
        return {"status": data["status"], "requires_original_source_review": True,
                "candidates": []}
    if code != 0 or not isinstance(data, list) or not data:
        return {"status": "UNKNOWN", "reason": "no_structured_candidates",
                "candidates": []}
    return {"status": "CANDIDATES_ONLY", "requires_original_source_review": True,
            "candidate_count": len(data), "omitted_candidates": max(0, len(data) - limit),
            "candidates": data[:limit]}


def coverage(plan, screenings):
    if not isinstance(screenings, dict):
        return {"status": "UNKNOWN", "reason": "invalid_screenings"}
    try:
        return summarize(plan, {key: screening_to_decision(payload)
                                for key, payload in screenings.items()})
    except (ValueError, TypeError):
        return {"status": "UNKNOWN", "reason": "invalid_plan"}


def design_relations(package):
    """Only review supplied normalized observations; no additional file reads."""
    try:
        if len(json.dumps(package, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_RESULT_BYTES:
            return unknown("package_too_large")
        result = review_package(package)
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
            return unknown("result_too_large")
        return compact(result)
    except (ValueError, TypeError, RecursionError):
        return unknown("invalid_design_package")


def title_blocks(drawing, calibration=None):
    if calibration is None:
        return check("check_title_block.py", drawing)
    try:
        path=resolve_drawing(drawing)
        template=resolve_project_file(calibration,".json",1024*1024)
    except (ValueError,OSError,RuntimeError,TypeError):
        return unknown("drawing_or_calibration_unavailable")
    data,code,error=run_json(ROOT/"scripts"/"title_cells.py",
                            [str(path),"--calibration",str(template),"--json"])
    if error or not isinstance(data,dict) or code!=2:
        return unknown(error or "invalid_calibrated_title_result")
    return {"screening_status":"UNKNOWN","compliance_status":"UNKNOWN",
            "checker_exit_code":code,"details":compact(data)}


def quantity(drawing, profile, boq=None):
    try:
        path = resolve_drawing(drawing)
        mapping = [str(resolve_project_file(profile, ".json", MAX_RESULT_BYTES))] if profile is not None else []
        options = []
        if boq is not None:
            options = ["--boq", str(resolve_project_file(boq, ".csv", MAX_RESULT_BYTES))]
    except (ValueError, OSError, RuntimeError, TypeError):
        return unknown("drawing_profile_or_boq_unavailable")
    data, code, error = run_json(ROOT / "scripts" / "quantity_review.py",
                                 [str(path), *mapping, *options, "--summary"])
    if error or not isinstance(data, dict):
        return unknown(error or "invalid_quantity_result")
    # Detailed parse errors may contain local paths. CLI retains those diagnostics.
    data.pop("diagnostic", None)
    return {"screening_status": "UNKNOWN", "compliance_status": "UNKNOWN",
            "checker_exit_code": code, "details": compact(data)}


def review_frozen_case(case, pin, actions=None, replay=None):
    """Only run or replay a pre-frozen case. Never expose freeze or write options."""
    if not digest(pin):
        return unknown("invalid_case_pin")
    if actions is not None and (
            replay is not None or not isinstance(actions, list) or len(actions) > 4
            or any(not isinstance(a, str) or a not in REVIEW_ACTIONS for a in actions)
            or len(actions) != len(set(actions))):
        return unknown("invalid_review_actions")
    try:
        folder = _resolve_project_input(case)
        args = [str(folder), "--pin", pin]
        if actions is not None:  # [] discovers available actions, None runs the automatic policy.
            args.extend(["--actions", *actions])
        if replay is not None:
            report = resolve_project_file(replay, ".json", MAX_RESULT_BYTES)
            args.extend(["--replay", str(report)])
    except (OSError, RuntimeError, ValueError):
        return unknown("case_or_report_unavailable")
    data, code, error = run_json(ROOT / "scripts" / "review_cli.py", args)
    if (error or not isinstance(data, dict) or data.get("pin") != pin
            or data.get("compliance_status") != "UNKNOWN"
            or (code, data.get("status")) not in (
                (0, "CANDIDATE_VERIFIED"), (2, "NEEDS_ACTION"), (2, "UNKNOWN"))):
        return unknown(error or "invalid_case_result")
    # Preserve all evidence for replay. The subprocess size limit still applies.
    return data


def inspect_dwg(drawing, request=None):
    """Read from the permitted drawing directory; never run caller-specified code."""
    import dwg_evidence
    try:
        path = resolve_project_file(drawing, ".dwg", dwg_evidence.MAX_BYTES)
        return dwg_evidence.inspect(path, request)
    except ProjectInputError as exc:
        return dwg_evidence.unknown(str(exc))


def review_original_dwg(drawing, question, source_sha256=None, handles=None, max_items=8,
                        include_text=False):
    """Plan and take bound evidence from one authorized original, without command dispatch."""
    from dwg_evidence import MAX_BYTES
    from dwg_question import missing, review
    try:
        path = resolve_project_file(drawing, ".dwg", MAX_BYTES)
    except ProjectInputError as exc:
        return missing(str(exc))
    return review(path, question, source_sha256, handles, max_items, include_text)
