# 小缺口候选复核（small-gap-v1）

**只解决哪件事？** 在毫米制 DXF 的指定墙线层上，两段墙之间有小缺口，附近无唯一门图块。不能把它自动当成门，不能因为同图另一个普通缺口没触发阈值就忽略它。无独立登记也能输出缺口中点、两段墙的句柄、层与嵌套路径；在默认设置下，只要有未决且没有其他报警，输出 UNKNOWN。已有其他报警时保留 FLAG，同时报告未决。

## 证据从哪里来

仅处理默认几何窗口内的 0 < 墙线缺口 < 600 mm。默认几何设置中，缺口中点附近已有唯一可识别门标记时仍走既有标记候选路径，不适用本清单。普通缺口、窗、窄走道、完整门窗表和真实施工范围均不是此清单的覆盖对象。请在**一个已确认图号、楼层、版次、坐标系**内使用；多图混排不得假定已自动识别图框。

独立审图者依据原图、门表或另一套已核实的定位资料，按模型空间世界坐标登记。清单只写独立确认的位置、类别和轴线，不写宽度和测量结果。来源不要从程序候选反填；即使登记项完全匹配，也不保证清单已列出所有门。复核者在工具之外冻结原图、DXF 和清单，并另存清单原始字节 SHA-256。清单以被测 DXF 的字节摘要绑定版本，核对的是**实际读取的同一份字节**。摘要不等于签名；程序不能证明填写人的身份、来源独立性或图纸转换完整性。

示意（摘要占位不可直接运行；可运行合成例见 tests/test_small_gap.py）：

```json
{
  "format": "small-gap-v1",
  "sheet": "A01-1F",
  "revision": "R1",
  "source": "A01独立审读记录/开口组01",
  "wall_layer": "WALL",
  "drawing_sha256": "由复核者预先登记被测DXF原始字节的小写SHA256",
  "items": [
    {"id":"D01","kind":"door","center_mm":[1250,0],"axis_deg":0},
    {"id":"J02","kind":"not_door","center_mm":[1250,5000],"axis_deg":0}
  ]
}
```

每项 id 唯一，kind 为 door（门）、not_door（已确认不是门）或 pending（待定）；axis_deg 为墙线方向，自正 X 轴逆时针计，[0,180)。最大位置偏差 1 mm、方向偏差 0.1°，要求清单项和图上缺口互相仅有一个可能配对。以上是本算法的匹配参数，不是施工偏差或法定限值。墙段不在同一直线（数值容差 0.000001 mm）、重叠候选、多标记冲突、不可见证据和待定类别均不补认。登记 JSON ≤1 MiB、被测 DXF ≤50 MiB，登记项和小缺口各限 512。清单启用时不得更改缺口几何搜索参数。

## 入口

```text
python scripts/check_clear_width.py plan.dxf --min-width 900 --json
python scripts/check_clear_width.py plan.dxf --min-width 900 --small-gap-register gaps.json --small-gap-pin <复核者另存的清单SHA256> --json
```

MCP 复用 screen_clear_width，参数 drawing、min_width_mm、wall_layer 保持原义。需要独立核对时加 small_gap_register（专用项目目录下的相对 JSON 路径）和 small_gap_pin（复核者另存的摘要），两者缺一不可。不要把生成或改签清单权限交给筛查程序。MCP 长列表可能裁切，遇 omitted_counts 用本地 CLI 查看完整结果。

## 读结果

- small_gap_review.matched：实际一对一匹配的门或非门。只有 kind=door 补入门候选，取墙线几何距离，不推名义宽或实际通行净宽。独立登记并不替代既有门图块。
- missing：登记而未找到对应小缺口的 ID；extra：未登记缺口的索引，对应 unresolved 中的 gap_index，不宣称多了一樘门。unresolved 包括有歧义、不可见、待定或没有独立证据的缺口。
- REGISTER_MATCHED 仅指登记项在上述范围内一对一对应。即使全部是 not_door，若没有其他可量测候选，筛查仍为 UNKNOWN。REVIEW_REQUIRED 时须逐项复核；无清单、无小缺口时为 NOT_REQUESTED。输入错误、被测文件变更、摘要不符等直接 UNKNOWN，不可用重新签发摘要来掩盖。
- CLI 退出码 0=已识别候选未触发筛查参数，1=有报警，2=待核或输入错误。所有 compliance_status 均为 UNKNOWN。900 只是历史回归试验参数：既无建筑性质、楼层、疏散用途及人数等完整适用证据，也没有门框、门扇开启状态和面层后的通行尺寸。不能套用规则库 FIRE-005 作合规判断。

## 验收来源及限制

参考 [my334 的独立开口清单说明](https://github.com/my334/cad-engineering-delivery/blob/main/references/opening-review.md)及[回读匹配实现](https://github.com/my334/cad-engineering-delivery/blob/main/scripts/opening_review.py)的验收设计；对方核对定位圆心，并非从墙缝认门。这里改为模型坐标、轴向及互为唯一，歧义不抢配。参考其[删边反例](https://github.com/my334/cad-engineering-delivery)只移除一条合成墙边。旧摘要必须失效；仅在另设的合成修订对照中保留同一独立定位检查漏项，真实工程禁止自动重签。X 公开检索未找到可复验的直接证据。

未处理无几何线索的真门、实际 DWG/天正图元、任意墙体画法或窄走道语义。旧基准 door_small_unmarked 在不提供额外证据时仍按漏检统计，不更改历史真值。未据此宣称工程准确率提高。
