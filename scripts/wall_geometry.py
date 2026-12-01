"""Conservative model-space wall segment normalization using ezdxf.

No block traversal, wall-face inference, or arc approximation. Source handles
are retained because virtual DXF entities have no database handles.
"""
import math


def extract_wall_segments(doc, layer):
    """Return ((2D endpoint pair, source record), ...) and blocking reasons.

    Supported: zero-thickness LINE and zero-width straight LWPOLYLINE in
    the WCS XY plane. Unknown geometry on the requested layer blocks the
    checker rather than silently removing a potentially relevant wall.
    """
    segments, sources, reasons = [], [], []
    for entity in doc.modelspace():
        if entity.dxf.layer != layer:
            continue
        kind = entity.dxftype()
        handle = entity.dxf.handle
        label = f"{kind}:{handle}"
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
            a, b = primitive.dxf.start, primitive.dxf.end
            if (not all(math.isfinite(v) for v in (*a, *b))
                    or a.z != 0 or b.z != 0
                    or primitive.dxf.get("thickness", 0) != 0
                    or entity.dxf.get("thickness", 0) != 0
                    or (a.x == b.x and a.y == b.y)):
                reasons.append(label + " invalid, zero-length or non-planar segment")
                continue
            segments.append(((a.x, a.y), (b.x, b.y)))
            sources.append({"handle": handle, "entity_type": kind, "layer": layer,
                            "segment_index": index,
                            "endpoints_xy_mm": [[a.x, a.y], [b.x, b.y]]})
    return segments, sources, reasons
