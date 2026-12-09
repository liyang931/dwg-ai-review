"""Associate title text with closed grid cells belonging to a frame instance."""

from collections import defaultdict
from math import isfinite
import re

from ezdxf.xclip import XClip
from shapely import LineString, Point, STRtree, polygonize, set_precision, union_all


TEXT_TYPES = {"TEXT", "MTEXT"}
GRID_TYPES = {"LINE", "LWPOLYLINE"}
MAX_FRAME_ENTITIES = 800
MAX_GRID_EDGES = 400
MAX_LAYOUT_TEXT = 24000
MAX_FRAMES = 160
MAX_DIRECTORY_ROWS = 300


def read_text(entity):
    kind = entity.dxftype()
    if kind == "MTEXT":
        raw, pos = entity.plain_text(), entity.dxf.insert
    else:
        raw = entity.dxf.text
        pos = entity.ocs().to_wcs(entity.get_placement()[1])
    if not raw.strip() or not all(isfinite(value) for value in pos):
        return None
    if any(0xD800 <= ord(ch) <= 0xDFFF or ch == "\ufffd" for ch in raw):
        return None
    return entity, raw.strip(), pos


def cell_faces(block):
    paths = []
    for entity in block:
        kind = entity.dxftype()
        if kind not in GRID_TYPES:
            continue
        if kind == "LINE":
            vertices = [entity.dxf.start, entity.dxf.end]
            if vertices[0] == vertices[1]:
                continue
        else:
            if entity.has_arc or len(entity) < 2:
                continue
            vertices = list(entity.vertices_in_wcs())
            if entity.closed:
                vertices.append(vertices[0])
        points = [(v.x, v.y) for v in vertices]
        if not all(isfinite(coord) for point in points for coord in point):
            continue
        paths.append(LineString(points))
        if len(paths) > MAX_GRID_EDGES:
            return []
    # Quantize sub-millimetre coordinate noise in the block's own system.
    # Faces must still have rectangular closed boundaries after noding.
    if not paths:
        return []
    noded = union_all([set_precision(path, .0001) for path in paths])
    faces = []
    for face in polygonize([noded]).geoms:
        x1, y1, x2, y2 = face.bounds
        area = (x2 - x1) * (y2 - y1)
        if area > 0 and not face.interiors and abs(face.area - area) < 0.005 * area:
            faces.append(face)
    return faces


def adjacent_right(cell, cells):
    x1, y1, x2, y2 = cell.bounds
    return [i for i, other in enumerate(cells)
            if abs(other.bounds[0] - x2) <= .001 and abs(other.bounds[1] - y1) <= .001
            and abs(other.bounds[3] - y2) <= .001 and x1 < x2 < other.bounds[2]]


def title_value(field, raw, parse_value):
    value = parse_value(field, raw)
    if field == "图号" and value and not (
            len(value) <= 35 and re.fullmatch(r"[\w./-]+", value) and any(ch.isdigit() for ch in value)):
        return None
    if field == "图名" and value and (len(value) > 100 or not any(ch.isalpha() for ch in value)
                                      or re.fullmatch(r"\w+-[0-9A-Z.-]+", value)):
        return None
    return value


def frame_text(ref):
    block = ref.block()
    if (block is None or block.block_record.is_xref or len(block) > MAX_FRAME_ENTITIES
            or ref.mcount != 1 or XClip(ref).has_clipping_path
            or not ref.dxf.extrusion.isclose((0, 0, 1))):
        return None, []
    return block, [row for entity in block if entity.dxftype() in TEXT_TYPES
                   if (row := read_text(entity)) is not None]


def grid_content(ref, block, own, loose_text):
    cells = cell_faces(block)
    if not cells:
        return cells, {}
    matrix = ref.matrix44()
    try:
        matrix.inverse()
    except ZeroDivisionError:
        return [], {}
    tree = STRtree(cells)
    cell_rows = defaultdict(list)
    source_rows = ([(e, raw, pos, True) for e, raw, pos in own] +
                   [(e, raw, matrix.transform(world), False) for e, raw, world in loose_text])
    for e, raw, pos, inside_block in source_rows:
        if abs(pos.z) > .01:
            continue
        anchor = Point(pos.x, pos.y)
        hits = [int(i) for i in tree.query(anchor) if cells[i].contains(anchor)]
        if len(hits) == 1:
            cell_rows[hits[0]].append((e, raw, inside_block))
    return cells, cell_rows


