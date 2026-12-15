"""疏散距离检查：房间最不利点到最近出口的直线距离 vs GB 50016 表 3.7.4。

用途：
    对 ROOM 图层上每个闭合房间，计算采样点到 EXIT 图层上最近出口候选
    的欧氏直线距离，取采样最大值作为下界；报告逐房间采样值
    与全图最大值，并与内置的 GB 50016 表 3.7.4 限值对比，超限记问题。

内置限值（单位 m；限值须以项目采用的 GB 50016 官方版本核对）：
    丙类 一级/二级：单层 80、多层 60、高层 40、地下 30
    丙类 三级：单层 60、多层 40
    甲类 一级/二级：单层 30、多层 25
    乙类 一级/二级：单层 75、多层 50、高层 30
    未列入上表的组合（如甲类三级、丙类三级高层）不在本表适用范围，
    脚本退出码 2 并列出全部合法组合。

输入约定：
    - 图纸为 DXF 文件；房间为 ROOM 图层（可用 --room-layer 改名）上的
      闭合 LWPOLYLINE；出口为 EXIT 图层（可用 --exit-layer 改名）上的
      POINT 或 INSERT 的插入点。
    - --category 仅接受 甲类 / 乙类 / 丙类；--fire-rating 仅接受
      一级 / 二级 / 三级；--floors 仅接受 单层 / 多层 / 高层 / 地下。
    - 距离单位为毫米；限值按米换算后对比。

局限：
    顶点、边中点和内部代表点采样仅给出候选直线距离最大值的下界。
    直线距离不等于实际疏散路径长度（未绕墙、未走楼梯），本检查只是
    快速筛查：直线距离超限是待核实线索，须先核对出口有效性、适用阈值与量测口径；未超限仍需按规范
    核对实际疏散路径；地下、高层等情形的楼梯间距离另按规范核查。

用法：
    check_egress_distance.py 图纸.dxf --category 丙类 --fire-rating 一级
        --floors 多层 [--room-layer ROOM] [--exit-layer EXIT] [--json]

退出码：
    0 = 候选未触发阈值；1 = 候选触发阈值；
    2 = 文件/参数错误或输入不足（组合不支持、未找到房间或出口等）。
"""

import argparse
import json
import math
import sys
from pathlib import Path

from shapely.geometry import Polygon, Point

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dwg_common import load_dxf, geometry_input_reasons, unknown_geometry

# GB 50016 表 3.7.4 疏散距离限值（单位：m）。
# 注意：限值须以项目采用的 GB 50016 官方版本核对。
LIMITS_M = {
    ("丙类", "一级", "单层"): 80,
    ("丙类", "一级", "多层"): 60,
    ("丙类", "一级", "高层"): 40,
    ("丙类", "一级", "地下"): 30,
    ("丙类", "二级", "单层"): 80,
    ("丙类", "二级", "多层"): 60,
    ("丙类", "二级", "高层"): 40,
    ("丙类", "二级", "地下"): 30,
    ("丙类", "三级", "单层"): 60,
    ("丙类", "三级", "多层"): 40,
    ("甲类", "一级", "单层"): 30,
    ("甲类", "一级", "多层"): 25,
    ("甲类", "二级", "单层"): 30,
    ("甲类", "二级", "多层"): 25,
    ("乙类", "一级", "单层"): 75,
    ("乙类", "一级", "多层"): 50,
    ("乙类", "一级", "高层"): 30,
    ("乙类", "二级", "单层"): 75,
    ("乙类", "二级", "多层"): 50,
    ("乙类", "二级", "高层"): 30,
}

LIMITATION_TEXT = (
    "局限：顶点、边中点和内部代表点采样仅给出候选直线距离最大值的下界；"
    "直线距离不等于实际疏散路径长度，本检查只是快速筛查，"
    "直线距离未超限仍需按规范核对实际疏散路径。"
    "限值须以项目采用的 GB 50016 官方版本核对。"
)


