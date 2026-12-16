"""语义预分类：图层名正则＋图块名的语义过滤层（轻量版）。

用途：
    把模型空间的几何实体映射为语义角色，供后续审图检查（如疏散、
    防火墙连续性）先做一次粗筛：只认图层名与块名，不做几何拓扑判定。
    角色共六种：防火墙 / 普通墙 / 疏散门 / 普通门 / 洁净隔墙 / 未知。

映射表：
    放在 scripts/layers.default.json 的扩展字段 ``roles`` 中，共三组，
    按以下优先级依次匹配，命中即停：
    (1) 图块名精确匹配（roles.block_names，仅 INSERT 实体）；
    (2) 图块名正则匹配（roles.block_patterns，仅 INSERT 实体）；
    (3) 图层名正则匹配（roles.layer_patterns，按配置顺序，先匹配者胜，
        因此防火墙、洁净隔墙等特指规则必须排在普通墙等泛指规则之前）。
    三组都匹配不到，一律判“未知”，不许猜。

缺省规则（写清）：
    - 图块名只能认出“门”，能否作疏散门须结合位置与疏散路径判定，
      因此 M + 四位数字的门图块编号惯例（本仓库沿用，如 M1021）
      缺省判“普通门”，不升格为疏散门；只有块名明确含 EXIT-DOOR /
      FIRE-DOOR 等疏散含义时才判“疏散门”。
    - 非 INSERT 实体没有块名，只按图层名匹配。
    - 块定义内的实体不参与分类（与 dwg_common 的模型空间约定一致）。

局限：
    - 只认图层名与块名，不做几何拓扑判定：两段墙是否连通、门洞
      是否落在墙上、疏散路径是否可达，本模块一概不管。
    - 图层名、块名拼写不规范时直接落入“未知”，须先由
      check_layers.py / check_semantics.py 提示整改图层约定。

TODO（不许假装完成）：
    - 完整拓扑图引擎：用 NetworkX 建墙—门—房间拓扑图，
      Dijkstra 求最短疏散路径，替代现有的直线距离筛查。
    - Shapely 几何运算：墙线闭合、房间多边形、门洞与墙的空间
      关系判定（相交 / 包含 / 邻接）。
    - 动态块、代理实体内部的语义识别。

用法（库）：
    from semantic import load_roles_config, classify_entity, classify_drawing
    roles = load_roles_config("layers.default.json")
    classify_drawing(doc, roles)  # -> {"防火墙": 2, "普通墙": 3, ...}
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parent / "layers.default.json"

# 六种语义角色（顺序即 classify_drawing 输出顺序）。
ROLES = ("防火墙", "普通墙", "疏散门", "普通门", "洁净隔墙", "未知")

UNKNOWN = "未知"


def load_roles_config(config_path=DEFAULT_CONFIG):
    """读取配置文件中的 roles 映射表，返回编译后的映射配置。

    返回：
        dict，含三个键：
        - "layer_patterns": [(已编译正则, 角色), ...]（按配置顺序）
        - "block_names": {图块名: 角色}（精确匹配）
        - "block_patterns": [(已编译正则, 角色), ...]

    失败时：
        配置文件缺失、非法 JSON 或正则非法时打印错误并以退出码 2
        退出进程（与 check_layers.load_config 的约定一致）。
        配置文件没有 "roles" 字段时返回空映射（全部实体判“未知”），
        不报错，因为 roles 是 layers.default.json 的扩展字段。
    """
    try:
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
    except OSError as exc:
        print(f"错误：无法读取配置文件 {config_path}：{exc}", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as exc:
        print(f"错误：配置文件 {config_path} 不是合法 JSON：{exc}",
              file=sys.stderr)
        sys.exit(2)

    roles = config.get("roles", {}) or {}

    def compile_patterns(entries, field):
        compiled = []
        for entry in entries:
            try:
                compiled.append(
                    (re.compile(entry["pattern"]), entry["role"])
                )
            except (KeyError, TypeError, re.error) as exc:
                print(
                    f"错误：配置文件中 roles.{field} 非法 {entry!r}：{exc}",
                    file=sys.stderr,
                )
                sys.exit(2)
        return compiled

    return {
        "layer_patterns": compile_patterns(
            roles.get("layer_patterns", []), "layer_patterns"
        ),
        "block_names": dict(roles.get("block_names", {}) or {}),
        "block_patterns": compile_patterns(
            roles.get("block_patterns", []), "block_patterns"
        ),
    }


def classify_entity(entity, roles_config):
    """把一个实体映射为语义角色。

    参数：
        entity: ezdxf 实体。
        roles_config: load_roles_config 的返回值。

    返回：
        六种角色之一；匹配不到一律返回“未知”，不许猜。
    """
    # INSERT 实体先按块名匹配（精确匹配优先于正则匹配）。
    if entity.dxftype() == "INSERT":
        block_name = entity.dxf.name
        role = roles_config["block_names"].get(block_name)
        if role is not None:
            return role
        for pattern, role in roles_config["block_patterns"]:
            if pattern.search(block_name):
                return role
    # 再按图层名匹配（按配置顺序，先匹配者胜）。
    layer = entity.dxf.layer
    for pattern, role in roles_config["layer_patterns"]:
        if pattern.search(layer):
            return role
    return UNKNOWN


def classify_drawing(doc, roles_config):
    """统计模型空间全部实体的语义角色，返回 {角色: 实体数}。

    六种角色全部列出（含 0 个的角色），便于调用方直接比对。
    只统计模型空间；块定义内的实体不计入。
    """
    counts = Counter()
    for entity in doc.modelspace():
        counts[classify_entity(entity, roles_config)] += 1
    return {role: counts.get(role, 0) for role in ROLES}


def unknown_layer_names(doc, roles_config):
    """返回含“未知”角色实体的图层名清单（去重、排序）。

    供 check_semantics.py 输出警告清单用；本函数只做统计，不做判断。
    """
    layers = set()
    for entity in doc.modelspace():
        if classify_entity(entity, roles_config) == UNKNOWN:
            layers.add(entity.dxf.layer)
    return sorted(layers)
