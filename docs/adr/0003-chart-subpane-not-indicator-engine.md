# Chart Subpane（MACD/KDJ）不进 Indicator Engine

`docs/06` 曾把 MACD、KDJ 列为 Indicator Engine 二期并写入 `technical_indicators`。看盘需求需要通达信对齐的 MACD/KDJ 副图，但 PSE 核心判定仍是布林 Zone / DTW；若把副图并进 Market Pipeline 的 `indicators` 层与脏因子重算，会扩大权威指标面、拖慢无关链路，且与「副图仅供展示」产品边界冲突。

**决定**：MACD/KDJ 作为 **Chart Subpane**：后端纯函数对齐通达信、挂在 `/api/stocks/{symbol}/bars` 供「布林编排」「个股走势」两 Tab 的 ECharts 使用；不进 `calculate_indicators`、不落 `technical_indicators`、不参与脏因子。KDJ 作为编排硬过滤的升格见 **ADR 0007**（仍复用本模块纯函数，仍不进 Indicator Engine）。

**曾考虑**：前端现算（难与 BOLL 同栈对表）；塞进 Indicator Engine（对齐旧文档但污染 pipeline）。
