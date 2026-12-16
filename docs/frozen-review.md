# 同图跨视图复核

这条开发流程只核对有独立参照的已登记对象。适用于从平面图和另一视图识别同一编号，以及在指定平面内对这些编号的图面表示计数。仅支持模型空间顶层普通 INSERT，编号必须是原图中的显式属性。它不推断工程合规、全楼设计总量、现场完成量或漏报率。

## 在 Windows 上复验

使用 Python 3.11 或 3.12，在仓库根目录运行 PowerShell。样本只在本机新建的临时目录中生成，无需 CAD 软件或模型密钥。

```powershell
$env:PYTHONUTF8 = "1"
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r scripts/requirements.txt -r mcp_server/requirements.txt
$work = Join-Path $env:TEMP ("dwg-check-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
$case = Join-Path $work "sample"
$report = Join-Path $work "report.json"
$pin = & $py tests/synthetic_agent_case.py $case --crowded
& $py scripts/review_cli.py $case --pin $pin --save $report
& $py scripts/review_cli.py $case --pin $pin --replay $report
& $py -m unittest discover -s tests -p test_frozen_review.py -v
& $py -m unittest discover -s tests -p test_mcp_adapter.py -v
```

合成样本故意把 FFU-15 放在第 9 条关联。预览只有 8 条，补读一次后应只计平面中的 1 台。返回的 `candidate.evidence` 中，平面和剖面各保留一个图元、属性句柄及其图框、图名和图例证据。删掉合成目录中的参照或在文件末尾追加空格，原摘要下的复算均应待核。每次生成的 DXF 字节和摘要可能不同。

## 冻结与信任边界

由独立复核人选取同一发行版本，在专用目录准备以下三个文件。只要对应图号的局部资料，不需要重导全套图纸。

- `drawing.dxf` 为已核对原生图的毫米制 DXF，不超过 50 MiB。由复核人确认目标范围的天正对象、图层和属性可读，不能以转换成功替代确认。
- `scope.json` 为核对目标和规则口径。编号使用大写，句柄使用同一 DXF 的大写十六进制值。仅在原生核对完成时，由复核人填写 `native_checked`。未知或未读填 `unconfirmed`。
- `reference.json` 为独立登记表的结构化摘录。填写可回查的定位、同版绑定字段及完整一一对应的句柄。每个 JSON 限制 1 MiB。不得以模型预测或本次工具输出反填参照。

以下为字段示例，省略处必须由操作者按原件填写。也可查看合成脚本生成的两个 JSON 文件。

```json
{
  "drawing_id": "H-01", "revision": "A", "drawing_sha256": "<实际的64位小写摘要>",
  "goal": "cross_view_count", "rule": "explicit_tag_v1",
  "kind": "fan_filter_unit", "plan_view": "3B", "tags": ["FFU-15"],
  "source_status": "unconfirmed"
}
```

```json
{
  "drawing_id": "H-01", "revision": "A", "drawing_sha256": "<同一摘要>",
  "rule": "explicit_tag_v1", "kind": "fan_filter_unit", "plan_view": "3B",
  "locator": "设备对照表 A版 第3行",
  "items": [{"tag": "FFU-15", "plan_handle": "42", "other_handle": "45"}]
}
```

`explicit_tag_v1` 是图面匹配方法的版本，不引用 GB 规范。每批限定一个平面和一种可计数角色（`component_views.COUNT_ROLES`），1 至 32 个唯一编号。一个编号必须恰好对应一个平面符号和一个非平面符号。多于两处也待核。目标 `cross_view_identity` 只核对身份，`cross_view_count` 还要求该平面中已识别的同类符号与登记集合恰好相同。未识别的对象仍不在可证明范围内。

