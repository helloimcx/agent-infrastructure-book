# Always-on Agent：常驻身份与按需执行

> 2026-12-13 · L2 官方文档对照；自研架构为建议。

## Always-on 不必 Always-running

长生命周期 Agent 经常等待用户确认、CI 完成、定时任务或外部消息。让每个 Agent 维持独立进程会将闲置成本与身份数量绑定。更合理的模型是持久身份 + 可寻址状态 + 唤醒事件 + 短生命周期计算。

三个实现选项：

| 模式 | 状态位置 | 适用 |
|---|---|---|
| 专属进程 / VM | 进程内与外部存储 | 强兼容性、长期交互程序 |
| 共享 Runtime Pool | 数据库及事件日志 | 自研多租户平台 |
| Durable Actor | 每身份持久对象 | 事件驱动、长期交互与低空闲计算 |

它们不是互斥的：Actor 可以发起独立 Sandbox，Runtime Pool 也可以采用每 Session 单写者语义。不能从逻辑对象数量推断物理进程数量。

## Cloudflare Agents 案例

官方文档描述 Durable Object 身份、持久 SQLite 状态及按事件唤醒。HTTP、WebSocket、RPC 和定时事件可触发处理；空闲时内存不保证保留。短任务使用保活机制；可恢复任务使用 Fiber checkpoint，重型多步骤任务可交给 Workflows。Fiber 恢复逻辑由应用定义，不能假设外部调用自动去重。

官方 Sandbox 文档展示 Agent 与容器关联，并提示容器停止后的文件保留需要快照等机制。这说明 Agent 身份、运行激活与执行环境不应当作同一个生命周期。

## 自研持久 Agent 事件路径

1. 外部 webhook 进入 gateway，鉴权并按 event_id 去重。
2. 事务写入 Agent inbox，调度激活；同身份任务按并发规则处理。
3. Worker 加载持久上下文，判断是否立即执行或等待。
4. 长耗时操作提交给远程执行系统，保存 job_id 和恢复条件。
5. 释放 Worker，等待回调、定时检查或用户审批。
6. 收到事件重新激活，校验关联 job_id 和当前状态后继续。

调度器持久化 next_wake_at，不依赖进程内 setTimeout。定时任务要定义漏跑补偿、重复触发去重、时区和过期策略。审批要绑定具体工具参数和有效期。

## 成本与风险

设 10,000 个身份，平均 1% 同时活跃，则活跃计算需求约对应 100 个身份（理想化假设，未计峰值和基础服务）。按需运行仍有数据库、事件、模型、存储、Sandbox 和网络成本。不要把空闲 CPU 为零等同于总体免费。

验证应覆盖跨天等待、重复 webhook、时钟偏差、进程升级、身份删除时的任务取消及存储保留策略。

资料：[Cloudflare runtime](https://developers.cloudflare.com/agents/runtime/)、[long-running agents](https://developers.cloudflare.com/agents/concepts/agentic-patterns/long-running-agents/)、[Sandbox](https://developers.cloudflare.com/agents/tools/sandbox/)（访问 2026-12-13）。
