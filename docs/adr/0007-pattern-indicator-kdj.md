# Pattern Indicator：KDJ 作为编排硬过滤（升格 Chart Subpane）

布林编排仅有 Zone 正则与日线 Pattern Edge，无法表达「命中区间内 KDJ 金叉 / J 领先」一类动量约束。ADR 0003 将 MACD/KDJ 限定为 Chart Subpane；现需在**不进入 Indicator Engine**的前提下，让 KDJ 参与扫描硬过滤。

**决定**：
- Pattern 增加平行字段 `indicators: []`（落库 `boll_patterns.indicators`）；空数组 = 与旧行为一致（opt-in）。
- 匹配流程：**正则命中 → edges 二次过滤 → indicators 三次过滤**；多层 AND。
- 作用窗口：整段 regex 命中 span（含首尾 bar）；与 Edge 的 Arrival 单日锚点不同。
- v1 谓词仅：`kdj_golden_cross`（span 内 K 上穿 D）、`j_above_kd`（尽量全程 `J≥K∧J≥D`，可配 `max_breach_bars`，默认 1）。同 type 禁止重复；多条 AND。
- 计算：复用 `chart_subpane.apply_kdj`，参数固定 `(9,3,3)`；在与 zone 同源的 period bar **全序列暖机后**再切窗；**不写** `technical_indicators`。
- 周期：日/周/月均可（随编排 period 的 K 线算 KDJ）。Edges 仍仅日线（ADR 0006）。
- 命中证据写入 `pattern_match_result.indicator_hits`（与 `edge_hits` 并列）。试跑与正式扫描同一过滤链。打分逻辑不变。

**曾考虑**：塞进 `edges[].when`（边语义是 zone 转移，不适合区间谓词）；升入 Indicator Engine 落库（污染 pipeline，ADR 0003 已拒）；KDJ 参数可配 / 通用比较 DSL（v1 过重，难对表）。

**相对 ADR 0003**：本 ADR **升格** KDJ 的*用途*（可作 Pattern 硬过滤），**不改变**计算归属（仍非 Indicator Engine / 不落 `technical_indicators`）。副图展示路径不变。
