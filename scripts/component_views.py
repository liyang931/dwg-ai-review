"""Build CAD representation candidates from local legends and bounded views."""
from collections import Counter, defaultdict
from math import hypot, isfinite
import re

from ezdxf import bbox
from shapely import Point, Polygon, STRtree, box

from equipment_schedule import schedules
from engineering_graph import classify, entity_ref, normalized, shape, symbol_bounds
from title_grid import GRID_TYPES, frame_text, read_text
from title_inventory import FIELDS, grid_label


VIEW_KIND = re.compile(
    r"(?P<plan>平面图|平面布置图|floor plan|ceiling plan)|"
    r"(?P<section>剖面图|section)|(?P<elevation>立面图|elevation)|"
    r"(?P<detail>详图|大样图|detail)|(?P<system>系统图|system diagram|schematic)|"
    r"(?P<legend>图例|legend)", re.I)
ROLE_TEXT = {
    "fan_filter_unit": r"ffu|风机过滤机组",
    "valve": r"蝶阀|球阀|闸阀|止回阀|调节阀|防火阀|valve|fire damper",
    "equipment": r"设备|equipment",
    "duct": r"风管|duct",
    "pipe": r"管道|管线|pipe",
    "partition": r"隔墙|partition",
    "ceiling": r"吊顶|ceiling",
    "sprinkler": r"喷淋头|sprinkler",
}
COUNT_ROLES = {"fan_filter_unit", "valve", "equipment", "sprinkler", "steel_column", "opening"}
MEASUREMENT_TEXT = {
    "duct": re.compile(r"(?:新风|送风|回风|排风)?风管中心线|duct cent(?:er|re)line", re.I),
    "pipe": re.compile(r"(?:给水|排水|消防)?管(?:道|线)?中心线|pipe cent(?:er|re)line", re.I),
    "partition": re.compile(r"隔墙中心线|partition cent(?:er|re)line", re.I),
    "ceiling": re.compile(r"吊顶(?:边界|轮廓)|ceiling (?:boundary|outline)", re.I),
}
MEASUREMENT_BASIS = {kind: "gross_outline" if kind == "ceiling" else "centerline"
                     for kind in MEASUREMENT_TEXT}
ROLE_PATTERNS = {kind: re.compile(pattern, re.I) for kind, pattern in ROLE_TEXT.items()}
REFERENCE_VIEWS = {"section", "elevation", "detail", "system"}
INSTANCE_TAGS = {"设备编号", "构件编号", "instance_id", "equipment_id", "asset_id"}
ID_VALUE = re.compile(r"[A-Z][A-Z0-9_.-]{0,29}[-_][A-Z0-9]{1,16}", re.I)
MODEL_BUDGET = 80000


def heading(value):
    """Require an actual caption, not an inline note or a drawing reference."""
    if len(value) > 64 or re.search(r"详见|参见|见图|see |ref\.|说明|索引", value, re.I):
        return None
    matches = list(VIEW_KIND.finditer(value))
    if len(matches) != 1 or matches[0].end() != len(value):
        return None
    match = matches[0]
    if match.lastgroup == "legend" and match.start() != 0:
        return None
    return match.lastgroup


def rectangular_outline(entity):
    if entity.dxftype() != "LWPOLYLINE" or not entity.closed or len(entity) != 4:
        return None
    line = shape(entity)
    if line is None:
        return None
    polygon = Polygon(line)
    if polygon.is_valid and polygon.area and polygon.equals(box(*polygon.bounds)):
        return polygon
    return None


