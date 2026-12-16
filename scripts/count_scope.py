"""Conservative membership checks for countable 2D marks in model-space plans."""
from collections import defaultdict

from ezdxf.xclip import XClip
from shapely import STRtree, box

from component_views import MODEL_BUDGET, definition_signature, symbol_footprint
from engineering_graph import classify
from review_snapshot import Gap

UNSUPPORTED = "unsupported_nested_array_or_clipped_symbol"


def visible(doc, entity, inherited_layer=None):
    layer = entity.dxf.layer
    if inherited_layer and layer == "0":
        layer = inherited_layer
    if entity.dxf.invisible or (entity.dxftype() == "ATTRIB" and entity.is_invisible):
        raise Gap("hidden_evidence")
    if layer not in doc.layers:
        raise Gap("undefined_evidence_layer")
    entry = doc.layers.get(layer)
    if entry.is_frozen() or entry.is_off():
        raise Gap("hidden_evidence")


def _visible_symbol(doc, insert):
    visible(doc, insert)
    if (insert.dxf.row_count != 1 or insert.dxf.column_count != 1
            or insert.block() is None or XClip(insert).has_clipping_path):
        raise Gap(UNSUPPORTED)
    if insert.dxf.name.startswith("*"):
        raise Gap("unsupported_nested_or_dynamic_symbol")
    for item in insert.block():
        if item.dxftype() == "INSERT":
            raise Gap("unsupported_nested_or_dynamic_symbol")
        if item.dxftype() != "ATTDEF":
            visible(doc, item, insert.dxf.layer)


def _visible_frame(doc, view):
    for source in (view["boundary_evidence"], view["caption_evidence"]):
        visible(doc, doc.entitydb[source["handle"]])


def checked_footprint(doc, views, row):
    """Validate every link actually used for a registered symbol or plan candidate."""
    view = views[row["view_id"]]
    _visible_frame(doc, view)
    for legend in row.get("legend", []):
        region = views[legend["view_id"]]
        _visible_frame(doc, region)
        visible(doc, doc.entitydb[legend["caption"]["handle"]])
        mark = doc.entitydb[legend["symbol"]["handle"]]
        _visible_symbol(doc, mark)
        _contained(mark, region, views)
    insert = doc.entitydb[row["representation"]["handle"]]
    _visible_symbol(doc, insert)
    if row.get("instance_tag_handle"):
        visible(doc, doc.entitydb[row["instance_tag_handle"]], insert.dxf.layer)
    return _contained(insert, view, views)


def _contained(insert, view, views):
    footprint = symbol_footprint(insert)
    if footprint is None:
        raise Gap("symbol_extent_unresolved")
    if (not box(*view["bounds_xy"]).covers(footprint)
            or any(box(*v["bounds_xy"]).intersects(footprint)
                   for v in views.values() if v != view)):
        raise Gap("ambiguous_symbol_extent")
    return footprint


def _placements(model):
    """Walk actual paths, not one copy per definition. Never count expanded members."""
    remaining = MODEL_BUDGET

    def walk(ref, parent, root, path):
        nonlocal remaining
        name = ref.dxf.name.casefold()
        size = ref.dxf.row_count * ref.dxf.column_count
        if name in path or len(path) >= 16 or size < 1 or size > min(remaining, 4096):
            raise Gap("count_scope_traversal_incomplete")
        remaining -= size
        instances = (ref,) if size == 1 else ref.multi_insert()
        for instance in instances:
            transform = instance.matrix44()
            if parent is not None:
                transform = transform @ parent
            yield ref, transform, root, bool(path)
            block = ref.block()
            if block is not None:
                for child in block.query("INSERT"):
                    yield from walk(child, transform, root, path + (name,))

    for ref in model.query("INSERT"):
        yield from walk(ref, None, ref.dxf.handle, ())


def membership_gaps(doc, views, groups):
    """Return at most one blocking witness per (plan, kind); never claim a design total.

    A point-only detector misses symbols whose base point is outside a plan. Even a
    geometry detector may omit arrays, clipped aliases or nested marks. Compare all
    possibly relevant placements to the selected plan(s), independently of grouping.
    """
    members = {}
    by_name, by_shape = defaultdict(set), defaultdict(set)
    signatures = {}

    def signature(ref):
        name = ref.dxf.name.casefold()
        if name not in signatures:
            signatures[name] = definition_signature(ref.block())
        return signatures[name]

    for (view_id, kind, basis), rows in groups.items():
        if basis != "insert_count":
            continue
        members[view_id, kind] = {r["representation"]["handle"] for r in rows}
        for row in rows:
            ref = doc.entitydb[row["representation"]["handle"]]
            by_name[ref.dxf.name.casefold()].add(kind)
            if row.get("legend") and signature(ref) is not None:
                by_shape[signature(ref)].add(kind)
    if not members:
        return {}
    plan_ids = list(dict.fromkeys(view for view, _ in members))
    tree = STRtree([box(*views[view_id]["bounds_xy"]) for view_id in plan_ids])
    roles = {kind for _, kind in members}
    blocked = {}
    try:
        for ref, transform, root, nested in _placements(doc.modelspace()):
            kinds = by_name.get(ref.dxf.name.casefold(), set()) | {classify(ref)[0]}
            if by_shape:
                kinds |= by_shape.get(signature(ref), set())
            kinds &= roles
            if not kinds:
                continue
            footprint = symbol_footprint(ref, transform)
            if footprint is None:
                hit_ids = plan_ids  # no reliable exclusion, restrict to relevant kinds
            else:
                hit_ids = (plan_ids[i] for i in tree.query(footprint, predicate="intersects"))
            unsupported = (nested or ref.dxf.row_count != 1 or ref.dxf.column_count != 1
                           or XClip(ref).has_clipping_path)
            for view_id in hit_ids:
                for kind in sorted(kinds):
                    key = (view_id, kind)
                    if key not in members or key in blocked:
                        continue
                    if unsupported or footprint is None or root not in members[key]:
                        reason = UNSUPPORTED if unsupported else "plan_symbol_membership_unresolved"
                        blocked[key] = {"handle": root, "source_handle": ref.dxf.handle,
                                        "reason": reason}
    except Gap as exc:
        # The traversal could not show which plan is unaffected. Do not return a subtotal.
        for key in members:
            blocked.setdefault(key, {"handle": None, "reason": str(exc)})
    return blocked
