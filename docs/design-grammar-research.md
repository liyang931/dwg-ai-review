# 施工图生成规律与反向审查研究（v0.1）

## 三类规范来源（待逐条校准）

- 制图统一：GB/T 50001-2017，住建部发布公告 https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2018/art_17339_234638.html
- 专业制图：GB/T 50103-2010 总图；50104-2010 建筑；50105-2010 结构；50106-2010 给排水；50114-2010 暖通；50786-2012 电气。出版目录入口 https://ebook.chinabuilding.com.cn/zbooklib/conciseCatalogueList?SiteID=1&currentSublibInnerCode=00300001000100010001&sublibID=2250
- 交付深度：建筑工程设计文件编制深度规定（2016版），住建部 https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2016/art_17339_229701.html 。适用项目、地方及专项要求须另核。
- 工程设计规范与项目需求另行管理。不得把制图习惯、启发式规则或本研究中的例子当作强制条款。

## 研究方法

从合法取得的原文中提取表达规则、适用条件、例外、应具备的信息、对象及关系；使用 standards-reading 流程核对条文、版本、页码。先建立对象语义及来源，再定义关系谓词及反例，最后用合成与授权真实图纸验证。每个规则模板记录 source、scope、preconditions、required evidence、operator、exceptions、test cases、verification status。不上传标准全文。

借鉴 Eastman 等的对象/关系/属性审查（https://www.sciencedirect.com/science/article/pii/S0926580509001198），buildingSMART IDS 信息交付要求（https://github.com/buildingSMART/IDS），IfcTester 的规则与模型分离（https://github.com/IfcOpenShell/IfcOpenShell），NetworkX 图关系算法（https://networkx.org/documentation/stable/reference/classes/digraph.html）。当前只借鉴方法，不引入 IFC 或图数据库依赖。IDS 不是通用几何或 GB 审查器。

## 设计生成/审查逆向映射

设计输入 -> 适用规则 -> 计算/选型 -> 对象与关系 -> 制图表达 -> 交付图册。审查从末端逆向恢复对象和约束，并沿依赖边检查冲突与缺失。一个构件可有多个表达；同一属性只有在实例、版本、单位与口径一致时才可比较。设计意图不唯一，不能从图纸反推出唯一设计原因。

## 本轮原型

scripts/design_relations.py 对独立提供的规范化快照执行三个检查族：所需图纸是否存在、图纸/详图引用是否可解析、同一对象同口径属性是否矛盾。缺图仅在声明完整的目录范围内标 FLAG；其他情况 UNKNOWN。数字用 Decimal 比较；不同单位不自动换算；未核实身份、版本及文件范围由调用方处理。全部结果仅为候选筛查。未进行自动原图提取、真实项目验证或规范逐条编译。

后续：图纸标题/目录与索引自动抽取，CAD块/属性/轴网识别，建立对象与空间关系图，管线端口拓扑、设计计算依赖和跨专业图纸配准，最后将人工校准的制图与深度条文编译为可执行要求。每项必须有正例、反例、未知输入和真实盲测。
