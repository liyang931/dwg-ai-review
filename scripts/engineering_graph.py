"""Evidence graph for top-level CAD representations and bounded associations."""

from collections import Counter
from math import isfinite
import re
import unicodedata

from ezdxf import bbox
from ezdxf.xclip import XClip
from shapely import box, LineString, Point, STRtree


GEOMETRY = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "HATCH", "INSERT"}
TEXT = {"TEXT", "MTEXT"}
LAYER_RULES = (
    ("steel_column", r"钢柱|steel[-_ ]?column", GEOMETRY),
    ("column", r"(?:s[-_])?column|(?:s[-_])?colu|柱构件|结构柱", GEOMETRY),
    ("beam", r"钢梁|(?:s[-_])?beam|梁构件", GEOMETRY),
    ("opening", r"洞口|(?:a[-_])?opening", GEOMETRY),
    ("stair", r"stair(?:\s*\(新增\))?|楼梯|钢梯", GEOMETRY),
    ("wall", r"(?:a[-_])?wall|墙体|隔墙|洁净隔墙", GEOMETRY),
    ("slab", r"(?:s[-_])?slab|楼板", GEOMETRY),
    ("anchor", r"bolt|锚栓|螺栓孔标注", GEOMETRY),
    ("pile", r"(?:z[-_])?(?:群桩基桩|桩中心线)|pile", GEOMETRY),
    ("pile_cap", r"(?:z[-_])?桩基承台|pile[-_ ]?cap", GEOMETRY),
    ("reinforcement", r"(?:floor[-_](?:up[-_])?)?rein|钢筋|支座钢筋", GEOMETRY),
    ("axis", r"axis(?:\d+|[_-]num)?|轴线|轴号", GEOMETRY),
    ("weld_annotation", r"weld|焊接标注", GEOMETRY | {"LEADER"}),
    ("duct", r"(?:[hm][-_])?duct(?:[-_](?:sa|ra|ea|fa))?|新风管|送风管|排风管|风管", GEOMETRY),
    ("pipe", r"(?:[pwm][-_])?pipe|给水管|排水管|消防管", GEOMETRY),
    ("cable_tray", r"(?:e[-_])?cable[-_ ]?tray|电缆桥架|桥架", GEOMETRY),
    ("ceiling", r"(?:a[-_])?ceiling|吊顶边界|吊顶", GEOMETRY),
    ("sprinkler", r"(?:fp[-_])?sprinkler|喷淋头|喷头", {"INSERT"}),
    ("equipment", r"(?:[hem][-_])?equipment|设备", {"INSERT"}),
)
LAYERS = [(role, re.compile(pattern, re.I), types) for role, pattern, types in LAYER_RULES]
MODEL_INSERT_RULES = (
    ("fan_filter_unit", re.compile(r"h[-_]ffu(?:[-_ ].+)?", re.I), re.compile(r"ffu[-_ ].+", re.I)),
    ("valve", re.compile(r"h[-_]pipe[-_]fit", re.I), re.compile(r"(?:蝶阀|球阀|闸阀|止回阀)(?:[-_ ].+)?")),
)
LABELS = (
    ("steel_column", re.compile(r"(?:GZ|SC)\d{1,3}[A-Z]?", re.I)),
    ("column", re.compile(r"(?:KZ|XZ|QZ)\d{1,3}[A-Z]?", re.I)),
    ("beam", re.compile(r"(?:GL|KL|TL|WKL)\d{1,3}[A-Z]?", re.I)),
)
SAFE_NUMBER = re.compile(r"\d{1,8}(?:\.\d{1,4})?")
REFERENCE_ROLES = {role for role, _ in LABELS}
MAX_ASSOCIATION_ENTITIES = 8000


def normalized(value):
    return unicodedata.normalize("NFKC", value).strip()


def entity_ref(entity):
    return {"handle": entity.dxf.handle, "layout": "Model", "layer": entity.dxf.layer,
            "entity_type": entity.dxftype()}


def classify(entity):
    kind = entity.dxftype()
    layer = normalized(entity.dxf.layer)
    if kind in TEXT:
        return ("text_annotation", "entity_type")
    if kind in {"DIMENSION", "LEADER", "MULTILEADER"}:
        return ("dimension" if kind == "DIMENSION" else "leader_annotation", "entity_type")
    if kind == "INSERT":
        block = normalized(entity.dxf.name)
        for role, layer_pattern, block_pattern in MODEL_INSERT_RULES:
            if layer_pattern.fullmatch(layer) and block_pattern.fullmatch(block):
                return role, "exact_layer_and_block_signature"
    for role, pattern, allowed in LAYERS:
        if kind in allowed and pattern.fullmatch(layer):
            return (role, "exact_layer_and_entity_type")
    return ("unknown", "no_supported_evidence")


def shape(entity):
    kind = entity.dxftype()
    if kind == "INSERT":
        if entity.mcount != 1 or entity.block() is None or XClip(entity).has_clipping_path:
            return None
        vertices = [entity.ocs().to_wcs(entity.dxf.insert)]
    elif kind == "LINE":
        vertices = [entity.dxf.start, entity.dxf.end]
    elif kind == "LWPOLYLINE" and not entity.has_arc:
        vertices = list(entity.vertices_in_wcs())
        if entity.closed and vertices:
            vertices.append(vertices[0])
    else:
        return None
    coords = [(p.x, p.y) for p in vertices]
    if not coords or not all(isfinite(n) for xy in coords for n in xy):
        return None
    return Point(coords[0]) if len(coords) == 1 else LineString(coords)


