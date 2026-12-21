# 第三篇：Agent Runtime

Harness 解决如何决策，Runtime 解决谁来运行决策、何时运行、何时停止及怎样恢复。将一个本地 CLI 包装成 HTTP 服务不等于拥有可靠的多租户 Runtime。本篇以服务化 Coding Agent 为例，给出从接口、调度到持久执行的设计。

## 第二版深化章节

- [3.2 Runtime Pool：多租户调度、租约与接管](./pool.md)
- [3.6 事件流与客户端重连](./event-stream.md)

## 3.1 Agent Server 与持久接受

Agent Server 的边界是任务和资源，而非一条模型请求。POST /runs 接受目标并返回稳定 run_id；GET /runs/:id 查询权威状态；事件接口支持历史追赶和实时订阅；cancel 与 approval 是独立的状态变更操作。请求幂等键需要按租户隔离，并验证同一键对应相同参数。

事务中同时创建 Run 与 outbox 记录，提交后才返回接受成功。投递器允许重复投递；消费者按 Run 状态领取。API 返回 202 不代表正在运行。不要将客户端连接作为运行所有者。详见[Agent Server](./agent-server.md)。

## 3.2 Worker Pool 的含义与实现

Worker 是可驱动一次 Agent activation 的逻辑执行单元。它可能是一条协程、一个进程或一个独立容器。可信 I/O 密集型 Harness 可在同一服务进程并发运行多个 Worker；不可控 CLI 可使用专属进程适配；不可信扩展及用户代码必须位于独立安全边界。

调度器先按租户公平性选择 queued Run，再以原子操作取得 lease。以下为 PostgreSQL 风格的简化领取示例：

```sql
WITH candidate AS (
  SELECT id FROM runs
  WHERE status = 'queued'
  ORDER BY created_at, id
  FOR UPDATE SKIP LOCKED LIMIT 1
)
UPDATE runs r
SET status = 'running', epoch = epoch + 1,
    worker_id = :worker, lease_until = now() + interval '30 seconds'
FROM candidate c WHERE r.id = c.id
RETURNING r.id, r.epoch, r.lease_until;
```

这里只演示互斥领取，不实现租户公平性、过期回收和预算预留。生产必须限制每租户活跃 Run、排队数、模型并发和 Sandbox 占用，避免一个租户阻塞全部工作。续租与状态提交应检查 epoch、worker_id、租约有效期与预期状态；过期回收应通过事务更新或等效条件操作协调，不能先读再无条件写。

Lease 解决“当前谁持有执行权”，Fencing token 解决“过期执行者能否继续写入”。例如 Worker A 暂停，租约过期后 Worker B 取得 epoch=2。A 恢复时 epoch=1 的写入必须被拒绝。但如果 A 已向外部服务发送请求，数据库 fencing 无法撤销它。工具侧仍需自己的授权和幂等边界。

容量可以从 Little 定律估计。每秒接受 5 个 Run，平均从接受到结束为 120 秒，稳态在途约 600 个。假设每个 Run 平均有 20 秒占用模型并发，在相同稳态下模型调用占用约 100 个并发单位（假设每次仅一个在途模型请求）。两者不同，也不代表需要 600 个 OS 进程。实际应按等待比例、峰值、内存及外部配额测量。详见[Runtime Pool](./pool.md)。

## 3.3 运行时与执行面如何分离

将模型循环放在可信 Runtime，工具请求送往 Sandbox，可降低长期模型密钥暴露给用户代码的风险，并让模型与执行环境分别扩缩容。分离后需要明确 Workspace 路径映射、远程命令 ID、日志流游标、取消确认以及 Sandbox ID 的授权范围。

无法拆分的 CLI 可整进程放入 Sandbox，以受控模型代理访问模型。代理必须根据身份限制模型、token 与额度；不能将可调用任何模型的长期 API Key 注入环境。选型关键是能否控制 Harness 和需要兼容的工具语义，而不是简单追求微服务数量。详见[Runtime 与 Sandbox 分离](./separation.md)。

## 3.4 Session、事件流和客户端重连

内部事件应包含 tenant_id、session_id、run_id、seq、type、payload、schema_version、timestamp。seq 的作用域必须明确，保证同一 Run 内可排序及去重；不同 Run 不假设全局因果顺序。持久事件记录模型最终响应、工具意图、工具结果、审批、状态转换。流式 token delta 可按保留策略聚合，不应成为唯一权威状态。

客户端携带最后收到的 seq 重连。服务端需要避免历史查询与订阅之间丢事件，例如先建立有界订阅缓冲，再读取持久历史至水位线，随后消费大于水位线的事件。缓冲溢出则要求重新按游标追赶。SSE 适合单向进展，双向高频交互可采用 WebSocket，控制操作仍需独立授权和去重。消息重复时客户端不应重复创建文件卡片或审批请求。

Session 原始历史、Run 事件和实时传输是三个层次。详见[Session 持久化](./session.md)。

## 3.5 Durable Execution 与外部副作用

最棘手的窗口是外部操作成功而本地结果未提交。对于可查询的工具，先使用稳定 operation_id 查询；下游支持幂等时，以原参数和幂等键重试；无法查询、无法去重的写操作进入 needs_reconciliation。不要将超时直接转换为失败然后盲目重试。

| 故障点 | 恢复策略 |
|---|---|
| 模型响应尚未提交 | 重新推理，接受输出可能变化 |
| 工具 intent 已提交 | 核对下游状态，再执行或接管 |
| result 已提交 | 使用已保存结果 |
| 等待审批 | 恢复等待条件，不擅自批准 |
| 旧 Worker 恢复 | 拒绝过期 epoch 写入 |

持久执行不等于从任意指令恢复。可以使用事件历史重放、显式 checkpoint 或持久工作流来恢复逻辑边界。Cloudflare Fiber 的原 closure 丢失后交给恢复 hook；Temporal 通过确定性控制流重放及 Activity 边界组织执行。二者都不自动提供外部业务恰好一次。详见[Durable Execution](./durable-execution.md)及[恢复语义对比](../../architecture/recovery-semantics.md)。

## 篇末检查：Runtime 的验收 {#_3-6-runtime-的验收}

分别验证重复提交、并发领取、租约过期、旧 Worker 写入、工具成功后进程崩溃、断线后事件追赶、取消与审批竞争。压测时分别记录 queue age、活跃 lease、模型并发、工具并发、内存、event lag 和恢复正确率。先保证正确性再提升吞吐。

本篇 SQL、API 与资源模型为参考设计，不是已部署服务。已有 [Runtime Pool](../../labs/runtime-pool.md) 和[持久执行故障注入](../../labs/durable-recovery.md) 两项本地实验提供限定范围的验证。

[上一篇：Agent Harness](../02-agent-harness/) · [下一篇：Agent Sandbox](../04-agent-sandbox/)
