# 实验室

[Runtime Pool：Lease 与 Fencing](./runtime-pool.md) 是首个可运行的最小实验。Sandbox 实际部署和性能测量暂未开展。

- [持久执行故障注入](./durable-recovery.md)

- [最小 Harness 教学实验](../handbook/12-hands-on/)：脚本化模型、受控工具、事件与预算测试。

- [持久 Worker 领取与过期接管](./persistent-runtime.md)：SQLite 并发领取、fencing、事件事务回滚。

- [最小 Agent Server](./agent-server.md)：实际本机 HTTP、SSE 游标、SQLite 持久任务、脚本化 Harness。

- [任务审批、取消与终态竞争](./agent-lifecycle.md)：持久审批门禁、取消确认、失败终态及租约清理。

- [模型适配、独立 Worker 与 E2B Smoke](./adapters.md)：HTTP 契约测试及可选真实服务操作。

- [远端执行账本](../handbook/12-hands-on/remote-operations.md)：Run API、独立持久供应商替身、命令状态与故障注入。

- [模型 Profile 与 Usage Ledger](../handbook/12-hands-on/model-usage.md)：HTTP 用量、持久预算与迟到结算。
- [E2B 固定探测 Provider](../handbook/12-hands-on/e2b-provider.md)：本地 supervisor 契约测试与可选真实服务操作。

- [PostgreSQL 与多 Worker 部署](../handbook/12-hands-on/postgres-reference.md)：真实数据库行锁、事务测试及 Compose smoke。

- [统一 Cloud Agent 执行链路](../handbook/12-hands-on/unified-agent.md)：真实 PostgreSQL、模型 HTTP fixture、固定探测、持久 checkpoint 与两个 Worker 的 Compose。
