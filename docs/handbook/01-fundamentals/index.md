# 第一篇：基础与演进

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 I 篇；原章节编号、图号、链接和实验入口保留。

本篇建立全书共同的术语、资源模型和分析框架。读者将从一个最小模型循环出发，理解为什么生产 Agent 需要任务控制面、运行时、隔离环境和持久状态。

## 正文

1. [1.1 为什么 Agent 需要一套新的基础设施](./overview.md)
2. [1.2 Harness、Runtime 与 Sandbox 的边界](./boundaries.md)
3. [1.3 Agent 的资源模型与生命周期](./lifecycle.md)
4. [1.4 从本地 Agent 到 Agent-Native Infrastructure](./evolution.md)

V3 导读：先用 R1 的实际测试失败确定问题与验收标准，再用 Run、Attempt、Operation、Execution 等共同词汇描述系统。这里介绍的是逻辑资源和责任；不要将四种拓扑理解为技术升级必经路线。核心机制及可运行示例依次进入 [Harness](../02-agent-harness/) 和 [Runtime](../03-agent-runtime/)，生产性能与多租户安全需要后续独立验证。

[序言](../preface.md) · [下一篇：Agent Harness](../02-agent-harness/)
