# Durable Execution：如何在故障后继续 Agent 工作

> 2026-12-13 · L2 文档对照与参考设计；实验仅验证本地逻辑。

## 区分三种恢复

进程恢复是重启进程；会话恢复是重建模型上下文；任务恢复是从已持久化的动作边界继续。三者不能互相替代。Agent 每轮模型输出包含随机性和外部数据，不应在重放时默认重新调用模型并接受不同的计划。

将已提交模型响应记录为事件，工具执行保存稳定 operation_id、参数哈希、状态和结果。Checkpoint 只加速恢复，不替代事件日志；保留 checkpoint 指向的事件序号和 schema version。

## 典型不确定窗口

| 崩溃位置 | 恢复动作 |
|---|---|
| 记录 intent 前 | 可重新规划，尚未发起执行 |
| intent 已提交、请求未发出或状态未知 | 查询下游 operation_id；按工具策略决定重试 |
| 下游已执行但结果未持久化 | 查询结果或带原幂等键重试 |
| result 已提交 | 直接使用持久结果，禁止重复执行 |

对于不支持幂等或结果查询的写操作，不能保证自动安全恢复。标记 needs_reconciliation，保留审计材料并要求人工核对。Fencing 保护接受该 token 的资源，不会凭空阻止外部服务已收到的请求。

## 两种持久模型的对照

Temporal 保存工作流历史，通过确定性工作流重放恢复控制流；外部工作放入 Activity，失败可能导致 Activity 再执行。Agent 应把模型推理、外部工具与网络请求放在可记录结果的边界，不能把非确定性直接写进需要确定性重放的工作流逻辑。

Cloudflare Agents 的 Fiber 模型使用持久任务记录和显式 checkpoint，恢复函数由开发者编写，不等同于 Temporal 的历史重放。两者都需要业务层处理外部副作用。

## 自研最小设计

持久表 runs、run_events、tool_operations、outbox。工具请求和 outbox 同事务提交；执行器先查询下游，再依据工具的 capability policy 选择重试、恢复或核对。幂等键绑定租户、Run 和逻辑工具调用 ID，而不是 Worker attempt；参数改变必须生成新操作或拒绝冲突。

对于只读查询，重试仍可能返回不同值，因此已提交的结果需要保留。对于支持幂等写入的工具，重试安全性取决于下游去重范围与保留期限。对长命令维护 execution_id、stdout/stderr 游标、退出码；不要在断线后自动重启命令。

## 实验

[持久执行故障注入](../../labs/durable-recovery.md) 模拟下游成功后 Worker 崩溃、参数冲突和不具备幂等能力的工具。它不证明分布式 exactly-once。

资料（访问 2026-12-13）：[Temporal Durable Execution](https://docs.temporal.io/durable-execution)、[Activity Definition](https://docs.temporal.io/activity-definition)、[Cloudflare long-running agents](https://developers.cloudflare.com/agents/concepts/agentic-patterns/long-running-agents/)。

## 版本化源码补充

[Cloudflare Agents Fiber 源码研究](../../projects/cloudflare-agents.md) 在固定 commit 核实 Fiber 基于 Tasks 的单步 Task 适配，不应把文档遗留的旧运行表结构视作当前实现；恢复依赖显式 checkpoint 与业务 hook，而非原 closure 的自动重放。