def view_regions(model, captions):
    rectangles = []
    for entity in model.query("LWPOLYLINE"):
        polygon = rectangular_outline(entity)
        if polygon is not None:
            rectangles.append((entity, polygon))
    frames = {}
    for ref in model.query("INSERT"):
        name = ref.dxf.name
        if (ref.mcount != 1 or not ref.dxf.extrusion.isclose((0, 0, 1))
                or ref.dxf.rotation % 90 != 0):
            continue
        if name not in frames:
            if shape(ref) is None:
                continue
            block, texts = frame_text(ref)
            frames[name] = (bbox.extents(entity for entity in block if entity.dxftype() in GRID_TYPES)
                            if block is not None
                            and set(FIELDS) <= {grid_label(raw) for _, raw, _ in texts}
                            else None)
        extent = frames[name]
        if extent is None or not extent.has_data or shape(ref) is None:
            continue
        points = list(ref.matrix44().transform_vertices([extent.extmin, extent.extmax]))
        if all(isfinite(n) for point in points for n in point) and points[0].z == points[1].z:
            a, b = points
            polygon = box(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))
            if polygon.area:
                rectangles.append((ref, polygon))
    tree = STRtree([polygon for _, polygon in rectangles])
    claimed = defaultdict(list)
    for entity, value, point, height in captions:
        kind = heading(value)
        if not kind or height <= 0:
            continue
        scopes = []
        for index in tree.query(point, predicate="within"):
            outline, polygon = rectangles[index]
            x1, y1, x2, y2 = polygon.bounds
            if min(x2 - x1, y2 - y1) >= height * 10:
                scopes.append((polygon.area, outline.dxf.handle, polygon, entity_ref(outline)))
        scopes.sort(key=lambda scope: scope[:2])
        if scopes and (len(scopes) == 1 or scopes[0][0] < scopes[1][0]):
            _, handle, polygon, outline = scopes[0]
            claimed[handle].append((entity, value, kind, polygon, outline))
    regions = []
    for handle, rows in claimed.items():
        if len(rows) != 1:
            continue
        entity, value, kind, polygon, outline = rows[0]
        regions.append(({"view_id": handle, "caption": value, "kind": kind,
                         "caption_evidence": entity_ref(entity),
                         "boundary_evidence": outline,
                         "boundary_basis": ("title_frame_extents" if outline["entity_type"] == "INSERT"
                                            else "closed_rectangular_outline"),
                         "bounds_xy": list(polygon.bounds)}, polygon))
    return regions


def geometry_signature(insert):
    """Fingerprint bounded, flat vector symbols independently of the block name.

    Preserve primitive endpoints and ratios. Prefer abstention for unsupported
    entities, nested blocks, curves with bulges and incomplete insert geometry.
    """
    if shape(insert) is None:
        return None
    return definition_signature(insert.block())


def definition_signature(block):
    """Fingerprint the definition even if a particular reference is clipped or arrayed."""
    primitives = []
    if block is None or not 2 <= len(block) <= 64:
        return None
    for entity in block:
        kind = entity.dxftype()
        if kind == "ATTDEF":
            continue
        if kind == "CIRCLE":
            center = entity.dxf.center
            if entity.dxf.extrusion != (0, 0, 1) or center.z != 0:
                return None
            primitives.append(("circle", [(center.x, center.y)], entity.dxf.radius))
            continue
        if kind == "LINE":
            vertices = [entity.dxf.start, entity.dxf.end]
        elif kind == "LWPOLYLINE" and not entity.has_arc:
            vertices = list(entity.vertices_in_wcs())
            if entity.closed and vertices:
                vertices.append(vertices[0])
        else:
            return None
        if len(vertices) > 96 or any(p.z != 0 for p in vertices):
            return None
        primitives.extend(("edge", [(a.x, a.y), (b.x, b.y)], 0)
                          for a, b in zip(vertices, vertices[1:]) if a != b)
    if not 3 <= len(primitives) <= 128:
        return None
    x_values = [x + sign * radius for _, points, radius in primitives
                for x, _ in points for sign in (-1, 1)]
    y_values = [y + sign * radius for _, points, radius in primitives
                for _, y in points for sign in (-1, 1)]
    if any(not isfinite(n) for n in (*x_values, *y_values)):
        return None
    origin_x, origin_y = min(x_values), min(y_values)
    span = max(max(x_values) - origin_x, max(y_values) - origin_y)
    if not isfinite(span) or span <= 0:
        return None
    return tuple(sorted((kind, round(radius / span, 5), tuple(sorted(
        (round((x - origin_x) / span, 5), round((y - origin_y) / span, 5))
        for x, y in points))) for kind, points, radius in primitives))



