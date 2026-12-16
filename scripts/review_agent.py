"""Bounded tool loop. A host selects actions or uses the documented local policy."""
import json

import ezdxf
from shapely.errors import ShapelyError

from component_views import inspect_components
from quantity_review import view_measurements
from review_gate import accept, preflight
from review_snapshot import Gap, JSON_LIMIT, document, freeze, limited_bytes, snapshot
from review_trust import canonical_hash

MAX_ACTIONS = 4


def _inspect(doc, scope, full):
    graph = inspect_components(doc, include_details=full)
    links = {link["instance_tag"]: link for link in graph["cross_view_links"]}
    pairs = []
    for tag in scope["tags"]:
        rows = links.get(tag, {}).get("evidence", [])
        if len(rows) != 2 or any(row["kind"] != scope["kind"] for row in rows):
            continue
        plan, other = sorted(rows, key=lambda row: row["view_kind"] != "plan")
        if plan["view_id"] == scope["plan_view"]:
            pairs.append({"tag": tag, "plan_handle": plan["representation"]["handle"],
                          "other_handle": other["representation"]["handle"]})
    missing = [t for t in scope["tags"] if t not in {p["tag"] for p in pairs}]
    return pairs, {"links_read": len(links), "links_total": graph["cross_view_link_count"],
                   "unresolved_tags": missing}


def _measure(doc, scope, event):
    graph = inspect_components(doc, include_details=True)
    for row in view_measurements(doc, graph, []):
        if row["view"]["view_id"] == scope["plan_view"] and row["kind"] == scope["kind"]:
            if row["rejected"]:
                event.update(plan_view=scope["plan_view"], kind=scope["kind"],
                             rejected=row["rejected"][:8])
                raise Gap(row["rejected"][0]["reason"])
            if row["selected_view_quantity"] is not None:
                if row["selected_view_quantity"] != len(scope["tags"]):
                    # Report only witnesses; a mismatching subtotal is not a result.
                    extra = [item["representation"]["handle"] for item in row["evidence"]
                             if item.get("instance_tag") not in scope["tags"]]
                    event.update(plan_view=scope["plan_view"], kind=scope["kind"],
                                 rejected=[{"handle": h, "reason": "unregistered_plan_member"}
                                           for h in extra[:8]])
                    raise Gap("plan_measurement_incomplete_or_ambiguous")
                return {"quantity": row["selected_view_quantity"], "unit": row["unit"]}
    raise Gap("plan_selection_missing_duplicate_or_rejected")


def _run(root, pin, actions, result):
    raw, scope, _, hashes = snapshot(root, pin)
    doc = preflight(raw, scope, hashes)
    result.update(scope=scope, hashes=hashes,
                  controller="local_policy" if actions is None else "host")
    if actions is not None and (not isinstance(actions, list) or len(actions) > MAX_ACTIONS):
        raise Gap("invalid_action_budget")
    proposal = {}
    done = result["actions"]
    for step in range(MAX_ACTIONS):
        available = []
        if "inspect_views" not in done:
            available.append("inspect_views")
        elif "items" not in proposal:
            available.append("expand_views")
        if scope["goal"] == "cross_view_count" and "measure_plan" not in done:
            available.append("measure_plan")
        if not available:
            available.append("submit")
        available.append("stop")

        if actions is not None and step == len(actions):
            return {**result, "status": "NEEDS_ACTION", "available_actions": available}
        # Deterministic order is a fallback, never labeled model reasoning.
        action = available[0] if actions is None else actions[step]
        if action not in available:
            raise Gap("action_not_available")
        done.append(action)
        event = {"tool": action}
        result["trace"].append(event)
        if action == "stop":
            raise Gap("host_stopped_for_local_evidence")
        if action in ("inspect_views", "expand_views"):
            items, summary = _inspect(doc, scope, action == "expand_views")
            event.update(summary)
            if not summary["unresolved_tags"]:
                proposal["items"] = items
            elif action == "expand_views":
                raise Gap("cross_view_pair_unresolved_after_full_read")
        elif action == "measure_plan":
            proposal.update(_measure(doc, scope, event))
            event["selection"] = "single_plan_view"
        elif action == "submit":
            if actions is not None and len(actions) != len(done):
                raise Gap("actions_after_submission")
            candidate = accept(root, pin, proposal)
            return {**result, "status": "CANDIDATE_VERIFIED", "candidate": candidate}
    raise Gap("action_budget_exhausted")


def run(root, pin, actions=None, replay=None):
    result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
              "pin": pin, "actions": [], "trace": []}
    try:
        if replay is not None:
            previous = document(limited_bytes(replay))
            if (actions is not None or previous.get("pin") != pin
                    or previous.get("controller") not in ("local_policy", "host")):
                raise Gap("invalid_replay_context")
            if previous["controller"] == "host":
                actions = previous.get("actions")
        current = _run(root, pin, actions, result)
        if replay is not None and canonical_hash(current) != canonical_hash(previous):
            raise Gap("saved_report_differs_from_recalculation")
        return current
    except Gap as exc:
        return {**result, "reason": str(exc)}
    except (OSError, ValueError, TypeError, LookupError, ArithmeticError, AttributeError,
            RecursionError, ezdxf.DXFError, ShapelyError):
        return {**result, "reason": "unreadable_case_or_report"}


def run_cli(args):
    error = {"status": "UNKNOWN", "compliance_status": "UNKNOWN", "pin": args.pin}
    try:
        if args.freeze is not None:
            result = freeze(args.input, args.freeze)
        else:
            result = run(args.input, args.pin, args.actions, args.replay)
        data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(data) + 2 > JSON_LIMIT:
            raise Gap("report_size_limit")
        if args.save is not None:
            with args.save.open("xb") as stream:
                stream.write(data)
    except Gap as exc:
        result = {**error, "reason": str(exc)}
    except (OSError, ValueError):
        result = {**error, "reason": "cannot_create_new_snapshot_or_report"}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result["status"] in ("FROZEN", "CANDIDATE_VERIFIED") else 2