def symbol_bounds(entity, cache):
    """Conservative WCS envelope of flat block graphics, never the INSERT anchor.

    Cache only definition-local bounds, scoped to one drawing. ATTRIB text
    is annotation, not the physical symbol. Unknown graphics cannot be
    dropped silently by bbox.extents.
    """
    if shape(entity) is None or entity.dxf.extrusion != (0, 0, 1):
        return None
    name = entity.dxf.name
    if name not in cache:
        block = entity.block()
        cache[name] = None
        if len(block) > 256:
            return None
        items = [e for e in block if e.dxftype() != "ATTDEF"]
        supported = {"LINE", "LWPOLYLINE", "CIRCLE", "ARC", "ELLIPSE", "HATCH"}
        if not items or any(e.dxftype() not in supported or e.dxf.get("invisible", 0)
                            or (e.dxftype() == "LWPOLYLINE" and e.has_width)
                            for e in items):
            return None
        extents = list(bbox.multi_flat(items, fast=True))
        if len(extents) != len(items) or any(not b.has_data for b in extents):
            return None
        points = [p for b in extents for p in (b.extmin, b.extmax)]
        if not all(isfinite(n) for p in points for n in p):
            return None
        cache[name] = tuple(bbox.BoundingBox(points).cube_vertices())
    if cache[name] is None:
        return None
    corners = list(entity.matrix44().transform_vertices(cache[name]))
    if any(not isfinite(n) for p in corners for n in p):
        return None
    xs, ys = [p.x for p in corners], [p.y for p in corners]
    if min(xs) == max(xs) or min(ys) == max(ys):
        return None
    return box(min(xs), min(ys), max(xs), max(ys))


def label_link_candidates(geometry_by_role, labels):
    trees = {role: (STRtree([item[0] for item in items]), items)
             for role, items in geometry_by_role.items() if items}
    associations = []
    ambiguous = 0
    unsupported = 0
    for role, code, label, p, distance in labels:
        if role not in trees:
            unsupported += 1
            continue
        tree, items = trees[role]
        nearest = tree.query(p.buffer(distance))
        matches = [(items[index][0].distance(p), items[index][1]) for index in nearest
                   if items[index][0].distance(p) <= distance]
        if len(matches) != 1:
            ambiguous += int(bool(matches))
            unsupported += int(not matches)
            continue
        separation, entity = matches[0]
        associations.append({"type": "near_compatible_symbol", "code": code,
                             "annotation": entity_ref(label), "representation": entity_ref(entity),
                             "distance_drawing_units": round(separation, 3)})
    return associations, ambiguous, unsupported


def hardcoded_dimensions(doc):
    """Review an explicit linear label and a same-basis definition measurement."""
    candidates = []
    checked = 0
    if doc.units != 4:
        return checked, candidates
    for dim in doc.modelspace().query("DIMENSION"):
        shown = dim.dxf.get("text", "").strip()
        if dim.dimtype not in (0, 1) or not SAFE_NUMBER.fullmatch(shown):
            continue
        style = dim.override()
        if style.get("dimlfac", 1) != 1 or style.get("dimlunit", 2) != 2:
            continue
        measurement = dim.get_measurement()
        if not isinstance(measurement, (float, int)) or not isfinite(measurement) or measurement <= 0:
            continue
        checked += 1
        nominal = float(shown)
        rounding_mm = 0.5 * (10 ** -int(style.get("dimdec", 0)))
        if abs(nominal - measurement) > max(2, rounding_mm, measurement * 0.005):
            candidates.append({"kind": "explicit_dimension_text_differs_from_definition",
                               "dimension": entity_ref(dim), "label_mm": nominal,
                               "definition_measurement_mm": round(measurement, 4),
                               "difference_mm": round(nominal - measurement, 4),
                               "definition_points": [list(dim.dxf.defpoint2), list(dim.dxf.defpoint3)]})
    return checked, candidates


def inspect_engineering(doc, include_entities=False):
    model = doc.modelspace()
    counts = Counter()
    entity_rows = []
    geometry_by_role = {role: [] for role in sorted(REFERENCE_ROLES)}
    labels = []
    symbol_cache = {}
    association_enabled = len(model) <= MAX_ASSOCIATION_ENTITIES
    for entity in model:
        role, basis = classify(entity)
        counts[role] += 1
        if include_entities:
            entity_rows.append({**entity_ref(entity), "role": role, "basis": basis})
        if not association_enabled:
            continue
        if role in REFERENCE_ROLES:
            geometry = (symbol_bounds(entity, symbol_cache) if entity.dxftype() == "INSERT"
                        else shape(entity))
            if geometry is not None:
                geometry_by_role[role].append((geometry, entity))
        if entity.dxftype() == "TEXT":
            code = normalized(entity.dxf.text)
            anchor = entity.ocs().to_wcs(entity.get_placement()[1])
            height = entity.dxf.height
            if isfinite(height) and height > 0 and all(isfinite(v) for v in anchor):
                labels.extend((expected, code, entity, Point(anchor.x, anchor.y), height * 2)
                              for expected, pattern in LABELS if pattern.fullmatch(code))
    associations, ambiguous, unmatched = label_link_candidates(geometry_by_role, labels)
    checked, issues = hardcoded_dimensions(doc)
    report = {"status": "CANDIDATES_ONLY", "compliance_status": "UNKNOWN",
              "scope": "top-level model-space representation roles; no inferred component totals",
              "role_counts": dict(sorted(counts.items())), "unknown_count": counts["unknown"],
              "modelspace_entities": len(model), "annotation_association_executed": association_enabled,
              "related_candidate_count": len(associations), "ambiguous_label_count": ambiguous,
              "unmatched_label_count": unmatched, "explicit_linear_dimension_count": checked,
              "dimension_flag_count": len(issues)}
    if include_entities:
        report["entities"] = entity_rows
    report["relations"] = associations if include_entities else associations[:8]
    report["dimension_flags"] = issues if include_entities else issues[:8]
    return report
