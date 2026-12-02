# dwg-ai-review

开源 DWG/DXF 施工图辅助审查引擎（Core Engine + Agent Skill + CLI + 本地 MCP）：**分专业 checklist 驱动的一审（Codex）＋证据驱动裁决的二审（条文核对）＋确定性几何检查（ezdxf）＋可检索的 distilled 规则库（`rules/`）**。目标不是让模型代替审图，而是让模型输出一份“每条都能复核”的初筛短名单。

> **声明：本仓库不含任何 GB 标准全文。** GB 标准文本受著作权保护，仅限合法取得后在单位内部使用，绝不上传公开仓库。本仓库只含方法、checklist、提示词、脚本与我们自己的 distilled 裁决（条款号＋意译要点，不贴标准原文大段）。

## v0.3-dev：四部分统一架构（开发分支）

- Core Engine：`scripts/review_engine.py`、几何检查器及规则检索。
- Agent Skill：`skills/dwg-ai-review/SKILL.md`。
- CLI：`scripts/review_cli.py`（本地人工控制的证据裁决）。
- MCP：`mcp_server/server.py`（实验性本地 stdio，只读候选筛查）。
- GitHub：同一仓库统一管理代码、测试、文档与版本。

安装与配置见 [MCP 集成说明](docs/mcp-integration.md)。真实工程合规、跨项目漏报率尚未独立验证；MCP 不提供人工审批写入接口。

## 为什么建这个仓库

实测教训（2026-11-30，杭州某半导体厂房 3#楼，22 条初审意见逐条核对后）：

| 结果 | 条数 |
|---|---|
| 成立 | 1 |
| 部分成立 | 18 |
| 需结合 DWG/厂家资料复核 | 3 |
| 不成立 | 0 |

“几乎全是部分成立、0 条不成立”说明：一审方向大多有影子，但数值、适用条件、条文依据不精确。原因聚合：条文错 7 条、图面事实待核 7 条、适用条件错 2 条、数值错 2 条。研发假设：确定性验证器可降低可复核错误；仍需独立基准与消融实验验证提升来源。所以本仓库的核心是三条铁律与确定性检查，不是换模型。

## v3（2026-12-01）：三模型评审后的改动

2026-12-01 把方案同步给 Gemini、Grok、ChatGPT 评审后的升级（评审原文存本地 `research_notes/`，不在本仓库）：

- **证据动态化**：一刀切五元组改为“公共证据字段＋分类证据字段”，按问题类型分 6 类（数值/尺寸、图纸矛盾、缺失、洁净/压差、厂家设备、说明缺失）；缺失类不要求逐字摘录。
- **二审由“只能降级”改为“证据驱动裁决”**：有新证据（DWG 几何、厂家资料、计算书）时允许升级，无新证据时禁止升级；合规状态/严重程度/处理状态三概念分开写。
- **覆盖率与未知率**：二审必须报告规则覆盖率、审查对象覆盖率与未知率；禁止用“全判待核实”刷准确率。
- **`rules/` 规则库**：96 条 distilled 规则（verified 86、pending 10），条文号＋适用条件＋阈值＋意译要点，不贴标准原文；检索脚本 `rules/retrieve.py`（精确查找＋关键词检索，查不到返回“未找到，判待核实”）；三张结构化表在 `rules/tables.json`。
- **回归测试**：3#厂房 22 条转 `tests/claims.jsonl`，评估脚本 `tests/evaluate_calibration.py`（库内引用身份校验与历史裁决回归，不等于条文正确率）。
- **语义预分类与输入门禁**：`scripts/semantic.py`＋`check_semantics.py`（图层名/块名→防火墙/普通墙/疏散门/普通门/洁净隔墙/未知）；`scripts/check_input_gates.py`（单位、外参、代理实体、块嵌套、重复图元，只报告、不判死刑）。

## 三条铁律

1. **每条发现必须带可复核证据**：按分类证据表给齐公共字段＋该类问题的分类字段（数值/尺寸、图纸矛盾、缺失、洁净/压差、厂家设备、说明缺失六类取其一）；缺项即判“待核实”，不许为凑字段填充无意义信息。
2. **每条数值必须由代码重算**：距离、宽度、面积、数量以确定性脚本或 MCP 查询值为准，模型不得凭目测估算。
3. **每条条文必须来自 `rules/` 检索**：条文号只能来自 `rules/rules.jsonl` 检索结果（96 条，verified 86、pending 10；检索脚本 `rules/retrieve.py`）或本次提供的条文原文；库里没有该条/子项就判“待核实”，无把握写“未引用”，不得凭记忆编造。

## 两阶段方法