在复核人控制的本地环境运行 `python scripts/review_cli.py INPUT --freeze NEW_CASE`。只复制上述文件且不覆盖，独立保存首次返回的 `pin`，用只读权限隔离原件、快照和摘要。摘要为文件名到各文件原始字节 SHA-256 的映射经 `review_trust.canonical_hash` 计算的值。`FROZEN` 只说明快照创建完成。摘要不是签名，不能鉴别复核人或证明参照内容正确。任何人若能同时更换原件和外部摘要，便超出该机制的信任边界。不要把快照、图纸或实际项目报告提交到仓库。

## 工具调用与验收

- [技能的逐轮选工具说明](../skills/dwg-ai-review/references/frozen-review.md) 适用于有 CLI 或本地 MCP 的宿主。宿主显式传入动作前缀时，每次最多追加一个建议动作，工具也支持直接重放完整前缀。省略动作参数时采用固定策略，由目标决定是否计量，由未解编号触发一次完整关联补读。循环最多四步，停止或失败后不自动重新开局。
- `review_gate.accept` 重新打开快照，校验外部摘要后按同一规则重新解析原始字节，不接收宿主提供的“通过”字段、审批或自报参照。核对原始属性、图例及视图、唯一性、目标句柄集合，必要时用原来的 `view_measurements` 复算。预览和完整模式使用同一识别引擎，补读可找回预览省略项，无法解码未读的专有对象。
- CLI 返回 `NEEDS_ACTION` 或 `UNKNOWN` 时退出码为 2。先看 `reason` 及 `trace[].unresolved_tags`，只补对应图号、版本、原生对象或参照行。证据变动需独立复核后另建快照，不能更新旧摘要把旧报告认作有效。遇到单位、外参、代理、相关阵列或嵌套、不可见证据、重号及参照错版时保留待核。
- `CANDIDATE_VERIFIED` 退出码为 0，只证明该候选在当前规则下与登记项一致。报告中的 `compliance_status` 永远为 `UNKNOWN`。建议保留代码提交号和依赖版本。使用同一外部摘要和 `--replay` 复算已保存的报告，核对规范化 JSON 全文。报告没有防伪签名，动作列表可重演，不能证明操作者身份或模型版本。
- MCP 的 `review_frozen_case(case, pin, actions=None, replay=None)` 不提供写入、冻结和正式审批。沿用项目根、子进程时限和结果大小限制。合成样本以外的敏感数据仅在获准的本地环境处理，注意宿主能看到返回的证据。

设计参考了 [CAD Engineering Delivery 的独立参照与冻结原则](https://github.com/my334/cad-engineering-delivery/blob/main/references/engineering.md)。实现仅调用本仓库原有识别、计量、证据摘要工具，未引入新 CAD 引擎。

## 平面数量边界补丁（2026-12-14）

- 对支持的平面符号，以块定义几何经基点、旋转、缩放和镜像变化后的世界坐标包围范围判定视图，不以插入点、编号文字的位置或字宽代替。支持有限的直线、无宽度无圆弧轻量多段线、圆；文字属性仅用于编号和可见性核对。只支持能够可靠求范围的平面符号，不是完整渲染器。
- 复查同名、可分类或具有已识别图例几何签名的其他表示。多视图相交、跨界、相关阵列/裁剪/嵌套或不可见证据，按有影响的平面及种类冻结候选数量。未知范围无法排除时，同种类可扩大待核；遍历不完整时不发布无法保证的分项。既无可识别角色、编号、同名块又无匹配几何的对象仍可能漏读，原始图纸核对不可省略。
- 计数待核时定位 `trace[].plan_view`、`kind`、`rejected[].handle`，嵌套另看 `source_handle`。身份和数量分开：其他未编号对象不当然推翻既有明确的编号匹配，身份核查仍须使用独立冻结、目标明确的输入，不允许改写旧摘要。新版本增加了图例的视图标识，旧报告需重新计算并按版本留档。
- 该限制适用于冻结入口和自动分视图数量 `view_measurements`，不覆盖独立的旧版目录汇总 `groups` 或人工清单匹配，后两者不得作整图已核量。复验命令：`python -m unittest discover -s tests -p test_count_scope.py -v`。
