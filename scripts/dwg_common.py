"""DWG 审图确定性检查工具集 — 公共模块。

用途：
    为 scripts/ 下各检查脚本提供共用的 DXF 读取与实体遍历能力。
    本模块不做任何审图判断，只负责把 DXF 文件读进来、把实体交出去。

输入约定：
    - 输入为 DXF 文件（DWG 需先由用户在 Windows 上用 ODA File Converter
      免费转为 DXF）；单位约定为毫米（INSUNITS = 4）。
    - 若 INSUNITS 不是毫米，本模块只打印警告并继续，不中断检查，
      因为后续量测均按毫米数值直接使用，调用方应在输出中提醒复核。

局限：
    - 只遍历模型空间（modelspace）的实体；块定义（block）内的实体
      不由本模块的生成器返回，需要块内实体时请调用方自行遍历
      doc.blocks。
    - 只保证 ezdxf 1.4.x 可读的 DXF 版本；加密或损坏的文件会直接报错退出。

退出码约定（由 load_dxf 执行）：
    - 文件不存在或解析失败：打印清晰错误到 stderr，退出码 2。
"""

import sys

import ezdxf

# INSUNITS 单位代码：4 = 毫米（millimeters）
MM_INSUNITS = 4


def load_dxf(path):
    """读取 DXF 文件，返回 ezdxf 文档对象。

    参数：
        path: DXF 文件路径。

    返回：
        ezdxf.document.Drawing 对象。

    失败时：
        文件不存在或解析失败时打印错误信息并以退出码 2 退出进程。
        INSUNITS 不是毫米时打印警告到 stderr，仍返回文档继续检查。
    """
    try:
        doc = ezdxf.readfile(path)
    except OSError as exc:
        # 文件不存在、无读取权限等操作系统层错误
        print(f"错误：无法读取文件 {path}：{exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # ezdxf.DXFStructureError 等解析错误
        print(f"错误：无法解析 DXF 文件 {path}：{exc}", file=sys.stderr)
        sys.exit(2)

    insunits = doc.header.get("$INSUNITS", 0)
    if insunits != MM_INSUNITS:
        print(
            f"警告：{path} 的 INSUNITS={insunits}，不是毫米（单位代码 4）。"
            "本工具按毫米数值量测，请先确认图纸单位，必要时重新转换。",
            file=sys.stderr,
        )
    return doc


def entity_text(entity):
    """取 TEXT / MTEXT 实体的纯文本内容。

    MTEXT 可能含格式控制码，优先用 plain_text() 去除；取不到时回退
    到原始 text 属性。
    """
    if entity.dxftype() == "MTEXT":
        try:
            return entity.plain_text()
        except Exception:
            return entity.dxf.text
    return entity.dxf.text


def iter_text_entities(doc):
    """生成器：遍历模型空间中的全部 TEXT 与 MTEXT 实体。"""
    for entity in doc.modelspace():
        if entity.dxftype() in ("TEXT", "MTEXT"):
            yield entity


def iter_inserts(doc):
    """生成器：遍历模型空间中的全部 INSERT（图块参照）实体。"""
    for entity in doc.modelspace():
        if entity.dxftype() == "INSERT":
            yield entity


def iter_lines(doc):
    """生成器：遍历模型空间中的全部 LINE（直线段）实体。"""
    for entity in doc.modelspace():
        if entity.dxftype() == "LINE":
            yield entity


def opaque_hint(entity):
    """Opaque DXF records have raw tags, not approved geometry or text."""
    kind = entity.dxftype()
    if not (isinstance(entity, ezdxf.entities.DXFTagStorage)
            or kind.upper().startswith(("TCH", "TIANZHENG"))):
        return None
    # For DXFTagStorage even reading dxf.layer may raise DXFAttributeError.
    # Group 8 is a source locator only, never evidence of class or geometry.
    layer = entity.dxfattribs().get("layer", "?")
    if isinstance(entity, ezdxf.entities.DXFTagStorage):
        try:
            layer = entity.xtags.get_subclass("AcDbEntity").get_first_value(8, "?")
        except (KeyError, AttributeError):
            layer = "?"
    return (f"未解析 DXF 类 {kind[:80]} handle={str(entity.dxf.handle)[:32]} "
            f"layer={str(layer)[:128]}")


def first_opaque(doc):
    """Return one bounded example, not a count or proof of complete coverage."""
    for block in doc.blocks:
        for entity in block:
            hint = opaque_hint(entity)
            if hint:
                return hint
    return None


def geometry_input_reasons(doc):
    """Conservative preflight for the current 2D model-space algorithms.

    An empty list is only a necessary condition, not proof of completeness.
    Do not attempt to resolve external file paths or execute drawing content.
    """
    reasons = []
    if doc.header.get("$INSUNITS", 0) != MM_INSUNITS:
        reasons.append("图纸单位非毫米或未指定；拒绝按毫米量测")
    if any(block.block_record.is_xref for block in doc.blocks):
        reasons.append("存在外部参照；当前算法未验证外参完整性")
    # Includes block definitions, because unexpanded geometry may be required.
    if any(e.dxftype() == "ACAD_PROXY_ENTITY"
           for block in doc.blocks for e in block):
        reasons.append("存在代理实体；当前算法未解析")
    hint = first_opaque(doc)
    if hint:
        reasons.append(hint)
    if not len(doc.modelspace()):
        reasons.append("模型空间无实体")
    return reasons


def unknown_geometry(reasons, json_output=False):
    """Exit 2 means no valid screening decision; never an engineering pass."""
    import json
    if json_output:
        print(json.dumps({"passed": None, "screening_status": "UNKNOWN",
                          "compliance_status": "UNKNOWN", "reasons": reasons},
                         ensure_ascii=False, indent=2))
    else:
        print("待核实：未形成有效几何筛查结论：" + "；".join(reasons),
              file=sys.stderr)
    return 2
