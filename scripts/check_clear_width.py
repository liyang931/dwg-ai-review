"""净宽量测：门洞净宽与走道净宽（单位 mm）。

用途：
    在 WALL 图层上线段中做两类确定性量测，并与 --min-width 对比：
    (a) 门洞净宽：共线墙段之间的缺口长度；
    (b) 走道净宽：近似平行有限墙线段之间的最短距离。

量测方法（输出中同样写明）：
    (a) 门洞：取 WALL 图层上线段两两配对，若方向夹角 < 1° 且垂向偏移
        < 50mm 视为共线；沿线方向的缺口长度在 600–2000mm 之间时记为
        一个门洞，缺口长度是墙线间几何量，不是有效通行净宽。名义宽取缺口中点 1.5m 内最近的已识别门标记
        INSERT 图块（等距歧义不取），若图块名匹配 ^M(\\d{2})(\\d{2})$（如 M1021），
        名义宽 = 前两位数字 × 100mm；否则名义宽记“未提供”。
    (b) 走道：取 WALL 图层上近似平行线段对，方向夹角 < 1°，有限线段最短距离
        1000–3000mm，且双向纵向投影重叠均 > 2000mm。该距离只是候选几何量。

    小于常规缺口下限的缺口，须有唯一近距离门图块或独立位置清单支持。
    未消解缺口保留为待核，不按门计，也不被同图其他普通候选掩盖。
    清单仅支持默认缺口搜索参数，格式及限度见 docs/small-gap.md。
    名义宽按 M + 两位数字 × 100 的行业惯例解析，如项目命名规则不同，
    请改图块属性或 --door-pattern。

输入约定：
    - 图纸为 DXF 文件；墙线须为 WALL 图层（可用 --wall-layer 改名）
      上的 LINE 或零宽直线型 LWPOLYLINE 实体；门图块须为 INSERT 实体。
    - 全部阈值（最小净宽、缺口范围、共线容差等）均可由命令行参数配置，
      见 --help。

局限：
    - 支持模型空间及受限嵌套 INSERT 内的平面 LINE 与零宽直线型 LWPOLYLINE；
      曲线、填充、阵列、非等比缩放和非平面图元返回 UNKNOWN。门标记与墙线共用嵌套坐标变换。
    - 门洞只认“共线墙段留缺口”的画法；墙段画成单线加门图块、
      或缺口两侧墙段不共线时，会漏测或误判，需人工复核。
    - 走道只认“两条平行长墙线”的画法；走道两侧墙线分段、
      断开或不等长时，可能重复报告同一走道，需人工去重。
    - 实测净宽是墙线之间的几何距离，未扣除抹灰、踢脚等面层厚度；
      实测比名义小 50mm 以上时只记一条提示（可能为框料扣除），
      请人工确认，不直接判定为问题。

用法：
    check_clear_width.py 图纸.dxf [--min-width 900] [--wall-layer WALL]
        [--gap-min 600] [--gap-max 2000] [--angle-tol 1]
        [--offset-tol 50] [--corridor-min 1000] [--corridor-max 3000]
        [--overlap-min 2000] [--insert-radius 1500] [--json]

退出码：
    0 = 已识别候选未触发阈值；1 = 候选触发阈值；
    2 = 文件/参数错误或输入不足。所有结果仍需工程复核。
"""

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from shapely.geometry import LineString, box
from shapely.strtree import STRtree
from wall_geometry import extract_wall_segments
from small_gap import Gap, read_register, reconcile
from dwg_common import (load_dxf,
                        geometry_input_reasons, unknown_geometry)


METHOD_TEXT = (
    "量测方法：(a) 门洞净宽——WALL 图层上共线（方向夹角 < 1°、垂向偏移 < 50mm）"
    "线段对之间沿线方向的缺口长度（600–2000mm），缺口长度是墙线间几何量，不是有效通行净宽；"
    "(b) 走道净宽——WALL 图层上近似平行线段对（方向夹角 < 1°）的有限线段最短距离"
    "（1000–3000mm），且双向纵向投影重叠均 > 2000mm；不是实际通行净宽。"
    "名义宽按 M + 两位数字 × 100 的行业惯例解析，如项目命名规则不同，"
    "请改图块属性或 --door-pattern。"
)


