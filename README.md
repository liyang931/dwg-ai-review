# DWG-AI Review v0.4.7-lab

开源的本地施工图辅助审查工具：Skill + CLI + 只读 MCP。**有图先审图；只有现有清单与图纸的发行、范围能独立核实时，才给图表对照结论。** 当前是实验版，不是法定审图或工程结算工具。

| 公布的能力 | 核对边界 |
| --- | --- |
| 原文件先行 | 支持范围内的普通 DXF 标注和水平设备表可读，记录原文件摘要、图号／楼层轴线与图元。外参、代理、未知天正对象不可当作不存在。 |
| 跨图参数 | 同对象、同字段、同发行／范围且证据已绑定才确认冲突；字段或单位不同不强配。稀疏表必须同时验证相邻行距及同列字段，孤立或多值先待核。 |
| 已有 XLSX 对图 | 回查工作表、行／单元格。无同版证据只给候选；不生成清单，不做定额、取费、控制价、现场或结算量。 |
| 证据页 | 从当次结构化结果生成离线 HTML，支持内部跳转；不嵌工程原图，不要求在线托管。 |

不保证原生天正墙、门等属性解码，不保证完整节点／管网连通、工程全量计量或法定合规。真实工程应在授权设备使用。这个公开快照仅含代码、通用文档和合成测试，不含工程／聊天资料、实审结果或私有发行与权限收据。源码推送也不会自动安装为任一客户端的插件。

## 本地跑一遍合成样例

需要 Python 3.10+（本轮是在 3.12 验证）。建议先创建隔离虚拟环境；以下 Bash 命令不读取实际工程材料。

~~~bash
python -m pip install -r scripts/requirements.txt -r mcp_server/requirements.txt
case_dir="$(mktemp -d)/synthetic-inputs"
python examples/owner_review/make_cold_demo.py "$case_dir"
python scripts/review_cli.py owner-screen --project-root "$case_dir" -- 暖通平面.dxf 电气设备表.dxf
python scripts/review_cli.py owner-screen --project-root "$case_dir" -- 暖通平面.dxf 电气设备表.dxf 设备安装.xlsx > "$case_dir/result.json"
python scripts/owner_evidence_page.py "$case_dir/result.json" > "$case_dir/evidence.html"
~~~

两张图可先单独审；追加的合成 XLSX 缺独立发行绑定，只报可定位候选，不报差量或漏项。已有真实独立发行信息才走受控案例核对，不能由模型给自己发可信摘要。支持格式、只读路径和已注册宿主接入见 [业主双线核对](skills/dwg-ai-review/references/owner-review.md)、[本地 MCP](docs/mcp-integration.md) 和 [原图取证](docs/dwg-evidence.md)。

## 验证与许可

~~~bash
python -m unittest discover -s tests
python tests/evaluate_calibration.py
~~~

校准只使用公开合成引用用例及规则索引，衡量程序防错与复现，不代表真实项目准确率。规则库只附引用标识、条件及意译，不包含标准全文。项目按 [MIT](LICENSE) 提供。
