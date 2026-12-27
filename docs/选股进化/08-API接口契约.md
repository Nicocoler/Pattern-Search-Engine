# 选股进化前后端契约

以下记录接口约定。后端 [main.py](../../backend/app/main.py) 现有路由及响应继续兼容。新接口统一前缀 /api/pse/v1。桌面与网页使用同一任务服务。字段值见 [数据库契约](07-数据库详细设计.md)。

## 通用约定

- 新接口 JSON，成功返回 {"success":true,"data":{},"error":null}。失败返回 {"success":false,"data":null,"error":{"code":"VERSION_CONFLICT","message":"任务已改变","current":{}}}。下文仅展示 data 或请求体。
- ID 均为字符串，操作键为 UUID。日期 YYYY-MM-DD，时刻带 +08:00 偏移。enum 使用 07 中英文小写值。owner 由服务端确定。未知写字段拒绝。未指定日期的今日视图使用最近已发布行情日，显示是否滞后。
- GET 列表 limit 默认 50、范围 1～200，offset 默认 0 非负。返回 items,total,limit,offset。候选翻页锁 run_id。任务用 position,id 排序，动作后按任务 ID 续看，禁止靠递增 offset 跳过已移除的行。
- 写操作带 op_id。相同请求重试返回原结果。重复键内容改变返回 409 IDEMPOTENCY_CONFLICT。旧版本 409 VERSION_CONFLICT，证券或候选不符 409 TARGET_MISMATCH，失效批次 409 STALE_RUN，找不到 404 NOT_FOUND，无效参数 422 INVALID_INPUT，行情缺失 503 DATA_UNAVAILABLE。错误保留可重试信息，不暴露数据库或配置。

## M1 扫描与历史

| 方法与相对路径 | 请求 | 响应 |
|---|---|---|
| POST /runs | op_id，purpose=formal 或 research，trade_date 可省，period 默认 daily，window_bars 默认 60，end_within 默认 1，codes 仅研究可传 | 202，run_id、status。正式仅限最新行情日、全市场日线、60/1，参数不符返回 422，自动同步在服务内调用同一发布流程 |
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
| GET /reviews | target_date、state、source、pattern_key、pending_first 可选，group=today/backlog/all | 列表加 trade_date、resume_task_id、counts、pattern_groups、processed_total、followup_total、stale。任务项见下例（非盲评含 best_pattern_key/name、match_start/end_date、pattern_keys） |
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

M3 复用既有桥接 push/pull/ack 做能力评估，禁止把仅收到指令视作已切股。M4 主动案例独立于每日任务，M5 查询见下节。

## M4.5 分页与重放

- `GET /reviews` 默认保持原顺序。网页和小窗传 `pending_first=true`，服务端先筛选再将待看排到已处理之前，组内保留复看优先、日期、名次和 ID 顺序。`state=done` 合并 rated 和 skipped，`source=new` 与网页原先的 initial、first、returning、gap 筛选一致。
- `total`、`processed_total`、`followup_total`、`resume_task_id` 按当前筛选的全部页计算，分别为总量、已处理、复看来源数量和首个待看 ID。没有待看时续看 ID 为 null。`counts` 保留原统计范围。
- `POST /samples/{sample_id}/replay` 默认窗口为 60。返回 `rule_version`（当前生效规则定义摘要）、`data_complete`、`first_hit_date`、`first_late_hit`（可空的区间后首个命中日详情）。`days[].hits` 仅含当日结束的命中，`earlier_hits` 为较早结束的明细。`overall_status` 取 covered、missed 或 insufficient_data。过晚信号不参与区间内统计，模拟不发任务。

## M5 只读研究接口

前缀 `/api/pse/v1/research`，沿用 PSE 成功及错误信封，ID 以字符串交换。两个 POST 只接收计算参数，不保存记录。

| 请求 | 输入与结果 |
|---|---|
| GET 根路径 | start、end 含两端。stock 查代码或名称，origin 取 daily、followup、manual_history，grade 为四级或 skipped、pending，pattern 为名称片段或键，digest 为版本前缀。offset 从 0 起，limit 默认 40、上限 100。返回 filters、total、stocks、candidates、各等级及待评跳过总量和 items |
| GET /quality | day 缺省为最近正式交易日。返回 day、run_id、new、all、patterns、overlap。没有正式批次返回 404 |
| GET /rules | 当前启用日线编排定义和 digest，不初始化或补写规则 |
| POST /export | ids 为 1～40 个不重复的有效样本 ID，period 取 daily、weekly、monthly。按请求顺序返回 pse.research.v1 清单，含版本、修订、原始得分和命中、区间、标签及截止图序列与摘要。主动样本没有正式排名，重建来源用图表摘要标识。after_attachments 仅保留标识、来源、含未来标志和摘要 |
| POST /experiment | ids 同上，key 为编排键，digest 可选且网页会传入，草案支持 regex、min_total_days、denoise_min_len。天数 0～60。更改表达式支持 LMHU、字符组和简单量词，最多 3 个变长量词。返回前后规则、逐样本变化、计数、lost_perfect 和 removed_reject |

在项目根执行 `python -m scripts.pse_research --stock sz000001 --export 4 --period daily`。省略 --export 仅取摘要及列表，导出取当前页前 N 个有效样本，输出到标准输出。--offset 翻页。使用前核对数据库连接，研究结果可能包含私人备注。

### 样本研究易用性优化

研究列表增加 grade=rated，仅返回有有效评价的样本。groups 按除评价外的筛选条件返回各等级的 count 和 latest（最近的样本 ID，同日按代码升序、ID 降序，待评和跳过为 null）。缺失分组按 0 处理。未传 grade 仍查全部记录。
