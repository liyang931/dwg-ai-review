---
name: dwg-ai-review
description: Assist with evidence-based review of DXF construction drawings and GB engineering rules. Use for drawing quality, deterministic geometry, cross-discipline findings, and owner-side review. Never certify compliance.
---

# DWG/DXF 施工图辅助审查

从仓库根目录运行。先读取 README.md、docs/method.md、docs/calibration.md 与相关专业 checklist。DWG 需要在本地授权 CAD 环境转换成 DXF，保留转换记录和原文件版本；不把转换成功等同于信息完整。

1. 建立审查范围（图纸版本、楼层、专业、适用规则、未提供资料）。先执行 scripts/check_input_gates.py <file.dxf> --json 和 scripts/check_semantics.py <file.dxf> --json；退出码 0 只表示执行完成。非毫米单位、外参、代理实体、循环块、未知语义若影响检查对象，相关结论为 UNKNOWN。
2. 根据实际图纸调用已有 scripts/check_title_block.py、check_door_schedule.py、check_clear_width.py、check_egress_distance.py 等；先读 --help 和脚本局限。不把标注值当量测值，不把未识别对象当不存在。
3. 用 rules/retrieve.py 查候选规则，人工核对完整版本、原文、适用条件及例外。模糊命中、pending、版本未核、表号歧义都不是可执行合规依据。
4. 按类型记录证据：几何（图号、对象定位、测量方法及单位）；矛盾（双方图号与原文）；缺失（已覆盖范围及搜索方法）；规则（版本、条款、来源及适用性）。按 COMPLIANT / NONCOMPLIANT / UNKNOWN / NOT_APPLICABLE 输出，严重程度独立。缺资料不得判合规，二审仅在新增可验证证据支持下改变结论。
5. 列明已执行、未执行、未知、适用性未定的检查范围。不得把已发现意见数当召回率。执行 python tests/evaluate_calibration.py 和 python -m unittest discover -s tests -p test_calibration_guard.py 进行库内回归。人工复核后形成整改意见，不替代法定审查。
6. 不提交企业图纸、设备参数、授权标准全文或敏感项目资料；公开测试仅使用合成或明确许可数据。

当前仅是现有脚本的工作流入口；四态裁决及覆盖率尚未全部由统一引擎强制执行。

净宽与疏散脚本的 passed 字段仅保留旧候选筛查兼容性；必须读取 screening_status 与 compliance_status。当前几何算法不产生 COMPLIANT/NONCOMPLIANT 的正式裁决。退出码 2 和 UNKNOWN 不得转写为通过。

统一裁决入口：python scripts/review_cli.py local-review.json。先独立制定规则×对象×范围审查计划，再记录每项的原脚本筛查 JSON 或可信本地人工复核数据。详见 docs/v03-decision-kernel.md。禁止模型自行填写 approved、reviewer、review_id 或假造 SHA-256；缺乏可信人工审批时只使用 screening 模式。所有覆盖率仅针对已声明计划，不能代替真实漏报率。

正式数值裁决 CLI 必须由独立人工控制的 --trusted-manifest 提供计划和项目哈希及证据文件映射，默认没有 manifest 时为 UNKNOWN。不得由模型生成、改写或自行批准 manifest。详见 docs/v03-trust-and-sampling.md。疏散模块的 worst_mm 是采样下界，不是实际疏散路径长度。

如果客户端已配置本项目 MCP，优先通过 inspect_dxf、screen_clear_width、screen_egress、search_rules、summarize_screenings 调用既有能力；没有 MCP 则走原 CLI。MCP 仅支持指定本地根目录下的相对 DXF 路径，所有结果均为候选或 UNKNOWN；正式裁决仍由人工控制的本地可信 manifest 流程完成。具体安装见 docs/mcp-integration.md。

工具调用契约按需读取 [references/tool-contracts.md](references/tool-contracts.md)。门洞/走道候选现可携带原始图元 handle、子线段序号和坐标；这些只证明候选几何来源，不证明构件身份或工程合规。

新增设计关系审查：按需读取 [references/design-grammar.md](references/design-grammar.md)。通过本地 CLI scripts/design_relations.py 或 MCP screen_design_relations 对已提取的图册快照、图纸引用、详图索引及同对象同口径属性进行筛查。不得把未提供文件、未识别构件或不同测量口径直接认定为设计错误。所有结果是候选，非工程合规裁决。

需要复核净宽候选的空间位置时，可在本地执行 python scripts/render_width_evidence.py drawing.dxf evidence.svg --min-width 900 --kind door --index 0（阈值仅示例）。程序重新执行筛查并绑定源文件哈希及图元句柄；输出是两个真实源线段的证据示意，不是原图截图、设计图或正式裁决。不得用生成图替代原图与坐标核对。参见 docs/procedural-visual-review.md。

嵌套墙线源定位使用 insert_path＋handle＋segment_index（限同一图纸版本），不能仅用块定义句柄当作构件实例。先核对图层0继承和坐标变换；遇阵列、循环、倾斜、非等比缩放或超预算返回 UNKNOWN。

