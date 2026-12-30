# 第八篇：能力与协议

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 V 篇；原章节编号、图号、链接和实验入口保留。

Agent 平台需要连接模型、工具、其他 Agent 与用户界面。协议降低集成成本，但互操作性不能代替权限、状态与可靠性设计。本篇从通信边界理解 MCP、A2A、ACP、AG-UI 与 Model Gateway。

## V3 阅读路线

- [8.2 能力网关与模型网关](./gateways.md)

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

完整章节见 [8.2 能力网关与模型网关](./gateways.md)：从协议版本、能力绑定到流式工具批次提交。

## 8.3 Agent-to-Agent 与前端交互

A2A 提供面向 Agent 的发现与任务交互抽象，例如 Agent Card 描述能力与服务入口，任务可以具有状态及产物。委派方应将远端 task ID 与本地 child run 关联，明确输入数据、预算、身份和取消策略。不要把对方 Agent 的任务完成消息直接当作本地验收通过；仍需校验交付物。

ACP 解决编辑器与 Coding Agent 的交互；AG-UI 关注 Agent 与应用界面的事件表示。它们可降低 UI 或 IDE 接入成本，但不会自动提供底层持久事件存储、Workspace 隔离或完整 Run 恢复。平台应先有内部权威事件模型，再由 adapter 映射到外部协议；重连缺失事件能否补齐取决于实现。

参考：[A2A v1.0 规范](https://a2a-protocol.org/v1.0.0/specification/) · [ACP](https://agentclientprotocol.com/) · [AG-UI](https://docs.ag-ui.com/)。不同版本与 SDK 的字段支持需要集成测试。

## 8.4 Model Gateway：模型协议与身份治理

内部契约、真实流式断连实验和用量边界见 [能力与模型网关](./gateways.md)。

## 8.5 能力版本、发现和兼容性测试

能力清单版本与执行时授权不同，具体方法及测试边界见 [能力与模型网关](./gateways.md) 和 [安全篇](../10-security/)。

本篇目标是建立协议边界，而非宣称实现全部标准。下一篇讨论多个任务和 Agent 如何在这些边界之上协作。

[上一篇：State & Memory](../07-state-and-memory/) · [下一篇：Agent Orchestration](../09-orchestration/)