def _segment(line):
    """LINE 实体 -> ((x1, y1), (x2, y2))。"""
    start = line.dxf.start
    end = line.dxf.end
    return (start.x, start.y), (end.x, end.y)


def _direction(p1, p2):
    """线段方向单位向量与长度。"""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return None, 0.0
    return (dx / length, dy / length), length


def _angle_deg(direction):
    """方向向量 -> [0, 180) 度（直线无方向，故取模 180）。"""
    return math.degrees(math.atan2(direction[1], direction[0])) % 180.0


def _angle_diff(a1, a2):
    """两方向角之差（模 180，取值 0–90）。"""
    diff = abs(a1 - a2) % 180.0
    return min(diff, 180.0 - diff)


def _project(point, origin, direction):
    """点沿 direction 的标量投影（相对 origin）。"""
    return (point[0] - origin[0]) * direction[0] + (
        point[1] - origin[1]
    ) * direction[1]


def _perp_distance(point, origin, direction):
    """点到过 origin、方向为 direction 的直线的垂向距离（绝对值）。"""
    return abs(
        (point[0] - origin[0]) * direction[1]
        - (point[1] - origin[1]) * direction[0]
    )


def gap_is_occupied(segments, tree, i, j, origin, direction, start, end):
    """Reject a non-adjacent pair if a third collinear wall occupies its gap.

    The small epsilon is for numerical coincidence only, not construction
    tolerance. Near-but-distinct wall lines are not assumed to fill the gap.
    """
    eps = 1e-6
    a = (origin[0]+direction[0]*start, origin[1]+direction[1]*start)
    b = (origin[0]+direction[0]*end, origin[1]+direction[1]*end)
    envelope = box(min(a[0],b[0])-eps, min(a[1],b[1])-eps,
                   max(a[0],b[0])+eps, max(a[1],b[1])+eps)
    for k in tree.query(envelope):
        if k == i or k == j:
            continue
        u,v = segments[k]
        if max(_perp_distance(u,origin,direction),
               _perp_distance(v,origin,direction)) > eps:
            continue
        lo,hi = sorted((_project(u,origin,direction),_project(v,origin,direction)))
        if min(hi,end)-max(lo,start) > eps:
            return True
    return False


def find_door_openings(segments, gap_min, gap_max, angle_tol, offset_tol, with_indices=False):
    """找共线墙段之间的缺口，返回 [(缺口长度, 缺口中点 (x, y)), ...]。"""
    openings = []
    if not segments:
        return openings
    tree = STRtree([LineString(s) for s in segments])
    for i in range(len(segments)):
        p1, p2 = segments[i]
        d1, _ = _direction(p1, p2)
        if d1 is None:
            continue
        a1 = _angle_deg(d1)
        for j in range(i + 1, len(segments)):
            q1, q2 = segments[j]
            d2, _ = _direction(q1, q2)
            if d2 is None:
                continue
            if _angle_diff(a1, _angle_deg(d2)) >= angle_tol:
                continue
            # 两线段须共线：第二线段两端点到第一线段所在直线的垂向偏移
            if max(
                _perp_distance(q1, p1, d1), _perp_distance(q2, p1, d1)
            ) >= offset_tol:
                continue
            t1 = sorted((_project(p1, p1, d1), _project(p2, p1, d1)))
            t2 = sorted((_project(q1, p1, d1), _project(q2, p1, d1)))
            if t2[0] >= t1[1]:
                gap, gap_start, gap_end = t2[0] - t1[1], t1[1], t2[0]
            elif t1[0] >= t2[1]:
                gap, gap_start, gap_end = t1[0] - t2[1], t2[1], t1[0]
            else:
                continue  # 投影重叠，无缺口
            if not (gap_min <= gap <= gap_max):
                continue
            if gap_is_occupied(segments, tree, i, j, p1, d1, gap_start, gap_end):
                continue
            mid_t = (gap_start + gap_end) / 2.0
            mid = (p1[0] + d1[0] * mid_t, p1[1] + d1[1] * mid_t)
            openings.append((gap, mid, i, j) if with_indices else (gap, mid))
    return openings


