# 第八篇：能力与协议

Agent 平台需要连接模型、工具、其他 Agent 与用户界面。协议降低集成成本，但互操作性不能代替权限、状态与可靠性设计。本篇从通信边界理解 MCP、A2A、ACP、AG-UI 与 Model Gateway。

## 8.1 按通信对象选择协议

| 边界 | 常见抽象 | 主要职责 |
|---|---|---|
| Agent ↔ 模型 | Model API / adapter | 推理请求、流式响应、工具描述与用量 |
| Agent ↔ 工具 | MCP 或内部工具协议 | 能力发现、调用及结构化结果 |
| Agent ↔ Agent | A2A 或内部任务 API | 委派、消息、任务状态、产物 |
| 编辑器 ↔ Coding Agent | Agent Client Protocol (ACP) | 会话、编辑器交互与 Agent 更新 |
| Agent ↔ 前端 | AG-UI 或内部事件协议 | 运行进展、消息、工具与状态事件 |
| Runtime ↔ Sandbox | 远程执行 API | 环境、命令、文件和输出 |

这里 ACP 专指 Agent Client Protocol；不同项目也使用同一缩写表示其他协议。标准各有版本演进，应明确实际采用的版本、传输方式与可选能力，而不是在接口层混用相同名词。

## 8.2 MCP Gateway：把工具连接变成受控能力

MCP 将 Host 与连接外部 Server 的 Client 分开，提供发现与调用工具等能力。Server 还可提供 resources 和 prompts；这些数据进入模型上下文时仍是外部输入。stdio 常见于本地集成，远程连接可采用 Streamable HTTP。不同规范版本的连接生命周期和授权约定有变化，不应把某个旧版 session 机制硬编码为所有版本的前提。

平台可设置 MCP Gateway，负责登记服务、版本、健康状态与租户授权，向 Harness 暴露过滤后的工具集合。工具发现后记录 schema 与来源版本；调用时再次检查真实资源权限及风险，而不是因为工具曾出现在列表就永久授权。

例如工具 create_pr 接受 repo、branch 和 title。实际用户身份和租户范围由 Gateway 根据已验证凭据确定，repo 必须在授权集合内。模型不能通过更换 tenant_id 或指定任意 token 提升权限。审批需要绑定 schema 版本、调用参数摘要和目标资源。

远程工具返回的 error、超时、取消、长任务句柄和重试语义需标准化。即使某协议扩展支持 task，也不意味着实现自动支持外部写入幂等。MCP 版本参考[2026-07-28 规范发布说明](https://blog.modelcontextprotocol.io/posts/2026-07-28/)及[官方规范](https://modelcontextprotocol.io/specification/)；本文只阐述稳定架构边界，未实现完整协议适配。

## 8.3 Agent-to-Agent 与前端交互

A2A 提供面向 Agent 的发现与任务交互抽象，例如 Agent Card 描述能力与服务入口，任务可以具有状态及产物。委派方应将远端 task ID 与本地 child run 关联，明确输入数据、预算、身份和取消策略。不要把对方 Agent 的任务完成消息直接当作本地验收通过；仍需校验交付物。

ACP 解决编辑器与 Coding Agent 的交互；AG-UI 关注 Agent 与应用界面的事件表示。它们可降低 UI 或 IDE 接入成本，但不会自动提供底层持久事件存储、Workspace 隔离或完整 Run 恢复。平台应先有内部权威事件模型，再由 adapter 映射到外部协议；重连缺失事件能否补齐取决于实现。

参考：[A2A v1.0 规范](https://a2a-protocol.org/v1.0.0/specification/) · [ACP](https://agentclientprotocol.com/) · [AG-UI](https://docs.ag-ui.com/)。不同版本与 SDK 的字段支持需要集成测试。

## 8.4 Model Gateway：模型协议与身份治理

Model Gateway 为不同供应商提供统一的身份、模型选择、预算、路由和观测能力。内部定义清晰的消息、工具调用、用量与 stop reason；适配器负责转化各供应商的请求及响应。所谓 OpenAI-compatible 并不意味着所有流式事件、工具 schema、取消、缓存和计费语义完全一致。

例如 Responses 风格的事件流与 Chat Completions delta 的映射需要维护输出项 ID、tool call ID、参数增量、完成状态和错误。转换器不能在收到部分 JSON 时触发工具，也不能凭空生成供应商未返回的推理或用量字段。若下游不支持某项能力，应明确拒绝或文档化降级。

模型切换或重试需有预算和安全边界。对于尚未提交的推理，可重新发起；对于已产生并执行的工具意图，不能仅因模型请求失败就重放整个 Agent 轮次。网关记录 usage_id、供应商、模型、延迟及请求结果，但不应默认保存未经脱敏的完整提示。

## 8.5 能力版本、发现和兼容性测试

内部能力记录至少包含 capability_id、version、schema_digest、provider、execution_target、required_scope、risk、timeout、idempotency_policy。将 capability manifest 与 Run 绑定：若运行过程中工具 schema 或权限变化，需按策略重新确认，而不是静默用新定义解释旧参数。

集成测试覆盖握手与版本协商、列表与分页、流式分片、超时、错误码、取消、重复请求、权限撤销和连接恢复。长工具输出与产物必须保持可授权的引用。对于协议扩展，必须有显式 feature detection，而不是只根据项目名称推断支持。

本篇目标是建立协议边界，而非宣称实现全部标准。下一篇讨论多个任务和 Agent 如何在这些边界之上协作。

[上一篇：State & Memory](../07-state-and-memory/) · [下一篇：Agent Orchestration](../09-orchestration/)
