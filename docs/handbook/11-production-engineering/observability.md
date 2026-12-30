# 11.1 可观测性：从权威事实推导 SLI 与故障归因

> V3 正文：L1 指标口径、错误预算、聚合与告警推导；L2 OpenTelemetry Tracing API、Prometheus 指标文档（2026-12-29 复核）；L3 固定 reference 观测与对账代码；L4 SQLite 只读一致快照、实际 lease 接管及合成遥测缺口。未执行真实 OTLP、Prometheus/Grafana、生产负载或模型效果评测。

R1 成功提交修复任务后 Worker A 调用模型，报告了5个 token，随后失联。Worker B 接管并提交完成状态。假如 A 的 claim 日志被采集两遍，B 的终态日志因采集器断开丢失，看板会报“三次执行、零次完成”。而权威账本里只有一个 Run、两次 claim、一次成功、5个已报告 token。两种观测并不矛盾：它们数的是不同的对象。

更麻烦的是另一个 Run：Runtime 已记录远端执行意图，但 Provider 回执无法核实，因此停放等待对账。即使 HTTP 健康检查全部为200、Worker 空闲、模型没有报错，用户的任务仍未交付。生产工程首先要定义**什么是事实、什么是完成，以及要在何时判断**。

## 1. 三类身份与两条观测链

| 身份 | 计数对象 | 权威证据 |
|---|---|---|
| request_key → run_id | 接受的业务意图（重试不增加 Run） | request mapping、Run 状态与事件 |
| run_id / lease_epoch | 执行权的领取与接管 | ownership 事务、claimed 事件 |
| request_id / response_id | 某次模型调用及报告用量 | 预留/用量账本；供应商账单另核 |
| operation_id / execution_id | 某次外部执行及结果 | 意图、原 Provider identity 与有效 receipt |
| trace_id / span_id | 某次遥测采集的因果路径 | SDK/exporter/采集端，可能丢失、采样或重复 |

前四类是业务层身份，不应从第五类推测。一次 Attempt 可能有多个模型请求和工具请求，模型请求成功也可能没有交付有效产物。Remote execution acknowledged 更不等于最终 Workspace report 已导入。参见 [Runtime Pool](../03-agent-runtime/pool.md)、[持久执行](../03-agent-runtime/durable-execution.md)、[Workspace 版本](../05-execution-environment/workspace-versions.md)。

![Run 可观测性](/diagrams/run-observability.svg)

图 11-1：执行和遥测跨多个 Attempt，事件日志是持久业务事实，Trace 是可丢弃的因果诊断信号。[查看原图](/diagrams/run-observability.svg)。