def find_corridors(segments, dist_min, dist_max, overlap_min, angle_tol, with_indices=False):
    """Screen near-parallel finite segments with symmetric overlap eligibility.

    The reported quantity is the Euclidean minimum separation of two finite
    segments, not normal clearance along a walking path or actual clear width.
    Both longitudinal projection overlaps must exceed overlap_min. GEOS
    computes segment distance without selecting an arbitrary reference wall.
    """
    widths = []
    lines = [LineString(s) for s in segments]
    for i in range(len(segments)):
        p1,p2 = segments[i]
        d1,l1 = _direction(p1,p2)
        if d1 is None:
            continue
        for j in range(i+1,len(segments)):
            q1,q2 = segments[j]
            d2,l2 = _direction(q1,q2)
            if d2 is None:
                continue
            if _angle_diff(_angle_deg(d1),_angle_deg(d2)) >= angle_tol:
                continue
            t1,t2 = sorted((_project(q1,p1,d1),_project(q2,p1,d1)))
            u1,u2 = sorted((_project(p1,q1,d2),_project(p2,q1,d2)))
            overlap1 = min(l1,t2)-max(0,t1)
            overlap2 = min(l2,u2)-max(0,u1)
            if min(overlap1,overlap2) <= overlap_min:
                continue
            dist = lines[i].distance(lines[j])
            if not math.isfinite(dist) or dist <= 0 or not dist_min <= dist <= dist_max:
                continue
            widths.append((dist,i,j) if with_indices else dist)
    return widths


def markers_near(markers, midpoint, radius):
    ranked=[]
    for marker in markers:
        x,y=marker["anchor_xy_mm"]
        dist=math.hypot(x-midpoint[0],y-midpoint[1])
        if dist<=radius:
            ranked.append((dist,marker))
    return sorted(ranked,key=lambda item:item[0])


