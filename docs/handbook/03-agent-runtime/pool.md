# Runtime Pool 设计

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

Worker 是可消费任务并驱动 Agent Loop 的逻辑执行单元，不必等于操作系统进程。一个 Node.js 进程可以承载多个 I/O 密集型 Worker；CPU 密集型工具应移至独立执行环境。共享进程中的 Session 不自动具备安全隔离，可信服务代码不得直接运行用户代码。

## 调度模型

任务提交时在事务中写入 Run 和待执行记录；调度器按租户公平性与配额领取。Worker 持有带过期时间的 lease 和单调增长的 fencing token。状态写入必须校验 token，防止旧 Worker 在网络分区恢复后覆盖新 Worker 的结果。

| 资源 | 建议约束 |
|---|---|
| Session | 同一 Session 同时一个写入者 |
| Worker | 可复用、可终止、状态外置 |
| Sandbox | 按租户和 Workspace 绑定，不跨租户复用未清理实例 |
| Model Gateway | 并发配额、超时、用量记录 |

## 资源预算

用 Little 定律估算活跃 Run 数：到达率 5 次/秒、平均任务 120 秒，则稳态约 600 个 Run（示例假设，不是压测数据）。若多数 Run 等待远程 I/O，600 个 Run 不意味着 600 个进程。分别测模型并发、Sandbox 并发、Worker 内存和队列等待时间，不能仅按 CPU 扩容。

## 验证

注入 Worker 超时、重复领取和旧 token 写入，检查只有新持有者能提交状态。参见 [Runtime Pool 实验](../../labs/runtime-pool.md)。生产还需要跨进程原子更新、续租、队列公平性和外部副作用去重。