若块存在 XCLIP 裁剪路径或阵列行列数不为1，当前净宽筛查必须待核实。墙段缺口应先检查间隔内是否被其他共线墙段占据；走道候选须满足双向纵向投影重叠要求，并采用两条有限线段的最短欧氏距离，仍不是实际通行净宽。

图签索引优先调用 inspect_title_blocks 或 scripts/check_title_block.py。按 layout、insert_path 和原始字段 handle 区分候选实例。图签未识别不等于缺项；完整候选数量也不是实际图册总数。多图框、目录及设计发行快照仍需独立核实，未核实不得作为跨图唯一身份。

分离标签与值的图签可用人工校准的图框/单元格模板：inspect_title_blocks(drawing, calibration) 或 scripts/title_cells.py。校准文件为授权本地目录内相对 JSON，绑定 DXF 哈希、布局、图框三角点及归一化标签和值区域；每个字段需唯一标签和值，多个候选不猜。所有输出仍为 UNKNOWN，已识别候选不等于图框总数。参见 docs/title-cell-calibration.md。

实地试用依照 docs/project-pilot.md。对陌生图册先核对发行目录与修订，再通过 inspect_dxf(drawing, profile) 查未知图层和实体类型，从原生 DWG 样本核实语义后才应用项目映射。转档用 scripts/convert_dwg.py 记录哈希、诊断和失败原因。MCP 集合可能只返回预览，需完整证据时在本地跑对应 CLI，检查省略数量与 UNKNOWN。

工程量初筛使用 screen_quantities(drawing, profile, boq) 或 scripts/quantity_review.py。只量测经定位选择的顶层模型空间图元。图面计算量、清单工程量、现场完成量分别记录。单位未定、代理、外参、错口径、同项重复或证据缺失时停止确定对应差额或结论。

构件识别、图签网格和图面表示量见 docs/engineering-discovery.md。通过 inspect_dxf 的 engineering_graph 查看语义角色、尺寸差异和唯一近邻关系候选。screen_quantities 可省略 profile 以生成图面表示候选，或用绑定 SHA-256 的 selector 按范围、精确图层和块名筛查。检查同一构件的跨视图重复和清单口径。

新会话的 MCP 由绝对路径启动参数 --project-root 固定本地读取范围。inspect_dxf 找不到工程输入时，先读 input_diagnostic，再核实启动参数和相对路径。重新读取配置使用新的客户端进程。详见 docs/mcp-integration.md。

第三阶段工程试用见 docs/view-component-pilot.md。inspect_dxf 的 component_views 记录图例几何、视图边界、候选构件与显式实例编号。screen_quantities 的 view_measurements 按候选平面视图筛查；单视图候选量仍需复核图号、楼层、范围、重复和计量口径，禁止作为设计总量或现场量。项目清单对照继续使用按图纸哈希绑定的核定范围。

### 中心线重叠复核

对同一个平面视图内同类中心线或同一清单选择组，检查 LINE 和无弧度多段线在三维空间中的共线重叠。只在重叠长度大于零时记录冲突。duplicate_groups 是沿直线连通的疑似重叠句柄组，单个句柄表示同一多段线折返。组内各段不一定两两重合。遇到重叠时不得累加 evidence 内的分项读数，需回看原图核实构件身份、标高、系统及范围。汇总值和清单差额均不可用。

仅按解析后的坐标精确判断。微小偏移、弧段、跨组或跨图重复仍需独立复核。不同标高的投影重合、单点相交和端点相接均不据此判断重复。未命中不能证明无重复。

### 设备表和图块关联

inspect_dxf 的 semantics.details.component_views.equipment_schedule 提供水平设备表候选。仅当编号列和明确标注 L×W×H、mm 的尺寸列至少有两行对齐时提取。label_lwh_mm 是表内标注，不能用作图纸单位、块实测尺寸或数量依据。按规范化后的完整块名关联，保留前导零。重复编号或共用尺寸单元禁止关联。

representation_count 统计支持的非已知图例块参照，含未定位视图。by_view_kind 按受支持的块图形变换后外包范围分组，不能解释为台数。摘要最多八行、每行三个关联样本。完整证据用 scripts/check_semantics.py 文件.dxf --json --engineering-details 查看。跨表、旋转、缺单位、截断或未匹配需人工复核。


图块插入点可能远离实际图形。仅对可处理的平面块按图形范围判定视图，跨界、嵌套、不支持的图形及含宽度多段线保持未定位。若设备编号与尺寸列之间存在明确图例列，分别查看 legend.symbol、legend.block_name 及 legend.plan_representations。后者按视图记录同定义参照，不能当作设备台数。legend_code_conflict 表示行位置与名称证据冲突，须回查设备表、平面和设计版本。不得自动按编号合并、改名或结算。

设备表图例的 shape_search 对已定位平面中的其他块定义检索同形候选。按定义内直线、无弧多段线及圆的归一化几何匹配，允许直角旋转及镜像。只有候选证据，不改变型号或数量。多行共用几何返回 ambiguous。no_alias_match 限于可检索范围，检查 plan_inserts_without_fingerprint 和未定位对象。版本对比必须保留图纸哈希、图框、图例和参照句柄，不可将同名或同形视为同一设备。