OpenTelemetry 的 [Tracing API](https://opentelemetry.io/docs/specs/otel/trace/api/) 定义 Span 的生命期、父子关系、状态和 Link。一个持续数小时的 Run 不宜被建模为一个必须在线数小时的 Span。接单、领取、调用模型、调度 Sandbox、提交报告分别产生有界 Span；被动等待或再次激活可以用新 Trace，并 Link 之前的因果上下文。Trace 还可用于找出排队后延迟究竟出现在远端队列、模型首 token 还是本地锁竞争；但 trace context 不能用作认证凭据。

![权威快照与可能丢失的遥测](/diagrams/v3-observation-census.svg)

图 11-2：两条信息链使用相同业务身份但拥有不同语义。图中1/2/1与3/0来自本章本机测试，非真实采集器丢包基准。[查看原图](/diagrams/v3-observation-census.svg)。

## 2. 指标应由状态契约决定

先对照一个未归档、当前观测范围完整的 cell；接受 Run 的数量与外部请求映射数是不同的量：

```text
accepted = count(runs)                       # 当前完整范围内成功受理的 Run
external_requests = count(request_mapping)   # 外部入口映射，非内部子 Run
runs_by_state(s) = count(runs where state=s)
sum_s runs_by_state(s) == accepted
attempts = count(committed claim events)      # 事件保留完整时
reported_tokens = sum(known model usage.total_tokens)
unknown_requests = count(model usage where state=unknown)
```

只有在每个 Run 恰有一个受理请求映射、映射和 Run 同范围保留的入口（例如第二篇的 HTTP fixture），external_requests 才等于 accepted；[持久委派](../09-orchestration/scheduling.md)和[事件激活](../06-cloud-agent/activation.md)也可产生内部 Run，没有该外部映射。全历史接受量以受理事件或独立持久计数为准。

每个状态按固定枚举输出，已知状态为空时输出0；出现新状态时应识别版本不匹配，不能用零掩盖。如果过期 Run 与事件采用不同归档策略，须保留历史累加投影或限定查询范围，按状态求和与 accepted 的等式也要在一致的 scope 上成立。归档后的快照数量不能直接实现全历史计数器。

不同查询语义不可混用：

| 指标示例 | 类型、单位 | 起止事实或用途 |
|---|---|---|
| accepted_total | 持久单调 Counter / 次 | 成功受理 Run 的次数，含内部受理、不含同一 Run 重试 |
| runs{state} | Gauge / 个 | 当前某状态数，可以增减 |
| model_requests{state} | Gauge / 个 | pending、known、unknown，不等同 HTTP 成功数 |
| oldest_queue_age_seconds | Gauge / 秒 | 待调度 Run 最早可运行至今；不以平均值掩盖饿死 |
| queue_delay_seconds | Histogram / 秒 | 受理或再次 ready 到 claim，区分首次/再次 |
| model_request_duration_seconds | Histogram / 秒 | 单次请求开始至终止，另测 TTFT |
| sandbox_ready_duration_seconds | Histogram / 秒 | 创建意图至可执行确认，不是 API 返回 ID |
| completion_deadline_met_total | Counter / 次 | 独立验收通过且截止时间内发布于成熟 cohort |

这些名称为示范，并非 OpenTelemetry 规定的 Agent 语义。对于快照 gauge 不使用 rate 来近似业务完成率：一个运行中的任务从 waiting→running 会让一组 gauge 分别减1/加1，但它只是一条状态转换。要统计流量，使用权威事件投影、稳定计数窗口与原子游标；[Event Store](../07-state-and-memory/event-store.md) 已演示崩溃重放后的投影提交。

### 不完整的快照也可能制造故障

如果 exporter 先查 running=1，另一个 Worker 随后提交 known usage 和 succeeded；再查 usage=known=1，输出 running/known 可能是一种真实中间状态，也可能只是两个不同时间点的组合。因此不能从查询组合推断 workflow 在哪个状态。选用数据库一致快照，定义各列对应同一读版本：

```text
BEGIN read snapshot
  SELECT state, count(*) FROM runs GROUP BY state
  SELECT state, count(*) FROM usage_ledger GROUP BY state
  SELECT SUM(total_tokens) FROM ...
COMMIT
```

PostgreSQL 默认 Read Committed 的多条 SELECT 可能看到不同提交版本；reference 用 REPEATABLE READ READ ONLY。SQLite 测试采用只读连接、BEGIN 和 WAL 模式，让写连接在第一次查询后实际提交，再验证读者仍看见原 snapshot。跨 cell/Provider 没有这样的单库事务；各快照附带时间/版本/来源和 freshness，保持未知状态，不能把各自最新读数佯装成全局原子时刻。

若每次 scrape 执行全表 GROUP BY，假设保留1000万行，每15秒 scrape 一次、6个独立 query，逻辑行访问量约为每分钟2.4亿行（假设每个查询都扫全表，无索引/裁剪，非实测）。生产可增加按事件增量的聚合表、时间分区、只读副本，成本是投影传播延迟与额外写入；查询读取 checkpoint/version、lag 与 rebuild 状态。不让观测压力拖垮接单事务。

## 3. 用户体验的 SLI：成熟 cohort 而非完成样本

先约定 SLO：对被持久接受且符合承诺的任务，90秒内产出经验证的结果，月度达到99%。令每个任务有 accepted_at、deadline、validation_version、terminal/result_ref、receipt requirement；如果承诺是交付 PR，则必须有有效外部回执，不仅是本地测试通过。

在观察时刻 T，选取 acceptance window 内已达到其 deadline 的符合口径 Run，即成熟 cohort：

```text
eligible = {r | accepted_at in window, eligible(r), deadline(r) <= T}
good = {r in eligible | independent_verified_at <= deadline
                       AND required_delivery_receipt_at <= deadline}
SLI = |good| / |eligible|
```

上式对不需要外部交付的任务忽略 receipt 条件；空 cohort 为未定义，不写成100%。资格在受理时确定，取消是否排除应先定义，等待批准有独立用户等待指标和明确承诺策略，不事后修改口径。在90秒以内成功即完成但窗口尚未成熟的 Run 可以显示当前进展，不应混入完整版 SLI。

举例（假设数据）：100个成熟任务，90个在截止前验收通过，5个明确失败，5个仍排队/等待对账。仅取完成样本会给出90/95=94.74%，正确截止成功率为90/100=90%；迟到成功可以修复最终结果但不能回写成按时成功。对应业务事件应保留真实接受、验证与交付观察时间；单机教学 Run event 只有 seq，没有持久 timestamp，本轮**没有从该库算90秒 SLI**。

错误预算若目标 99%，10,000个成熟 Run 允许100个不满足，实际150个坏事件，预算耗尽150%，burn rate = (150/10000)/(1-0.99)=1.5。短/长窗口的 burn 结合最小样本量通知，不能把低流量一次失败直接等同持续生产事故。外部未知或权限越权等高风险类别应有单独告警，不等待业务比例恶化。

### 分布与标签

p95 不等于各节点 p95 的平均值。例：节点 A 100个样本都为1秒，节点 B 1个样本为100秒；全局最近秩 p95 是1秒，两个节点 p95 的平均却为50.5秒。需要有可合并的 histogram bucket 或支持合并的分布表示，统一边界和窗口；[Prometheus 官方 Histogram 指南](https://prometheus.io/docs/practices/histograms/) 解释 classic/native histogram 与 summary 的聚合差异。分位数是桶内估算时应说明误差，不冒充精确单样本值。

固定低基数标签 pool、task_type、outcome、provider 等。假设10个 pool、6种 outcome、1000个 tenant、每 histogram 12个 bucket（已经包含 +Inf，再加 count/sum），完全笛卡尔上限 10×6×1000×14=840000 条时间序列，还未乘 instance/其他维度。tenant 不默认作全局指标标签；需要 per-tenant 运维时使用受控 cell/聚合访问路径。run_id、完整 URL、用户和 trace ID 留在权限控制的日志/时间线或 exemplar，不进入无界标签集合。参考 [Prometheus instrumentation](https://prometheus.io/docs/practices/instrumentation/)。

## 4. 从告警走回权威证据

| 症状 | 先查哪一层 | 不能据此直接做什么 |
|---|---|---|
| 受理低延迟，queue age 升高 | ready 队列及容量占用、租户公平、限制 | 单凭 CPU 低就断言无需扩容 |
| claim 停滞、lease expiry 上升 | 事件 seq、Worker 活性、调度/数据库 | 接管前覆盖尚有效 ownership |
| 模型200多、成功交付少 | 用量是否 known、工具/验证/报告/receipt | 把模型响应当成业务完成 |
| unknown operation 增长 | 原意图、Provider identity、回执和对账案件 revision | 自动再次执行外部写入 |
| 监控不可达或 freshness 超界 | exporter、复制滞后、采样与采集链 | 把无观测当健康或把 Run 判失败 |
| orphan resource 增多 | 资源账本与实际 Provider identity、清理义务 | 仅凭资源名称删除实例 |

对账可以修改业务状态，Observer 不应拥有该权限。先读权威 evidence，若改动已停放 Run 则绑定 revision、epoch 和 action，明确授权后执行。即使获得对账批准，也只是恢复途径的受理，真实成功由后续 receipt 和验证决定。与 [能力授权](../10-security/capability-authorization.md)、[灾备与恢复](../12-hands-on/recovery-readiness.md) 相连。

## 5. 源码与实际实验

固定参考源码 [2e970f6](https://github.com/helloimcx/agent-infrastructure-book/tree/2e970f694250cd2139aa17dae6cdbfb14ba196d2)：

- `reference/ops_observer.py` 的 Observer.metrics() 在只读 repeatable-read 内按 cell 查询多个表，报告 gauge；trace() 用 run_id 连接持久事件、用量、命令、Sandbox、对账案件，事件每页200条、其他记录也有限量。该接口是元数据时间线，不是完整分布式 Trace。
- `reference/ops_metrics.py` 的 render() 采用固定状态枚举并补零；未枚举状态不输出（所以若 schema 升级，须额外验证覆盖，不能以静态枚举自动保证完整性）。`agent_oldest_parked_age_seconds` 取当前 parked Run 最近事件到数据库 now 的最大间隔，而非独立记录的首次停放时间。usage token gauge 是已报告用量而非账单。
- `reference/observability_db.py` 与 [对账实验](../12-hands-on/observability-reconciliation.md) 的数据库角色把观测/发现/审批分开。实际 /metrics 无 bearer、loopback 绑定不是可信租户授权，生产仍需认证、网络边界与访问审计。
- `examples/v3_observation.py` 直接读取既有 MeteredStore 或 RemoteStore（两个独立 fixture），只读 SQLite URI，固定 label 枚举、错误 mode/new state 拒绝。独立测试用真实事件构造重复/遗漏的 telemetry list，非真实采集器。

```bash
cd examples
python3 -m unittest -v test_v3_observation test_metered_agent test_remote_agent
cd ..  # 回到仓库根目录
PYTHONPATH=examples:reference python3 -m unittest discover -s reference -p 'test_observability_contract.py' -v
```

本机 Darwin arm64 / Python 3.12.15 的六项新测试输出：

```text
telemetry claims/finished=3/0; authority accepted/claims/succeeded=1/2/1
WAL snapshot old=(running,pending,0), new=(succeeded,known,5)
remote parked/unknown/succeeded=1/1/0; provider rows=0
```

第一个 Run 真实经过旧 lease expiry、另一 Worker claim 和成功事务（结果是合成 fixture，不是独立业务验收），usage 5 独立保留；第二例在读事务中真实提交 WAL 的用量和 Run 完成，下一次读取才看见新版本；第三个独立 RemoteStore 先记录意图而无 Provider 行，接管后真正进入 needs_reconciliation / unknown，不是 failed、不是已交付。账本还验证失败 Run 保留已知5 token、unknown 不等价于报告0、错误 mode/未知状态拒绝。示例用合成 usage 与时钟，无真实模型/token 费用、OTLP、Prometheus、PG/Docker 监控集群或生产延迟数据。

## 6. 练习与发布验收

实现一个新的持久 projection，按 `(run_id,seq)` 原子消费事件，计算成熟 cohort。给定90秒 deadline，插入重复且迟到的 terminal/receipt、未达 deadline 的进行中 Run 和过期未完成 Run。要求重启后输出不重复，迟到成功不篡改按时成功历史，缺少 receipt 的发布任务不算完成；用权威时钟及版本化验收规则建模，不依靠 exporter 获得时间。

再从100个成熟 Run、99%目标、2个超时未知外部操作推导错误预算及是否需要单独对账报警。不要把 synthetic fixture 的健康结果当成真正生产门禁。下一节沿相同业务分母计算容量、单位任务成本及恢复边界。

[下一章：可靠性、容量与单位任务成本](./reliability-cost.md)
