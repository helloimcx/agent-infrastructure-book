# 第七篇：State & Memory

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 II 与 V 篇；原章节编号、图号、链接和实验入口保留。

Agent 的状态不是一个大 JSON，也不只是向量数据库中的记忆。本篇区分权威事实、可派生上下文、长期知识与执行环境状态。只有分清各类数据的职责，才能在恢复、个性化与隐私之间建立合理边界。

## V3 阅读路线

- [7.2 Event Store 与 Checkpoint](./event-store.md)
- [7.3 长期记忆流水线](./memory-pipeline.md)
- [7.7 Agent 记忆：从会话笔记到 Dreaming](./agent-memory.md)

## 7.1 四种状态与权威来源

| 数据类别 | 权威存储 | 主要用途 |
|---|---|---|
| Session 历史 | 追加事件或历史树 | 交互、分支和模型上下文重建 |
| Run 与操作账本 | 事务数据库 | 调度、审批、幂等与恢复 |
| Workspace 与产物 | 版本化文件或对象存储 | 可复现环境、文件交付 |
| 长期记忆与知识索引 | 带来源的记录及派生索引 | 跨任务检索、个性化 |

Run 的权威状态不能由向量相似度查询决定。模型总结“上一次测试通过”也不是测试成功的事实；真实结果应来自 operation ledger 中关联的退出码与日志。长期记忆可以帮助决策，但不能代替实时权限或资源状态。

## 导读：Event Store 与 Session 投影 {#_7-2-event-store-与-session-投影}

完整章节见 [7.2 Event Store 与 Checkpoint](./event-store.md)。

## 导读：长期记忆的写入与检索 {#_7-3-长期记忆的写入与检索}

完整章节见 [7.3 长期记忆流水线](./memory-pipeline.md)。

## 7.4 数据架构与异步索引

权威记录、outbox、异步索引和删除策略见 [7.3 长期记忆流水线](./memory-pipeline.md)。

## 7.5 删除、隐私与冲突

先了解 [记忆版本与删除期限](./memory-pipeline.md)，再阅读 [Agent 记忆与 Dreaming](./agent-memory.md) 的维护策略。

## 7.6 记忆质量与任务恢复评测

测试检索应覆盖准确事实、过期事实、冲突信息、不同租户的同名项目、无相关资料以及恶意文档指令。指标包括召回率、引用准确率、过期信息使用率、跨租户泄漏、检索延迟与最终任务质量。不要仅以向量相似度作为成功标准。

恢复测试则检查历史 seq、Workspace 版本与操作账本是否一致。只有任务记录和执行状态能确认何处继续；记忆只提供决策辅助。

本篇数据模型为 L1 参考设计，未提供特定向量数据库的性能结论。相关：[Session 持久化](../03-agent-runtime/session.md) · [状态所有权](../../architecture/state-and-checkpoints.md)。

[上一篇：Cloud Agent](../06-cloud-agent/) · [下一篇：能力与协议](../08-capabilities-and-protocols/)