def symbol_footprint(insert, matrix=None):
    """Exact WCS XY envelope of supported flat marks, not ATTRIB text or base points.

    Unknown geometry is not safe to exclude from a view. Avoid bbox.extents([insert]):
    it mixes tag glyphs with the symbol and silently skips several entity classes.
    """
    block = insert.block()
    if block is None or not 1 <= len(block) <= 64:
        return None
    transform = matrix if matrix is not None else insert.matrix44()
    points = []
    for item in block:
        kind = item.dxftype()
        if kind == "ATTDEF":
            continue
        if item.dxf.is_supported("thickness") and item.dxf.get("thickness", 0) != 0:
            return None
        if kind == "LINE":
            vertices = (item.dxf.start, item.dxf.end)
        elif kind == "LWPOLYLINE" and not item.has_arc and not item.has_width and len(item) <= 96:
            vertices = item.vertices_in_wcs()
        elif kind == "CIRCLE" and item.dxf.extrusion == (0, 0, 1):
            center = transform.transform(item.dxf.center)
            radius = item.dxf.radius
            if not isfinite(radius) or radius <= 0:
                return None
            # Affine image of a circle can be an ellipse (nonuniform scale).
            a = transform.transform_direction((radius, 0, 0))
            b = transform.transform_direction((0, radius, 0))
            if a.z or b.z:
                return None
            dx, dy = hypot(a.x, b.x), hypot(a.y, b.y)
            points.extend((center + (dx, dy, 0), center - (dx, dy, 0)))
            continue
        else:
            return None
        points.extend(transform.transform_vertices(vertices))
        if len(points) > 256:
            return None
    if (not points or any(not all(isfinite(n) for n in p) or p.z != points[0].z
                          for p in points)):
        return None
    x1, x2 = min(p.x for p in points), max(p.x for p in points)
    y1, y2 = min(p.y for p in points), max(p.y for p in points)
    return box(x1, y1, x2, y2) if x1 < x2 and y1 < y2 else None

def orientation_key(signature):
    """Compare block definitions under quarter-turns and reflections.

    Convert the existing five-place fingerprint to integers before reflecting
    coordinates. Offset each variant using its own extrema, including radii.
    This key is for retrieval only, never identity or measured size.
    """
    def variant(swap, sx, sy):
        coords = []
        for kind, radius, points in signature:
            pts = [(sx * round(p[int(swap)] * 100000),
                    sy * round(p[int(not swap)] * 100000)) for p in points]
            coords.append((kind, round(radius * 100000), pts))
        ox = min(x - r for _, r, pts in coords for x, _ in pts)
        oy = min(y - r for _, r, pts in coords for _, y in pts)
        return tuple(sorted((k, r, tuple(sorted((x-ox, y-oy) for x, y in pts)))
                            for k, r, pts in coords))

    return min(variant(swap, sx, sy) for swap in (False, True)
               for sx in (-1, 1) for sy in (-1, 1))


def schedule_peers(report, placements, signatures, details):
    """Separate same-shape/different-definition evidence from schedule counts."""
    rows = [row for row in report["rows"] if "legend" in row]
    if not rows:
        return
    keys = {}
    groups = defaultdict(list)
    legends = {row["legend"]["symbol"]["handle"] for row in rows}
    owners = defaultdict(set)
    handles = {}
    unsupported = 0
    for entity, view, bounds in placements:
        handle = entity.dxf.handle
        if not view or (view["kind"] != "plan" and handle not in legends):
            continue
        name = entity.dxf.name
        sig = signatures.get(name)
        if not sig or abs(entity.dxf.xscale) != abs(entity.dxf.yscale):
            unsupported += int(view["kind"] == "plan")
            continue
        if name not in keys:
            keys[name] = orientation_key(sig)
        key = keys[name]
        if handle in legends:
            handles[handle] = (name, key)
            owners[key].add(handle)
        else:
            groups[key].append((entity, view["view_id"]))
    report["plan_inserts_without_fingerprint"] = unsupported
    for row in rows:
        legend = row["legend"]
        handle = legend["symbol"]["handle"]
        if handle not in handles:
            legend["shape_search"] = {"status": "unsupported"}
            continue
        name, key = handles[handle]
        if len(owners[key]) != 1 or row["link"] in {"ambiguous_schedule", "ambiguous_legend"}:
            legend["shape_search"] = {"status": "ambiguous"}
            continue
        peers = [{"insert": entity_ref(e), "view_id": vid, "block_name": e.dxf.name}
                 for e, vid in groups[key] if e.dxf.name.casefold() != name.casefold()]
        legend["shape_search"] = {
            "status": "candidates_only" if peers else "no_alias_match",
            "other_definition_references": len(peers),
            "examples": peers if details else peers[:3]}



def explicit_identity(entity):
    if entity.dxftype() != "INSERT":
        return None
    values = [(normalized(att.dxf.text).upper(), att.dxf.handle)
              for att in entity.attribs if normalized(att.dxf.tag).casefold() in INSTANCE_TAGS
              and ID_VALUE.fullmatch(normalized(att.dxf.text))]
    return values[0] if len(values) == 1 else None


