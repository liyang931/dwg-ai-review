# 图纸构件与关系初筛

本阶段增加可移植的表示角色和候选关系。软件按图元类型、精确有效图层、图块名称和几何范围关联证据。所有自动结果保留原图句柄或图框实例，并保留无法匹配或存在冲突的统计。适用于工程试用和人工复核。

## 工程图元和关系

`inspect_dxf` 的 `semantics.details.engineering_graph` 是新增的模型空间表示角色视图。原先的图层统计仍可用于既有使用者。角色有结构柱、钢梁、楼梯、洞口、轴线、螺栓、桩、风管、管道、桥架、吊顶、标注等。标注角色与构件实例分开统计。FFU 与部分阀门要求图层和块名同时匹配。未知图层及不可解析对象仍需结合原生 CAD 查看。

可按在同一模型空间内的距离建立唯一兼容的构件编号候选关系。附近存在多条兼容几何时计入歧义。显式线性尺寸文字与确定性定义点量测满足同一毫米与样式口径时可报告数值差异候选。图纸实体及完整关系明细用 `python scripts/check_semantics.py <drawing.dxf> --json --engineering-details` 本地查看。

## 图签和图纸一致性

保留已有属性标签、显式标签和人工校准单元格入口。自动新增的图框网格候选从原始闭合线网识别标签与值。允许值位于同格或右邻同排封闭格。将归属于同一图框的字段绑定到顶层 INSERT；同时记录原值所属布局和独立句柄。多图框共用同一文本、同一字段多值、字段不完整均留给人工复核。中英文“张号”和 Drawing No. 用不同字段语义。重叠、裁剪、复杂嵌套、异常编码等仍可能无法识别完整图签。

已识别图号及字段可用于自动提示同图号不同图名或比例。发行版本和图册仍需发行目录证实。完整图签候选的数量表示已识别字段组数，实际应有图签数量需另有参考范围。

## 工程量候选

`python scripts/quantity_review.py <drawing.dxf>` 或 `screen_quantities(drawing)` 自动发现支持的普通顶层符号。钢柱、洞口、部分喷头、阀门及 FFU 候选按图层、块名和对象类别归组。数量表示图面中的出现次数。不同视图中的同一物理构件目前可能出现多次。自动模式的设计总量与清单差额保持待复核。

同一接口也接收绑定绘图哈希的局部选择文件。每组可以沿用人工选择的 `handles`，也可改用下列 `selector` 规则：

~~~json
{
  "drawing_sha256": "<DXF SHA-256>",
  "groups": [
    {
      "item_id": "example-pipeline",
      "scope": "由审查人核实的图框或楼层范围",
      "kind": "pipe",
      "basis": "centerline",
      "selector": {"layers": ["PIPE"], "bounds_xy": [0, 0, 1000, 1000]}
    }
  ]
}
~~~

坐标范围取自模型空间。普通块计数可加精确 `block_names` 筛选。长度和面积按符合原有量测条件的完整图元统计，跨越边界的对象保持未解。量测及清单比较继续执行单位、原文件哈希、代理、外部参照、重复和量纲口径门禁。符号、说明图、材料详图和实物安装量应分别核实。

## 参考方法

- 采用 ezdxf 的块属性、原始实体和坐标矩阵，保留原始句柄。按建筑图纸语法组织支持的平面图关系。[ezdxf Blocks](https://ezdxf.readthedocs.io/en/stable/tutorials/blocks.html)
- 用 Shapely 做闭合线网和空间索引。借鉴公开向量 CAD 识别的逐图元语义与实例区分，当前流程不依赖模型权重。[Shapely User Manual](https://shapely.readthedocs.io/en/stable/manual.html) · [FloorPlanCAD](https://openaccess.thecvf.com/content/ICCV2021/html/Fan_FloorPlanCAD_A_Large-Scale_CAD_Drawing_Dataset_for_Panoptic_Symbol_Spotting_ICCV_2021_paper.html)
- 计量单位和项目口径单列，便于以后与 IFC 的构件属性及工程量集对接。[IfcOpenShell 工程量集](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/pset/add_qto/index.html)