**一审（Codex，GPT-6.2）**：终审用 Astra，批量初审用 Sol。dwg-mcp-server 只读 DWG；每次只审一个专业，只按该专业 checklist 逐条查；输出分类证据，等级 P0–P3。提示词见 `prompts/`。

**二审（条文核对，证据驱动裁决）**：逐条核对 `rules/` 检索结果与标准原文；有新证据（DWG 几何、厂家资料、计算书）时允许升级，无新证据时禁止升级；合规状态/严重程度/处理状态三概念分开写；同时反向查漏报——对每份 checklist 逐条问“图纸上是否有对应内容”，而不是只复核已列出的问题；并报告规则覆盖率、审查对象覆盖率与未知率。流程见 `docs/method.md`。

**确定性检查（scripts/，ezdxf）**：疏散距离、门/走道净宽、门窗数量、图名/图号/比例一致性、图层规范，全部由代码算出，模型只负责解释、不负责算数。语义预分类与输入门禁见 `scripts/semantic.py`、`check_semantics.py`、`check_input_gates.py`。

## 目录

```
dwg-ai-review/
├── README.md                  本文件
├── LICENSE                    MIT
├── prompts/                   Codex 审图提示词模板 v3（项目负责人视角）
├── checklists/                分专业 checklist（建筑/结构/给排水/电气/暖通/洁净工艺）
├── rules/                     distilled 规则库（rules.jsonl 96 条、tables.json、retrieve.py）
├── scripts/                   确定性检查脚本（ezdxf）与图层配置
│   ├── dwg_common.py
│   ├── check_title_block.py       图名/图号/比例一致性
│   ├── check_door_schedule.py     门窗编号与数量核对
│   ├── check_clear_width.py       门/走道净宽（区分名义宽与净宽）
│   ├── check_egress_distance.py   疏散距离（GB 50016 表 3.7.4）
│   ├── check_layers.py            图层与命名规范检查
│   ├── semantic.py                语义预分类（图层名/块名→角色）
│   ├── check_semantics.py         按语义角色统计＋图层约定检查
│   ├── check_input_gates.py       输入门禁（单位/外参/代理实体/嵌套/重复图元）
│   └── layers.default.json
├── tests/                     测试（程序生成的测试 DXF + unittest + 运行输出）
│   ├── claims.jsonl               3#厂房 22 条回归集
│   └── evaluate_calibration.py    回归评估（库内引用命中率＋未知率）
└── docs/
    ├── method.md              两阶段方法、二审规则、校准循环、路线图
    ├── calibration.md         3#厂房首个校准样本（22 条原因分类）＋v3 溯源
    └── rag-plan.md            两层设计：公开 rules/＋本机私有标准库
```

## 快速开始

```bash
# 1. DWG 转 DXF（Windows）：用 ODA File Converter（免费）批量转换
# 2. 安装依赖
pip install -r scripts/requirements.txt
# 3. 跑检查（示例）
python scripts/check_egress_distance.py 图纸.dxf --category 丙类 --fire-rating 一级 --floors 多层
python scripts/check_clear_width.py 图纸.dxf --min-width 900
python scripts/check_door_schedule.py 图纸.dxf 门窗明细表.csv
python scripts/check_title_block.py 图纸1.dxf 图纸2.dxf
python scripts/check_layers.py 图纸.dxf
# 4. 查条文：先跑 rules/retrieve.py，再引用条文号
python rules/retrieve.py "表 3.7.4"
python rules/retrieve.py "预作用系统 误喷"
# 5. 跑语义预分类与输入门禁
python scripts/check_semantics.py 图纸.dxf
python scripts/check_input_gates.py 图纸.dxf
# 6. 用 prompts/ 模板 + checklists/ 对应专业喂给 Codex 做一审
# 7. 按 docs/method.md 做二审（证据驱动裁决 + 反向查漏报 + 覆盖率/未知率报告）
```

各脚本的输入约定、量测方法与局限见脚本 docstring；疏散距离限值内置 GB 50016 表 3.7.4 数据，使用时须以项目采用的 GB 50016 官方版本核对。

## 不做的事

- 不把 DWG 原文件上传消费级聊天机器人（图纸含客户、厂区与安防信息）。
- 不做微调（没有数百条已标注“图纸事实—条文—结论”三元组之前，微调只会把幻觉固化）。
- 不采购自称“90%+ 准确率”的商业审图产品替代现有流程（均为 IBC 体系、无 GB 覆盖、自报未验证）。
- 不把任何 GB 标准全文放进本仓库。

## 许可

MIT，见 LICENSE。

## 合成缺陷基准（开发版）

[benchmarks/](benchmarks/) 固定18个带标签合成场景，对比固定历史版本的候选检出、漏报、误报及未知输入处理。公开开发集不等于独立盲测；已知漏报保留在分母，不宣称真实工程召回率。