def locate(geom, tree, regions):
    if geom is None:
        return None
    hits = list(tree.query(geom, predicate="within"))
    # A partial intersection with another view is also ambiguous, even if one
    # view contains the representation in full.
    if len(hits) != 1 or len(tree.query(geom, predicate="intersects")) != 1:
        return None
    return regions[hits[0]][0]


def legend_templates(captions, inserts, regions, region_tree, signatures, footprints):
    templates = defaultdict(list)
    if not any(row["kind"] == "legend" for row, _ in regions):
        return templates
    points = [footprints[entity.dxf.handle] for entity in inserts]
    tree = STRtree(points)
    for source, value, point, height in captions:
        scope = locate(point, region_tree, regions)
        kinds = [kind for kind, pattern in ROLE_PATTERNS.items() if pattern.fullmatch(value)]
        if scope is None or scope["kind"] != "legend" or len(kinds) != 1 or height <= 0:
            continue
        matches = []
        for i in tree.query(point.buffer(4 * height)):
            position = points[i].centroid
            symbol_scope = locate(points[i], region_tree, regions)
            if (symbol_scope == scope and 0 < point.x - position.x <= 4 * height
                    and abs(point.y - position.y) <= height):
                matches.append(inserts[i])
        if len(matches) == 1:
            symbol = matches[0]
            signature = signatures.get(symbol.dxf.name)
            if signature is not None:
                templates[signature].append((kinds[0], entity_ref(source), entity_ref(symbol),
                                             scope["view_id"]))
    return templates


def labeled_geometry(captions, geometry, regions, region_tree):
    """Link an explicit measurement-basis annotation to one geometry in its plan."""
    possible = [(source, value, point, height, role)
                for source, value, point, height in captions
                for role, pattern in MEASUREMENT_TEXT.items() if pattern.fullmatch(value)]
    labels = defaultdict(list)
    if not regions or not possible:
        return labels
    candidates = [(entity, geom) for entity, geom in geometry
                  if entity.dxftype() in {"LINE", "LWPOLYLINE"}]
    tree = STRtree([geom for _, geom in candidates])
    for source, _, point, height, kind in possible:
        scope = locate(point, region_tree, regions)
        if scope is None or scope["kind"] != "plan":
            continue
        matches = [(entity, geom) for index in tree.query(point.buffer(2 * height))
                   for entity, geom in (candidates[index],)
                   if geom.distance(point) <= 2 * height
                   and entity.dxf.handle != scope["view_id"]
                   and locate(geom, region_tree, regions) == scope
                   and (kind != "ceiling" or (entity.dxftype() == "LWPOLYLINE" and entity.closed))]
        if len(matches) == 1:
            labels[matches[0][0].dxf.handle].append((kind, entity_ref(source)))
    return labels