def nearest_door_marker(markers, midpoint, radius):
    """Return nearest recognized marker, or None on an equal-distance tie."""
    ranked=markers_near(markers,midpoint,radius)
    if not ranked or (len(ranked)>1 and math.isclose(ranked[0][0],ranked[1][0],
                                                        rel_tol=0,abs_tol=1e-6)):
        return None
    return {**ranked[0][1],"distance_to_gap_midpoint_mm":ranked[0][0]}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="量测 DXF 图纸中门洞净宽与走道净宽（单位 mm）。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument(
        "--min-width", type=float, default=900, help="最小净宽（mm），默认 900"
    )
    parser.add_argument(
        "--wall-layer", default="WALL", help="墙线所在图层，默认 WALL"
    )
    parser.add_argument(
        "--door-pattern",
        default=r"^M\d{4}$",
        help="门图块名正则（仅用于说明与后续扩展，名义宽解析固定用 ^M(\\d{2})(\\d{2})$）",
    )
    parser.add_argument(
        "--gap-min", type=float, default=600, help="门洞缺口下限（mm），默认 600"
    )
    parser.add_argument(
        "--gap-max", type=float, default=2000, help="门洞缺口上限（mm），默认 2000"
    )
    parser.add_argument(
        "--angle-tol", type=float, default=1.0, help="共线/平行方向夹角容差（度），默认 1"
    )
    parser.add_argument(
        "--offset-tol", type=float, default=50, help="共线垂向偏移容差（mm），默认 50"
    )
    parser.add_argument(
        "--corridor-min", type=float, default=1000, help="走道净宽下限（mm），默认 1000"
    )
    parser.add_argument(
        "--corridor-max", type=float, default=3000, help="走道净宽上限（mm），默认 3000"
    )
    parser.add_argument(
        "--overlap-min",
        type=float,
        default=2000,
        help="走道沿线重叠投影最小长度（mm），默认 2000",
    )
    parser.add_argument(
        "--insert-radius",
        type=float,
        default=1500,
        help="找名义宽图块的搜索半径（mm），默认 1500",
    )
    parser.add_argument("--small-gap-register", help="独立登记的小缺口清单 JSON（仅默认几何窗口）")
    parser.add_argument("--small-gap-pin", help="独立保管的清单原始字节 SHA-256")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    numeric = (args.min_width, args.gap_min, args.gap_max, args.angle_tol,
               args.offset_tol, args.corridor_min, args.corridor_max,
               args.overlap_min, args.insert_radius)
    if (not all(math.isfinite(x) for x in numeric)
            or args.min_width <= 0 or args.gap_min < 0
            or args.gap_max <= args.gap_min
            or not 0 < args.angle_tol <= 90 or args.offset_tol <= 0
            or not 0 <= args.corridor_min < args.corridor_max
            or args.overlap_min < 0 or args.insert_radius <= 0):
        return unknown_geometry(["阈值参数非法或非有限数"], args.json)

    register = None
    if args.small_gap_register is not None or args.small_gap_pin is not None:
        try:
            doc, register = read_register(args)
        except Gap as exc:
            return unknown_geometry([str(exc)], args.json)
        except Exception:
            return unknown_geometry(["register_or_drawing_unreadable"], args.json)
    else:
        doc = load_dxf(args.dxf)
    reasons = geometry_input_reasons(doc)
    if reasons:
        return unknown_geometry(reasons, args.json)
    markers = []
    wall_segments, wall_sources, wall_reasons = extract_wall_segments(doc, args.wall_layer, door_markers=markers)
    if wall_reasons:
        return unknown_geometry(wall_reasons, args.json)
    if not wall_segments and not register:
        return unknown_geometry(["墙线缺失"], args.json)

    issues = []
    hints = []
    door_results = []
    # Preserve unsupported gaps independently of established candidates.
    small = []
    for gap, mid, i, j in find_door_openings(
        wall_segments, 0, args.gap_max, args.angle_tol, args.offset_tol,
        with_indices=True
    ):
        if gap <= 0:
            continue
        small_gap = gap < args.gap_min
        if small_gap:
            nearby = markers_near(markers, mid, min(150, gap / 2, args.insert_radius))
            if len(nearby) != 1:
                direction, _ = _direction(*wall_segments[i])
                small.append({"midpoint": list(mid), "measured_mm": gap,
                              "axis_deg": _angle_deg(direction), "marker_count": len(nearby),
                              "source_segments": [wall_sources[i], wall_sources[j]]})
                continue
            # Use the same witness for eligibility and nominal-name evidence.
            marker = {**nearby[0][1],"distance_to_gap_midpoint_mm":nearby[0][0]}
        else:
            marker = nearest_door_marker(markers, mid, args.insert_radius)
        nominal = marker["nominal_mm"] if marker else None
        block_name = marker["block"] if marker else None
        below_min = gap < args.min_width
        result = {
            "type": "door",
            "source_segments": [wall_sources[i], wall_sources[j]],
            "measured_mm": gap,
            "candidate_basis": "small_gap_with_door_marker" if small_gap else "wall_gap",
            "nominal_mm": nominal,
            "block": block_name,
            "door_marker": marker,
            "nominal_basis": "unscaled block name convention; proximity candidate only" if marker else None,
            "midpoint": list(mid),
            "below_min_width": below_min,
        }
        door_results.append(result)
        if below_min:
            issues.append(
                f"门洞净宽 {gap}mm 小于最小净宽 {args.min_width}mm"
                f"（缺口中点 {mid}，图块 {block_name or '无'}）"
            )
        if nominal is not None and gap < nominal - 50:
            hints.append(
                f"门洞实测净宽 {gap}mm 比名义宽 {nominal}mm 小 50mm 以上"
                f"（图块 {block_name}），可能为框料扣除，请人工确认。"
            )

    try:
        audit = reconcile(doc, small, register)
    except Gap as exc:
        return unknown_geometry([str(exc)], args.json)
    for row in audit["matched"]:
        if row["kind"] != "door":
            continue
        gap = row["measured_mm"]
        door_results.append({**row, "type": "door", "door_marker": None,
                             "candidate_basis": "small_gap_with_independent_register",
                             "nominal_mm": None, "block": None, "nominal_basis": None,
                             "below_min_width": gap < args.min_width})
        if gap < args.min_width:
            issues.append(f"独立清单 {row['reference_id']} 对应墙线缺口 {gap}mm "
                          f"低于筛查参数 {args.min_width}mm；不是有效通行净宽结论。")
    corridor_results = []
    for width, i, j in find_corridors(
        wall_segments,
        args.corridor_min,
        args.corridor_max,
        args.overlap_min,
        args.angle_tol,
        with_indices=True,
    ):
        below_min = width < args.min_width
        corridor_results.append(
            {"type": "corridor", "measured_mm": width, "below_min_width": below_min,
             "source_segments": [wall_sources[i], wall_sources[j]]}
        )
        if below_min:
            issues.append(
                f"走道净宽 {width}mm 小于最小净宽 {args.min_width}mm"
            )

    reasons = []
    if audit["status"] == "REVIEW_REQUIRED":
        reasons.append("小缺口有未登记、证据不唯一或清单漏项，不能排除漏检")
    if not door_results and not corridor_results:
        reasons.append("未识别到门洞或走道候选；不能推断不存在或合规")
    # Retain an actual alarm, but never return a clean screen on a pending gap.
    state = "FLAG" if issues else "UNKNOWN" if reasons else "NO_FLAG"
    passed = {"FLAG": False, "UNKNOWN": None, "NO_FLAG": True}[state]

    if args.json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "screening_status": state,
                    "small_gap_review": audit,
                    "reasons": reasons,
                    "compliance_status": "UNKNOWN",
                    "scope": "模型空间及受限嵌套块中指定有效图层的直线墙线候选；不是有效通行净宽；候选范围外未检查",
                    "wall_segment_count": len(wall_segments),
                    "recognized_door_marker_count": len(markers),
                    "candidate_counts": {"doors": len(door_results),
                                         "corridors": len(corridor_results)},
                    "method": METHOD_TEXT,
                    "min_width_mm": args.min_width,
                    "doors": door_results,
                    "corridors": corridor_results,
                    "hints": hints,
                    "issues": issues,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"图纸：{args.dxf}（墙图层：{args.wall_layer}，最小净宽：{args.min_width}mm）")
        print(METHOD_TEXT)
        print(f"门洞（共 {len(door_results)} 处）：")
        for item in door_results:
            nominal = (
                f"{item['nominal_mm']}mm"
                if item["nominal_mm"] is not None
                else "未提供"
            )
            flag = "（小于最小净宽）" if item["below_min_width"] else ""
            print(
                f"  墙线缺口 {item['measured_mm']}mm，名义宽 {nominal}，"
                f"图块 {item['block'] or '无'}{flag}"
            )
        print(f"走道（共 {len(corridor_results)} 处）：")
        for item in corridor_results:
            flag = "（小于最小净宽）" if item["below_min_width"] else ""
            print(f"  实测净宽 {item['measured_mm']}mm{flag}")
        if register or small:
            print(f"小缺口：匹配 {len(audit['matched'])}，未决 {len(audit['unresolved'])}，"
                  f"清单未找到 {len(audit['missing'])}，未登记 {len(audit['extra'])}。")
            for row in audit["unresolved"]:
                print(f"  待核：中点 {row['midpoint']}，墙线缺口 {row['measured_mm']}mm，{row['reason']}")
            for key in audit["missing"]:
                print(f"  待核：未定位清单项 {key}")
        for reason in reasons:
            print("待核实：" + reason)
        if hints:
            print("提示：")
            for hint in hints:
                print(f"  - {hint}")
        if issues:
            print("问题：")
            for issue in issues:
                print(f"  - {issue}")
        elif state == "NO_FLAG":
            print("筛查：已识别候选未触发阈值；不代表有效通行净宽合规。")

    return {"FLAG": 1, "UNKNOWN": 2, "NO_FLAG": 0}[state]


if __name__ == "__main__":
    sys.exit(main())
