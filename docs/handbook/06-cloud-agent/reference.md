# 生产级 Cloud Agent 参考架构

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

![参考架构](/diagrams/cloud.svg)

## 组件职责

API Gateway 负责认证和幂等创建任务；Task Service 管理 Run 状态；Scheduler 按配额分配 Runtime；Runtime 驱动 Harness 并通过 Tool Gateway 调用执行服务；Sandbox Manager 独立管理环境生命周期；Event Store 和 Artifact Store 保存进展与成果；客户端通过 SSE 或 WebSocket 按游标订阅。

## 一次任务的完整链路

1. 提交任务，持久化 Run 并入队，立即返回 run_id。
2. Worker 获取 lease，加载 Session 和 Workspace 引用，按需申请 Sandbox。
3. Harness 调用 Model Gateway，记录模型输出；工具调用先落事件再执行。
4. Sandbox 持续输出带序号的事件，Artifact Service 保存文件。客户端断线不影响 Run。
5. 如果需要用户批准，则保存等待状态并释放可释放的 Worker 资源；批准后重新入队。
6. Run 完成后保存结果、释放 lease，并按 Workspace 保留策略回收 Sandbox。

## 最小化实现与升级路线

第一版可以采用单 Agent Server、PostgreSQL 状态表、单独的 Sandbox 服务和对象存储。随着并发增加，将 Worker 池和事件投递独立部署，引入每租户配额、队列公平性、fencing token、故障恢复和可观测性。不要在没有实际吞吐要求前引入复杂多集群编排。

## 验收标准

必须验证断线恢复、Worker 崩溃、Sandbox 超时、用户取消、重复提交、跨租户权限和超额用量。产品架构对比可参考 [Cloudflare Agents runtime](https://developers.cloudflare.com/agents/runtime/)，但本图是自研参考设计，不是该产品的官方架构图。
