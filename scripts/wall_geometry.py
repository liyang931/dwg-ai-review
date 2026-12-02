"""Read-only, bounded wall normalization using ezdxf block transforms.

Supported leaf geometry: zero-thickness LINE and zero-width straight
LWPOLYLINE, ultimately on the model XY plane. INSERT instance lineage is
preserved; no explode, no destructive CAD editing, no wall-face inference.
"""
import math
import re
from ezdxf.xclip import XClip

MAX_DEPTH = 16
MAX_VISITS = 100000
MAX_SEGMENTS = 2000
MAX_MARKERS = 2000
DOOR_BLOCK_RE = re.compile(r"^M(\d{2})(\d{2})$")


class GeometryLimit(ValueError):
    pass


def extract_wall_segments(doc, layer, *, door_markers=None):
    """Return world-coordinate segments, source records, blocking reasons.

    A block definition handle identifies a definition, not an instance.
    Instance identity is (ordered INSERT handle path, leaf handle, segment index).
    Layer 0 inside a block inherits the effective insertion layer.
    Unsupported reachable inserts block the screening conservatively.
    Optional door_markers receives recognized INSERT anchors in the same
    world coordinate system and with the full instance lineage. A name is
    a provisional marker, not independently established door identity.
    """
    segments, sources, reasons = [], [], []
    visits = 0

    def world(point, matrices):
        for matrix in reversed(matrices):
            point = matrix.transform(point)
        return point

    def walk(entities, inherited_layer, matrices, path, ancestors):
        nonlocal visits
        for entity in entities:
            visits += 1
            if visits > MAX_VISITS:
                raise GeometryLimit("expanded entity visit budget exceeded")
            kind = entity.dxftype()
            handle = entity.dxf.handle
            raw_layer = entity.dxf.layer
            effective = inherited_layer if path and raw_layer == "0" else raw_layer
            label = f"{kind}:{handle}"
            if kind == "INSERT":
                name = entity.dxf.name
                key = name.casefold()
                if key in ancestors:
                    reasons.append(label + " cyclic block reference")
                    continue
                if len(path) >= MAX_DEPTH:
                    reasons.append(label + " block depth limit exceeded")
                    continue
                block = entity.block()
                if block is None or block.block_record.is_xref:
                    reasons.append(label + " missing block or external reference")
                    continue
                # Even a disabled clipping path is outside the current
                # normalized-view contract; do not silently expand it.
                if XClip(entity).has_clipping_path:
                    reasons.append(label + " XCLIP boundary unsupported")
                    continue
                scale = (entity.dxf.xscale, entity.dxf.yscale, entity.dxf.zscale)
                if (entity.dxf.row_count != 1 or entity.dxf.column_count != 1
                        or entity.mcount != 1
                        or tuple(entity.dxf.extrusion) != (0, 0, 1)
                        or not all(math.isfinite(v) and v != 0 for v in scale)
                        or not math.isclose(abs(scale[0]), abs(scale[1]), rel_tol=1e-12, abs_tol=0)
                        or not math.isfinite(entity.dxf.rotation)
                        or not all(math.isfinite(v) for v in entity.dxf.insert)):
                    reasons.append(label + " array, tilted or unsupported scaling/transform")
                    continue
                try:
                    matrix = entity.matrix44()
                except (ValueError, ArithmeticError):
                    reasons.append(label + " invalid block transformation")
                    continue
                instance_path = path+({"insert_handle":handle,"block_name":name},)
                match = DOOR_BLOCK_RE.fullmatch(name)
                if door_markers is not None and match:
                    # INSERT insertion coordinates belong to the parent space;
                    # applying its own matrix would transform them twice.
                    anchor = world(entity.dxf.insert, matrices)
                    if (all(math.isfinite(v) for v in anchor) and anchor.z == 0
                            and int(match.group(1)) > 0):
                        if len(door_markers) >= MAX_MARKERS:
                            raise GeometryLimit("door marker budget exceeded")
                        door_markers.append({"handle":handle,"block":name,
                            "layer":effective,"source_layer":raw_layer,
                            "insert_path":list(instance_path),
                            "anchor_xy_mm":[anchor.x,anchor.y],
                            "nominal_mm":int(match.group(1))*100})
                walk(block, effective, matrices+(matrix,),
                     instance_path, ancestors+(key,))
                continue

            if effective.casefold() != layer.casefold():
                continue
            if kind == "LINE":
                primitives = [entity]
            elif kind == "LWPOLYLINE":
                points = list(entity.get_points("xyseb"))
                if (len(points) < 2 or entity.dxf.elevation != 0
                        or tuple(entity.dxf.extrusion) != (0, 0, 1)
                        or entity.dxf.const_width != 0
                        or any(s != 0 or e != 0 or b != 0
                               for _, _, s, e, b in points)):
                    reasons.append(label + " curved, wide or non-planar polyline unsupported")
                    continue
                primitives = list(entity.virtual_entities())
            else:
                reasons.append(label + " unsupported entity on requested wall layer")
                continue
            if not primitives:
                reasons.append(label + " no segment primitives")
                continue
            for index, primitive in enumerate(primitives):
                if primitive.dxftype() != "LINE":
                    reasons.append(label + " unsupported virtual primitive")
                    continue
                a, b = world(primitive.dxf.start, matrices), world(primitive.dxf.end, matrices)
                if (not all(math.isfinite(v) for v in (*a, *b))
                        or a.z != 0 or b.z != 0
                        or primitive.dxf.get("thickness", 0) != 0
                        or entity.dxf.get("thickness", 0) != 0
                        or (a.x == b.x and a.y == b.y)):
                    reasons.append(label + " invalid, zero-length or non-planar segment")
                    continue
                if len(segments) >= MAX_SEGMENTS:
                    raise GeometryLimit("wall segment pairwise screening budget exceeded")
                segments.append(((a.x, a.y), (b.x, b.y)))
                sources.append({"handle":handle,"entity_type":kind,"layer":effective,
                                "source_layer":raw_layer,"insert_path":list(path),
                                "segment_index":index,
                                "endpoints_xy_mm":[[a.x,a.y],[b.x,b.y]]})

    try:
        walk(doc.modelspace(), "0", (), (), ())
    except (GeometryLimit, RecursionError):
        reasons.append("geometry expansion budget exceeded")
    return segments, sources, reasons
