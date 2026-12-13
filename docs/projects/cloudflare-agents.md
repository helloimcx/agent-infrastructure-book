# Cloudflare Agents：Durable Object 与 Fiber 持久任务

> 2026-12-13 · L3（Fiber 与 Tasks 的适配层）；固定 [85b53f1340d2](https://github.com/cloudflare/agents/commit/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45)。未部署 Cloudflare Worker 或运行上游测试。

## 1. 持久身份与计算激活

Cloudflare Agents 使用 Durable Object 承载 Agent 身份与状态。一个持久对象可以被请求、连接、alarm 等重新激活，不意味着每个 Agent 有独立常驻 OS 进程。对象内的内存与正在进行的 HTTP/LLM 请求在 eviction 时不能保证保留。Agent 状态、任务和独立容器环境应分别建模。

官方 [Durable Execution 文档](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/docs/agents/durable-execution.md) 区分 keepAlive（降低闲置 eviction 风险）、Fiber（保存任务恢复边界）和 Workflows（独立的多步骤工作流）。keepAlive 不等于永不故障，更不等于持久执行。

## 2. 版本变化：Fiber 已建立在 Tasks 上

本次读取 [fiber-runs.ts](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts) 顶部说明与实际实现。该固定 commit 将 Fiber 实现为单步 Task run：普通与 managed Fiber 分别使用 __cf_fiber / __cf_managed_fiber 定义；存储、唤醒及重试由 Tasks 管理，另提供旧 Fiber 记录的迁移入口。

同 commit 的 durable-execution 文档仍包含旧 cf_agents_runs 表的示意流程。这里明确以源码适配层为准，不将旧表结构作为当前实现结论。底层 Tasks 的 storage schema 与 claim 协议仍需单独研究。

![Cloudflare Fiber 生命周期](/diagrams/cloudflare-fiber.svg)

## 3. Closure 与 checkpoint 的边界

[createFiberTaskDefinition / runBody / recover](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts#L123-L265) 根据 step.local 是否存在选择执行路径：

- 原始执行：local 保存调用者 closure 与 AsyncLocalStorage 上下文。runBody 通过 step.checkpoint.set 写入可序列化 snapshot；ctx.stash 调用这一写入路径。
- 恢复执行：没有原始 closure，recover 从 checkpoint 读取 snapshot，构造 FiberRecoveryContext，包含 id、name、createdAt、恢复原因；managed fiber 还包含 idempotencyKey、metadata 与 interrupted 状态。

因此，恢复不是从任意 JavaScript 指令继续，也不是自动重放整个 closure。业务需通过 snapshot、任务名称和 metadata 决定补偿或继续。模型推理的临时流式状态也不会因 stash 自动保存。

## 4. runFiber 与 startFiber

[源码 L447–556](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts#L447-L556)：

| 维度 | runFiber | startFiber |
|---|---|---|
| Task 定义 | __cf_fiber | __cf_managed_fiber |
| 保留 | retain:false，终态清理 | 保留 managed 记录用于检查 |
| 返回值 | closure 执行结果 | durable acceptance receipt |
| 重复接受 | 每次生成 runId | 可按 fiberId 或 idempotencyKey 关联既有 run |
| 运行方式 | 调用等待结果 | 可快速接受，或选择 waitForCompletion |

startFiber 首先检查已有 ID / key；竞争接受由 Tasks.run 处理，未获接受者 join 原 run。用户 key 增加 fiber: 命名空间前缀。waitForCompletion 可以等待记录终态，但 cancellation 仍为协作式；不能认为所有忽略 signal 的副作用都立即停止。

接受幂等性只去重任务创建，并不让任意外部 API 恰好执行一次。若发送消息后尚未 stash 就失去激活，恢复逻辑仍需按业务 operation ID 查询或核对。

## 5. Recovery、park 与显式解决

recover 在运行 hook 前记录 recovery crash 计数并 await host.sync，使该计数跨可能的重启保留。managed fiber 在已有恢复崩溃计数时会尝试应用已保存 resolution，或 park 为 interrupted；普通 fiber 有有限的 recovery crash 预算（部分 host 自行管理）。这不是无条件重试直到成功。

[resolveFiber L633–680](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts#L633-L680) 允许正在恢复的 hook 写入 snapshot 和 resolution，调用 sync 后再继续。外部调用则仅能解决已 park 的 managed fiber，且不能再次把它解决成 interrupted。cancelFiber 委派 tasks.cancel，不保证外部操作已撤回。

## 6. 与自建 Runtime Pool 的比较

Durable Object 提供可寻址状态与激活边界，使应用不必自己从零实现所有激活路由。Fiber 给出任务接受、检查点与应用恢复 hook 的抽象；底层 Tasks 则值得继续研究任务 claim、wake、settlement、sub-agent alarm 路由。

如果部署在通用 Kubernetes/数据库环境，自建 Runtime Pool 仍需要自行实现持久任务表、租约、fencing、队列和重启后的恢复调度。不能把一个 Durable Object 等价为一个 Kubernetes Pod。

## 7. 待验证与引用

- [Fiber 实现](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts)
- [Durable Execution 文档](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/docs/agents/durable-execution.md)
- [Agent Runtime 官方文档](https://developers.cloudflare.com/agents/runtime/)

下一步固定同版本运行 eviction、重复 startFiber、stash 后恢复、hook 崩溃、cancel 后外部操作继续的测试，并追踪 Tasks 底层表和 wake/claim 实现。本研究不提供实际部署或性能结论。

关联：[Always-on Agent](../handbook/06-cloud-agent/always-on.md)、[Durable Execution](../handbook/03-agent-runtime/durable-execution.md)、[恢复语义对比](../architecture/recovery-semantics.md)。