def identify_frame(ref, layout, loose_text, field_of, fields, parse_value):
    block, own = frame_text(ref)
    if block is None or {field_of(raw) for _, raw, _ in own}.intersection(fields) != set(fields):
        return None
    cells, cell_rows = grid_content(ref, block, own, loose_text)
    labels = defaultdict(list)
    values = defaultdict(list)
    for index, rows in cell_rows.items():
        for e, raw, inside_block in rows:
            field = field_of(raw)
            if field and inside_block:
                labels[field].append((index, e))
            elif not field:
                values[index].append((e, raw, inside_block))

    path = [{"insert_handle": ref.dxf.handle, "block_name": ref.dxf.name}]
    evidence = {field: [] for field in fields}
    matched = {}
    for field in fields:
        sources = labels[field]
        indices = {index for index, _ in sources}
        if len(indices) != 1:
            continue
        cell_index = next(iter(indices))
        proposed = [(e, raw, own_text, cell_index) for e, raw, own_text in values[cell_index]]
        valid = [item for item in proposed if title_value(field, item[1], parse_value)]
        if not valid:
            neighbors = adjacent_right(cells[cell_index], cells)
            if len(neighbors) == 1:
                i = neighbors[0]
                valid = [(e, raw, own_text, i) for e, raw, own_text in values[i]
                         if title_value(field, raw, parse_value)]
        if len(valid) != 1:
            continue
        entity, raw, own_text, index = valid[0]
        matched[field] = index
        evidence[field].append({"value": title_value(field, raw, parse_value), "raw": raw,
            "method": "frame_grid_cell", "handle": entity.dxf.handle, "layer": entity.dxf.layer,
            "layout": layout, "insert_path": path if own_text else [],
            "frame_insert_path": path, "label_handles": [e.dxf.handle for _, e in sources],
            "cell_bounds_in_block": list(cells[index].bounds)})
    distinct_handles = {ev[0]["handle"] for ev in evidence.values() if ev}
    precise = len(set(matched.values())) == len(matched) == len(distinct_handles)
    if not matched:
        return None
    return {"layout": layout, "insert_path": path, "method": "frame_grid_cell",
            "evidence": evidence,
            "fields": {field: rows[0]["value"] if rows and precise else None
                       for field, rows in evidence.items()},
            "status": ("AMBIGUOUS" if not precise else
                       "CANDIDATE_COMPLETE" if len(matched) == len(fields) else "PARTIAL"),
            "recognized_fields": len(matched) if precise else 0}


def extract_grid_titles(doc, fields, field_of, parse_value):
    frames = []
    for layout in doc.layouts:
        texts = layout.query("TEXT MTEXT")
        if len(texts) > MAX_LAYOUT_TEXT:
            continue
        loose = [row for entity in texts if (row := read_text(entity)) is not None]
        for ref in layout.query("INSERT"):
            candidate = identify_frame(ref, layout.name, loose, field_of, fields, parse_value)
            if candidate:
                frames.append(candidate)
            if len(frames) >= MAX_FRAMES:
                return frames
    # When frame polygons overlap, a loose title value may fit more than one
    # reference. Remove the resulting sheet identity claims.
    counts = defaultdict(int)
    for frame in frames:
        for rows in frame["evidence"].values():
            for row in rows:
                if not row["insert_path"]:
                    counts[(row["layout"], row["handle"])] += 1
    for frame in frames:
        if any(counts[(row["layout"], row["handle"])] > 1
               for rows in frame["evidence"].values() for row in rows if not row["insert_path"]):
            frame.update(status="AMBIGUOUS", recognized_fields=0,
                         fields={field: None for field in fields})
    return frames


def extract_directory_rows(doc, tag_key, parse_value):
    """Read adjacent, aligned number/title cells in explicitly labeled registers."""
    rows = []
    headings = {"number": {"图别图号", "图纸编号", "drawingno", "drawingnumber"},
                "title": {"图纸名称", "drawingname"}}
    for layout in doc.layouts:
        texts = layout.query("TEXT MTEXT")
        if len(texts) > MAX_LAYOUT_TEXT:
            continue
        loose = [row for entity in texts if (row := read_text(entity)) is not None]
        for ref in layout.query("INSERT"):
            block, own = frame_text(ref)
            if block is None or not any(tag_key(raw) in {"图纸目录", "drawinglist"} for _, raw, _ in own):
                continue
            cells, cell_rows = grid_content(ref, block, own, loose)
            column_headers = {key: {i for i, items in cell_rows.items()
                               if any(in_block and tag_key(raw) in labels for _, raw, in_block in items)}
                              for key, labels in headings.items()}
            for n in sorted(column_headers["number"]):
                neighboring_headers = column_headers["title"].intersection(adjacent_right(cells[n], cells))
                if len(neighboring_headers) != 1:
                    continue
                title_header = cells[next(iter(neighboring_headers))]
                number_header = cells[n]
                xmin, ymin, xmax, _ = number_header.bounds
                for i, cell in enumerate(cells):
                    left, _, right, top = cell.bounds
                    if top > ymin + .001 or abs(left-xmin) > .001 or abs(right-xmax) > .001:
                        continue
                    names = [j for j in adjacent_right(cell, cells)
                             if abs(cells[j].bounds[2] - title_header.bounds[2]) <= .001]
                    if len(names) != 1:
                        continue
                    j = names[0]
                    ids = [(e, value) for e, raw, _ in cell_rows[i]
                           if (value := title_value("图号", raw, parse_value)) is not None]
                    titles = [(e, value) for e, raw, _ in cell_rows[j]
                              if (value := title_value("图名", raw, parse_value)) is not None]
                    if len(ids) == len(titles) == 1:
                        rows.append({"drawing_number": ids[0][1], "drawing_title": titles[0][1],
                                     "layout": layout.name, "directory_insert_handle": ref.dxf.handle,
                                     "number_handle": ids[0][0].dxf.handle,
                                     "title_handle": titles[0][0].dxf.handle,
                                     "number_cell_bounds_in_block": list(cell.bounds),
                                     "title_cell_bounds_in_block": list(cells[j].bounds)})
                    if len(rows) >= MAX_DIRECTORY_ROWS:
                        return rows
    return rows
