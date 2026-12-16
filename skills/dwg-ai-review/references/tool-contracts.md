# Tool contracts

Read only the subsection needed for the current check. Repository scripts
require a checkout; a standalone copy of SKILL.md is not an engine installation.

## Geometry screening

- inspect_dxf: input inventory, not completeness certification.
- screen_clear_width: requires explicit mm screening threshold. Supports
  top-level LINE and straight zero-width LWPOLYLINE on the selected layer.
  source_segments identifies original handle, layer, segment index and WCS
  endpoints; no implied door identity or true clear opening.
- screen_egress: provisional candidate Euclidean lower bound, not path length.
- FLAG = candidate to review; NO_FLAG = no candidate flag in supported scope;
  UNKNOWN = unable to screen. All three have compliance_status UNKNOWN.

## Rule retrieval and final decisions

search_rules returns candidates; verify version, original source and applicability.
summarize_screenings measures execution relative to a declared plan, not full
drawing coverage. Reviewed numeric decisions require independent trusted
manifest through the local CLI. Never generate or alter an approval manifest.

## Installation and privacy

Use the local checkout and optional MCP stdio configuration documented in
docs/mcp-integration.md at repository root. Only configure authorized drawings.
Tool annotations are advisory metadata, not OS isolation or authorization.

## Design relationship screening

screen_design_relations accepts a normalized package, not raw CAD. See design-grammar.md. Source locators and snapshot-scoped identities are required; no new file access or approval tool is exposed.

Wall normalization now expands supported nested INSERT references using ezdxf.matrix44(). `insert_path` is the ordered parent-to-child INSERT handle/name chain; combine it with leaf handle and segment_index to locate an instance within the same source DXF version. Layer 0 inherits insertion layer. Unsupported transforms or expansion budgets produce UNKNOWN. Recognized door marker INSERT anchors now share the wall traversal and world transform; the source marker carries the full path. Sub-window gaps require one unambiguous nearby marker. Proximity and block-name nominal width remain provisional, not actual door identity or clear width.

## Title candidate inventory

inspect_title_blocks returns candidate groups by layout and INSERT instance, explicit labeled text and known ATTRIB tags, source handles, recognized field slots and ambiguity. `inventory_complete` is always false until a separate actual-sheet inventory is established. No unrecognized template is reported as a drawing defect. Same-number differences require snapshot/discipline identity review.

Optional inspect_title_blocks calibration: relative JSON inside authorized root, maximum 1 MiB. Explicit sheet frame geometry and label/value cells; source digest bound. Output is candidate evidence, never an approval or actual sheet inventory. See docs/title-cell-calibration.md.
## 工程试用工具补充

- `inspect_dxf(drawing, profile?)` 在一次 DXF 读取后同时检查输入门禁和语义。可选配置为项目根目录内的相对 JSON。未知图层和实体类型的频次只用于建立取样清单。
- `screen_quantities(drawing, profile, boq?)` 接受项目根目录内的相对 DXF、版本哈希绑定 JSON 和标准化 CSV。输出图元句柄、坐标、选中量、不可用原因及同口径差额候选。设计总量与现场完成量保持未知。
- MCP 返回候选预览及省略数，完整证据使用本地 CLI。没有完整候选或遇到输出上限都不证明无问题。
