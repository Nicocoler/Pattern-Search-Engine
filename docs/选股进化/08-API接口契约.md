# M1/M2 前后端契约

以下是计划接口。后端 [main.py](../../backend/app/main.py) 现有路由及响应继续兼容。新接口统一前缀 /api/pse/v1。桌面与网页使用同一任务服务。字段值见 [数据库契约](07-数据库详细设计.md)。

## 通用约定

- 新接口 JSON，成功返回 {"success":true,"data":{},"error":null}。失败返回 {"success":false,"data":null,"error":{"code":"VERSION_CONFLICT","message":"任务已改变","current":{}}}。下文仅展示 data 或请求体。
- ID 均为字符串，操作键为 UUID。日期 YYYY-MM-DD，时刻带 +08:00 偏移。enum 使用 07 中英文小写值。owner 由服务端确定。未知写字段拒绝。未指定日期的今日视图使用最近已发布行情日，显示是否滞后。
- GET 列表 limit 默认 50、范围 1～200，offset 默认 0 非负。返回 items,total,limit,offset。候选翻页锁 run_id。任务用 position,id 排序，动作后按任务 ID 续看，禁止靠递增 offset 跳过已移除的行。
- 写操作带 op_id。相同请求重试返回原结果。重复键内容改变返回 409 IDEMPOTENCY_CONFLICT。旧版本 409 VERSION_CONFLICT，证券或候选不符 409 TARGET_MISMATCH，失效批次 409 STALE_RUN，找不到 404 NOT_FOUND，无效参数 422 INVALID_INPUT，行情缺失 503 DATA_UNAVAILABLE。错误保留可重试信息，不暴露数据库或配置。

## M1 扫描与历史

| 方法与相对路径 | 请求 | 响应 |
|---|---|---|
| POST /runs | op_id，purpose=formal 或 research，trade_date 可省，period 默认 daily，window_bars 默认 60，codes 仅研究可传 | 202，run_id、status。正式限定 B02，自动同步在服务内调用同一发布流程 |
| GET /runs | trade_date、status 可选，按 id 倒序 | 批次列表，含 is_current |
| GET /runs/{id} | 无 | run_id、trade_date、period、scope、status、counts、baseline_id、is_current、error、published_at |
| GET /runs/{id}/candidates | group=all/new/initial/gap，默认 all | 列表项 candidate_id、run_id、code、name、status、score、rank_all、rank_new、match_count、evidence_id |
| GET /candidates/{id} | 无 | 上述字段及 matches，含规则快照、区间、eligible、分项和证据。默认计数仅合格命中 |
| GET /evidence/{id}/bars | period=daily/weekly/monthly，view=as_of/after，默认 as_of。from、to 可选 | code、as_of、mode、period、view、bars、available_from、cutoff。每根含 date、open、high、low、close、volume、BOLL 三轨及指标，暖机不足返回 null |

新接口只读已发布候选或完成的研究批次。执行状态独立可查。as_of 的 to 超过截止日则截断。after 单独加载并标记事后范围。旧 /api/jobs/scan-boll-patterns 不带正式意图时保持原扫描行为，不写正式头指针。

正式手动触发示例。省略日期由服务端锁定本次行情日，重试保持同一批次。

```json
{"op_id":"f1c87517-d475-4845-89f9-2c3e34f0d64d","purpose":"formal","period":"daily","window_bars":60}
```

首次受理的 HTTP 202 响应示例。状态查询以返回的 run_id 为准。

```json
{"success":true,"data":{"run_id":"42","status":"queued"},"error":null}
```

发布开关关闭时拒绝正式触发并返回 409 PUBLICATION_DISABLED。无效或拒绝的请求不得占用成功操作键。已受理批次失败后原键仍指向失败记录，主动重跑换新键。

## M2 工作台

| 方法与相对路径 | 字段 | 结果 |
|---|---|---|
| GET /reviews | target_date、state、source、pattern_key 可选，group=today/backlog/all | 列表加 trade_date、resume_task_id、counts、pattern_groups、stale。任务项见下例（非盲评含 best_pattern_key/name、match_start/end_date、pattern_keys） |
| GET /reviews/{id} | 无 | 当前任务与 sample、followups、最近修订 |
| POST /reviews/{id}/actions | 公共写字段见下例，附 action 对应载荷 | task、sample_id、revision_id、next_task_id、counts。末尾 next_task_id=null |
| GET /reviews/{id}/history | 按 id 倒序分页 | 修改前后、时间、客户端、撤销关联 |
| GET /preferences 与 PATCH /preferences | 写传 op_id、expected_version、变更字段 | auto_near、blind、layout、version |
| GET /stats/daily | target_date，scope=workload/new/all，后两者可选 run_id，默认该日有效批次 | total、pending、skipped、rated、各等级计数、completion、coverage、approval、perfect_rate、run_id、top。比率 0～1 或 null |

任务项示例

```json
{"task_id":"91","target_date":"2026-12-16","code":"sz300411","name":"金盾股份","version":2,"candidate_id":"42","evidence_id":"17","sources":["first","followup"],"state":"pending","grade":null,"position":3}
```

评价请求示例

```json
{"op_id":"55156665-42ea-4702-99ce-8b6fd2e63e28","expected_version":2,"target_date":"2026-12-16","code":"sz300411","candidate_id":"42","evidence_id":"17","client":"web","action":"rate","grade":"perfect","view_state":{"period":"daily","bars_visible":120}}
```

公共字段为 op_id、expected_version、target_date、code、candidate_id（可为 null）、evidence_id、client（web 或 desktop）、action。任务 ID 取路径。服务端返回 task_id 与更新后版本，冲突返回当前任务供用户核对。

- rate 传 grade，选传 note、view_state。改评复用 rate。skip、reopen 无额外字段。undo 传 revision_id。仅 rate、skip 默认自动前进。
- annotate 传 note 或 tag_ids，未传字段保持原值。M2 支持文字，M4 接入标签管理。可在上一条样本补注。
- schedule 传 kind 与 offset_sessions（1、3、5）或 due_date 二选一。cancel_schedule 传 followup_id。计划以任务目标日计算，补评时已过期则提示调整至下一交易日。
- workload 只统计当日任务，top 为空。new/all 的 top 按批次返回 k、slots、rated、approved、approval，详见 B14、B15。无发布批次时允许查 workload，排名查询返回 404。

M3 复用既有桥接 push/pull/ack 做能力评估，禁止把仅收到指令视作已切股。M4 主动案例独立于每日任务，M5 研究查询契约在进入相应里程碑时补齐。
