# Pattern Edge：转移边条件作为编排硬过滤

编排（Pattern）原先只有 zone 正则骨架，无法表达「L→M 切换当日涨停」一类约束。需要在不毁掉现有 regex 配置的前提下，按编排 opt-in 增加转移条件。

**决定**：
- 配置增加结构化 `edges: [{from, to, when}]`（落库 `boll_patterns.edges`）；空数组=与旧行为一致。
- 匹配流程保持「正则命中 → 边条件二次过滤」；配置形态预留将来换 FSM。
- 边语义：原始日 zone 严格相邻；条件锚在 Arrival；同边多次取 any；多条边 AND；硬过滤。
- 保存时校验：有边则 regex 中 from/to 必须相邻 token（`L+H*M` + 边 `L→M` 拒存）。
- v1 谓词仅 `limit_up`：`(close/pre_close-1) >= limit_pct-ε`，限额按代码前缀（同 LNF，不看 ST）。
- 命中证据写入 `pattern_match_result.edge_hits`。

**曾考虑**：扩展状态字母表；整段换 FSM；正则内联注解；软加分。字母表易爆炸；FSM 过早；内联难校验；软加分模糊「编排定义」。

**不做（v1）**：炸板谓词、Departure 锚点、扫描层额外剔 ST、`pct_chg_gte`、正则内联语法。
