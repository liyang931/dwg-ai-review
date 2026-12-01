# dwg-ai-review

用 AI 大模型审施工图（DWG/DXF）的方法仓库：**分专业 checklist 驱动的一审（Codex）＋只能降级的二审（条文核对）＋确定性几何检查（ezdxf）**。目标不是让模型代替审图，而是让模型输出一份“每条都能复核”的初筛短名单。

> **声明：本仓库不含任何 GB 标准全文。** GB 标准文本受著作权保护，仅限合法取得后在单位内部使用，绝不上传公开仓库。本仓库只含方法、checklist、提示词、脚本与我们自己的 distilled 裁决（条款号＋意译要点，不贴标准原文大段）。

## 为什么建这个仓库

实测教训（2026-11-30，杭州某半导体厂房 3#楼，22 条初审意见逐条核对后）：

| 结果 | 条数 |
|---|---|
| 成立 | 1 |
| 部分成立 | 18 |
| 需结合 DWG/厂家资料复核 | 3 |
| 不成立 | 0 |

“几乎全是部分成立、0 条不成立”说明：一审方向大多有影子，但数值、适用条件、条文依据不精确。原因聚合：条文错 7 条、图面事实待核 7 条、适用条件错 2 条、数值错 2 条。结论：**提升来自确定性验证器，不是更强的模型**。所以本仓库的核心是三条铁律与确定性检查，不是换模型。

## 三条铁律

1. **每条发现必须带可复核证据**：五元组——图号＋图层/图元 ID 或坐标＋图纸原文逐字摘录＋量测值与量测方法＋条文号；凑不齐判“待核实”，不许编造。
2. **每条数值必须由代码重算**：距离、宽度、面积、数量以确定性脚本或 MCP 查询值为准，模型不得凭目测估算。
3. **每条条文必须带原文逐字引用**：条文号只能来自已验证条文库或本次提供的条文原文；无把握写“未引用”，不得凭记忆编造。

## 两阶段方法

**一审（Codex，GPT-6.2）**：终审用 Astra，批量初审用 Sol。dwg-mcp-server 只读 DWG；每次只审一个专业，只按该专业 checklist 逐条查；输出五元组证据，等级 P0–P3。提示词见 `prompts/`。

**二审（条文核对，只能降级）**：逐条核对标准原文；只能把“成立”降为“部分成立/待核实”，不能把“待核实”升为“成立”，只有项目负责人可以把 hold 转为 pass；同时反向查漏报——对每份 checklist 逐条问“图纸上是否有对应内容”，而不是只复核已列出的问题。流程见 `docs/method.md`。

**确定性检查（scripts/，ezdxf）**：疏散距离、门/走道净宽、门窗数量、图名/图号/比例一致性、图层规范，全部由代码算出，模型只负责解释、不负责算数。

## 目录

```
dwg-ai-review/
├── README.md                  本文件
├── LICENSE                    MIT
├── prompts/                   Codex 审图提示词模板 v2（项目负责人视角）
├── checklists/                分专业 checklist（建筑/结构/给排水/电气/暖通/洁净工艺）
├── scripts/                   确定性检查脚本（ezdxf）与图层配置
│   ├── dwg_common.py
│   ├── check_title_block.py       图名/图号/比例一致性
│   ├── check_door_schedule.py     门窗编号与数量核对
│   ├── check_clear_width.py       门/走道净宽（区分名义宽与净宽）
│   ├── check_egress_distance.py   疏散距离（GB 50016 表 3.7.4）
│   ├── check_layers.py            图层与命名规范检查
│   └── layers.default.json
├── tests/                     测试（程序生成的测试 DXF + unittest + 运行输出）
└── docs/
    ├── method.md              两阶段方法、二审规则、校准循环
    ├── calibration.md         3#厂房首个校准样本（22 条原因分类）
    └── rag-plan.md            本地 GB 条文 RAG 库搭建计划（标准全文不出本机）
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
# 4. 用 prompts/ 模板 + checklists/ 对应专业喂给 Codex 做一审
# 5. 按 docs/method.md 做二审（只能降级 + 反向查漏报）
```

各脚本的输入约定、量测方法与局限见脚本 docstring；疏散距离限值内置 GB 50016 表 3.7.4 数据，使用时须以项目采用的 GB 50016 官方版本核对。

## 不做的事

- 不把 DWG 原文件上传消费级聊天机器人（图纸含客户、厂区与安防信息）。
- 不做微调（没有数百条已标注“图纸事实—条文—结论”三元组之前，微调只会把幻觉固化）。
- 不采购自称“90%+ 准确率”的商业审图产品替代现有流程（均为 IBC 体系、无 GB 覆盖、自报未验证）。
- 不把任何 GB 标准全文放进本仓库。

## 许可

MIT，见 LICENSE。