def inspect_components(doc, include_details=False):
    model = doc.modelspace()
    report = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
              "scope": "model-space representations with local evidence"}
    if len(model) > MODEL_BUDGET:
        return {**report, "reason": "component_analysis_budget_exceeded"}
    captions = []
    for entity in model.query("TEXT MTEXT"):
        row = read_text(entity)
        if row is None:
            continue
        _, value, point = row
        height = entity.dxf.get("height" if entity.dxftype() == "TEXT" else "char_height", 0)
        if all(isfinite(n) for n in (point.x, point.y, height)) and 0 < height < 1e9:
            captions.append((entity, normalized(value), Point(point.x, point.y), height))
    regions = view_regions(model, captions)
    region_tree = STRtree([polygon for _, polygon in regions])
    inserts = list(model.query("INSERT"))
    signatures = {}
    if any(row["kind"] == "legend" for row, _ in regions):
        for entity in inserts:
            name = entity.dxf.name
            if name not in signatures and shape(entity) is not None:
                signatures[name] = geometry_signature(entity)
    cache = {}
    footprints = {e.dxf.handle: symbol_bounds(e, cache) for e in inserts} if regions else {}
    templates = legend_templates(captions, inserts, regions, region_tree, signatures, footprints)
    classify_all_linear = bool(regions) and any(
        pattern.fullmatch(value) for _, value, _, _ in captions for pattern in MEASUREMENT_TEXT.values())
    geometry = []
    for entity in model:
        role, basis = classify(entity)
        if (classify_all_linear or entity.dxftype() == "INSERT"
                or role in MEASUREMENT_TEXT or role == "wall"):
            geom = shape(entity)
            if geom is not None:
                geometry.append((entity, geom, role, basis))
    labels = labeled_geometry(captions, ((entity, geom) for entity, geom, _, _ in geometry),
                              regions, region_tree)
    observations = []
    placements = []
    uncertain = Counter()
    for entity, geom, base_role, basis in geometry:
        kind = entity.dxftype()
        footprint = footprints.get(entity.dxf.handle) if kind == "INSERT" else geom
        view = locate(footprint, region_tree, regions)
        if kind == "INSERT":
            placements.append((entity, view, footprint))
        donors = templates.get(signatures.get(entity.dxf.name), []) if kind == "INSERT" else []
        roles = {d[0] for d in donors}
        if len(roles) > 1 or (roles and base_role in COUNT_ROLES and base_role not in roles):
            uncertain["conflicting_symbol_evidence"] += 1
            continue
        role = next(iter(roles)) if roles else base_role
        if kind == "INSERT" and role in COUNT_ROLES:
            view = locate(symbol_footprint(entity), region_tree, regions)
        if view and view["kind"] == "legend":
            continue
        if role == "wall" and "隔墙" in normalized(entity.dxf.layer):
            role = "partition"
        measurement_labels = labels.get(entity.dxf.handle, [])
        measurement_kinds = {k for k, _ in measurement_labels}
        if measurement_kinds:
            if len(measurement_kinds) != 1 or role not in {"unknown", "wall", *measurement_kinds}:
                uncertain["conflicting_measurement_basis"] += 1
                continue
            role = next(iter(measurement_kinds))
        if role not in COUNT_ROLES | set(MEASUREMENT_TEXT) or (role in COUNT_ROLES and kind != "INSERT"):
            continue
        evidence = {"representation": entity_ref(entity), "kind": role,
                    "basis": "local_legend_geometry" if roles else basis,
                    "view_id": view["view_id"] if view else None,
                    "view_kind": view["kind"] if view else None}
        if kind == "INSERT":
            evidence["symbol_bounds_xy"] = list(footprint.bounds) if footprint is not None else None
            if regions and footprint is None:
                uncertain["symbol_extent_unresolved"] += 1
        if roles:
            evidence["legend"] = [{"caption": caption, "symbol": symbol, "view_id": view_id}
                                  for _, caption, symbol, view_id in donors[:4]]
        if measurement_labels:
            evidence.update(basis="explicit_measurement_caption",
                            measurement_basis=MEASUREMENT_BASIS[role],
                            measurement_labels=[caption for _, caption in measurement_labels[:4]])
        identity = explicit_identity(entity)
        if identity:
            evidence["instance_tag"], evidence["instance_tag_handle"] = identity
        observations.append(evidence)
    by_tag = defaultdict(list)
    for row in observations:
        if row.get("instance_tag") and row["view_id"]:
            by_tag[row["instance_tag"]].append(row)
    links = []
    for tag, rows in by_tag.items():
        if (len(rows) < 2 or len({r["kind"] for r in rows}) != 1
                or len({r["view_id"] for r in rows}) != len(rows)
                or sum(r["view_kind"] == "plan" for r in rows) != 1
                or any(r["view_kind"] not in REFERENCE_VIEWS | {"plan"} for r in rows)):
            uncertain["ambiguous_instance_tag"] += 1
            continue
        links.append({"type": "cross_view_identity_candidate", "instance_tag": tag, "evidence": rows})
    region_rows = [row for row, _ in regions]
    schedule = schedules(captions, placements, include_details, keep_rows=True)
    schedule_peers(schedule, placements, signatures, include_details)
    if not include_details:
        schedule["rows"] = schedule["rows"][:8]
    return {**report, "status": "CANDIDATES_ONLY" if observations else "UNKNOWN",
            "equipment_schedule": schedule,
            "views_count": len(regions), "observation_count": len(observations),
            "geometry_supported_count": sum(row["basis"] == "local_legend_geometry" for row in observations),
            "cross_view_link_count": len(links), "unresolved_counts": dict(uncertain),
            "kind_counts": dict(Counter(row["kind"] for row in observations)),
            "views": region_rows if include_details else region_rows[:8],
            "observations": observations if include_details else observations[:8],
            "cross_view_links": links if include_details else links[:8]}
