# 架构模式库

架构模式应说明适用条件、风险、失败模式与替代方案，而不是给出唯一最佳实践。

| 模式 | 核心决策 | 正文 |
|---|---|---|
| Runtime / Sandbox 分离 | 将不可信代码执行移出可信模型循环 | [设计分析](../handbook/03-agent-runtime/separation.md) |
| Lease + Fencing | 允许 Worker 接管并拒绝旧 Worker 写入 | [Runtime Pool](../handbook/03-agent-runtime/pool.md) |
| Durable Event Log | 记录已发生的动作与可恢复边界 | [Session 恢复](../handbook/03-agent-runtime/session.md) |
| Credential Proxy | 长期密钥不进入执行环境 | [凭证隔离](../handbook/10-security/credentials.md) |
| Branchable Workspace | 共享 base 并保留独立写入层 | [分层文件系统](../handbook/05-execution-environment/workspace.md) |

## 参考架构

[生产级 Cloud Agent](../handbook/06-cloud-agent/reference.md) · [Sandbox 方案比较](../handbook/04-agent-sandbox/comparison.md)

## 第二阶段架构专题

- [Agent Server](../handbook/03-agent-runtime/agent-server.md)
- [Durable Execution](../handbook/03-agent-runtime/durable-execution.md)
- [Sandbox 集群调度](../handbook/04-agent-sandbox/lifecycle.md)
- [Always-on Agent](../handbook/06-cloud-agent/always-on.md)

## 状态与存储

- [状态所有权与分阶段检查点发布](./state-and-checkpoints.md)

- [三种恢复语义：Session、Fiber 与 MicroVM](./recovery-semantics.md)

## 控制面与选型

- [Agent 基础设施控制面：三类资源编排模型](./control-plane-models.md)