def list_legal_combinations():
    """返回全部合法（类别，耐火等级，层数）组合的说明行。"""
    lines = []
    for category in ("甲类", "乙类", "丙类"):
        for rating in ("一级", "二级", "三级"):
            floors = sorted(
                {f for (c, r, f) in LIMITS_M if c == category and r == rating}
            )
            if floors:
                lines.append(
                    f"  {category} / {rating}：{'、'.join(floors)}"
                )
    return lines


def find_rooms(doc, room_layer):
    """Reject unsupported room geometry rather than silently dropping it."""
    rooms = []
    for entity in doc.modelspace():
        if entity.dxf.layer != room_layer:
            continue
        if entity.dxftype() != "LWPOLYLINE":
            raise ValueError("房间图层存在不支持的实体")
        if (not entity.closed or entity.dxf.elevation != 0
                or tuple(entity.dxf.extrusion) != (0, 0, 1)):
            raise ValueError("房间边界未闭合或不是默认 XY 平面")
        raw = list(entity.get_points(format="xyb"))
        if any(bulge != 0 for _, _, bulge in raw):
            raise ValueError("房间曲线边界暂不支持")
        points = [(x, y) for x, y, _ in raw]
        if len(points) < 3 or not all(math.isfinite(v) for p in points for v in p):
            raise ValueError("房间顶点不足或坐标非法")
        polygon = Polygon(points)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("房间多边形无效或面积为零")
        rooms.append((len(rooms) + 1, points))
    return rooms


def find_exits(doc, exit_layer):
    """返回出口点列表 [(x, y), ...]：POINT 实体位置或 INSERT 插入点。"""
    exits = []
    for entity in doc.modelspace():
        if entity.dxf.layer != exit_layer:
            continue
        if entity.dxftype() == "POINT":
            loc = entity.dxf.location
            exits.append((loc.x, loc.y))
        elif entity.dxftype() == "INSERT":
            pos = entity.dxf.insert
            exits.append((pos.x, pos.y))
    return exits


def worst_vertex_distance(points, exits):
    """房间最不利值：全部顶点到最近出口的欧氏直线距离的最大值（mm）。"""
    worst = 0.0
    for x, y in points:
        nearest = min(
            math.hypot(x - ex, y - ey) for ex, ey in exits
        )
        worst = max(worst, nearest)
    return worst


def sampled_distance(points, exits):
    """Lower bound on max nearest-candidate Euclidean distance, not a path.

    Vertices, edge midpoints, an interior representative point, and the
    centroid if covered by the polygon. No claim of exhaustive sampling.
    """
    polygon = Polygon(points)
    samples = list(points)
    for a, b in zip(points, points[1:] + points[:1]):
        samples.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    for p in (polygon.representative_point(), polygon.centroid):
        if polygon.covers(p):
            samples.append((p.x, p.y))
    witness = max(samples, key=lambda p: min(math.hypot(p[0]-x, p[1]-y)
                                              for x, y in exits))
    distance = min(math.hypot(witness[0]-x, witness[1]-y) for x, y in exits)
    return distance, witness, len(samples)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="检查房间最不利点到最近出口的直线距离是否超过 GB 50016 表 3.7.4 限值。"
    )
    parser.add_argument("dxf", help="DXF 图纸文件")
    parser.add_argument(
        "--category",
        required=True,
        choices=["甲类", "乙类", "丙类"],
        help="火灾危险性类别：甲类 / 乙类 / 丙类",
    )
    parser.add_argument(
        "--fire-rating",
        required=True,
        choices=["一级", "二级", "三级"],
        help="耐火等级：一级 / 二级 / 三级",
    )
    parser.add_argument(
        "--floors",
        required=True,
        choices=["单层", "多层", "高层", "地下"],
        help="层数：单层 / 多层 / 高层 / 地下",
    )
    parser.add_argument(
        "--room-layer", default="ROOM", help="房间所在图层，默认 ROOM"
    )
    parser.add_argument(
        "--exit-layer", default="EXIT", help="出口所在图层，默认 EXIT"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    key = (args.category, args.fire_rating, args.floors)
    limit_m = LIMITS_M.get(key)
    if limit_m is None:
        print(
            f"错误：组合 {args.category} / {args.fire_rating} / {args.floors} "
            "不在内置的 GB 50016 表 3.7.4 限值表中。",
            file=sys.stderr,
        )
        print("合法组合：", file=sys.stderr)
        for line in list_legal_combinations():
            print(line, file=sys.stderr)
        return 2
    limit_mm = limit_m * 1000.0

    doc = load_dxf(args.dxf)
    reasons = geometry_input_reasons(doc)
    if reasons:
        return unknown_geometry(reasons, args.json)
    try:
        rooms = find_rooms(doc, args.room_layer)
        exits = find_exits(doc, args.exit_layer)
    except ValueError as exc:
        return unknown_geometry([str(exc)], args.json)
    if not rooms:
        return unknown_geometry([f"{args.room_layer} 图层未识别闭合房间"], args.json)
    if not exits:
        return unknown_geometry([f"{args.exit_layer} 图层未识别出口候选"], args.json)
    if not all(math.isfinite(v) for _, points in rooms for p in points for v in p):
        return unknown_geometry(["房间坐标非有限数"], args.json)
    if not all(math.isfinite(v) for p in exits for v in p):
        return unknown_geometry(["出口坐标非有限数"], args.json)

    room_results = []
    issues = []
    overall_max = 0.0
    for room_no, points in rooms:
        worst, witness, count = sampled_distance(points, exits)
        overall_max = max(overall_max, worst)
        over = worst > limit_mm
        room_results.append(
            {
                "room": room_no,
                "measurement_type": "sampled_euclidean_lower_bound",
                "witness_xy_mm": list(witness),
                "sample_count": count,
                "worst_mm": round(worst, 1),
                "worst_m": round(worst / 1000.0, 3),
                "over_limit": over,
            }
        )
        if over:
            issues.append(
                f"房间 {room_no} 采样距离下界 {worst:.1f}mm（{worst / 1000:.2f}m）"
                f"超过限值 {limit_m}m"
            )

    passed = not issues

    if args.json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "screening_status": "NO_FLAG" if passed else "FLAG",
                    "compliance_status": "UNKNOWN",
                    "scope": "顶点、边中点及内部采样到最近出口候选的直线距离下界；未验证真实安全出口、全部点及实际路径",
                    "candidate_counts": {"rooms": len(rooms), "exits": len(exits)},
                    "category": args.category,
                    "fire_rating": args.fire_rating,
                    "floors": args.floors,
                    "limit_m": limit_m,
                    "limit_note": "限值须以项目采用的 GB 50016 官方版本核对。",
                    "limitation": LIMITATION_TEXT,
                    "rooms": room_results,
                    "overall_max_mm": round(overall_max, 1),
                    "overall_max_m": round(overall_max / 1000.0, 3),
                    "issues": issues,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"图纸：{args.dxf}（{args.category} / {args.fire_rating} / {args.floors}，"
            f"限值 {limit_m}m；限值须以项目采用的 GB 50016 官方版本核对）"
        )
        print(LIMITATION_TEXT)
        for item in room_results:
            flag = "（超限）" if item["over_limit"] else ""
            print(
                f"  房间 {item['room']}：采样下界 {item['worst_mm']}mm"
                f"（{item['worst_m']}m）{flag}"
            )
        print(
            f"全图采样下界最大值：{overall_max:.1f}mm（{overall_max / 1000:.2f}m）"
            f"，限值 {limit_m}m"
        )
        if issues:
            print("问题：")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print("筛查：采样下界未触发暂定阈值；不能判定疏散合规。")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
