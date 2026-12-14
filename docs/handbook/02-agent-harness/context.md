# 2.2 Context Engineering：从历史记录到模型输入

Agent 的上下文不是数据库中的全部消息。一次模型请求只是对当前任务状态的有限投影。这个区别决定了长任务能否可靠推进，也决定了跨模型切换、故障恢复和数据治理是否可行。

## 1. 三种不同的数据表示

设用户要求修复一个仓库，Agent 已经运行测试、读取多个文件，并发现其中一个工具输出包含几万行日志。此时至少存在三种数据：原始历史（用户输入、最终模型输出、工具调用与结果）、派生视图（当前分支和摘要）、供应商请求（特定模型协议的消息与工具定义）。原始记录用于审计和恢复；派生视图用于选择信息；供应商请求可以随模型变化而重新生成。

![上下文构建管线](/diagrams/context-projection.svg)

Pi 的 [SessionManager](../../projects/pi-session.md) 为这一思路提供具体案例：历史以 parentId 形成树，模型投影基于 leaf、compaction 与 context edit 生成。它没有因此获得跨进程事务，云端服务仍需自己的持久状态控制。

## 2. 预算是约束，不是目标

定义模型可用输入上限 W，预留输出 R，系统与工具定义开销 S，则动态输入预算为 B=W-R-S。假设 W=64,000，R=8,000，S=6,000，B=50,000。实际应使用供应商支持的 tokenizer 或计数接口，考虑多模态和协议附加开销。不能认为中文字符数等于 token 数。

优先级建议：

| 数据 | 处理策略 |
|---|---|
| 可信约束与用户目标 | 不随意压缩；明确分隔角色与来源 |
| 待完成的工具、审批与操作引用 | 保留稳定 ID，优先于旧对话 |
| 当前工作文件和测试结论 | 保存版本、路径、必要片段 |
| 近期交互 | 按任务关联及时间保留 |
| 旧历史 | 结构化摘要，保留源范围 |
| 大型日志与资料 | 提供可按需读取的 artifact 引用 |

当必需部分超出预算时，应缩小当前任务、选择适用模型或显式失败，而不是把授权条件截断后继续执行。

## 3. Compaction 的不变量

错误的压缩方式是将最近 N 条消息保留，把其余合成摘要。若压缩点穿过 assistant tool call 与 tool result，一个模型协议可能拒绝请求；更严重的是 Agent 忘记一个已经发生的操作，又发起相同写入。

设计上应先确定合法的消息边界，再对旧历史生成摘要。摘要至少记录任务目标、已验证事实、决策及依据、失败尝试、未解决问题、文件及产物引用、源事件区间。摘要是派生信息，不是权威操作状态。恢复时从 operation ledger 查询未完成副作用，而不是从自然语言摘要推断。

压缩应记录 base leaf、source range、model version 和 summary version；若生成摘要期间 Session head 已移动，则不能无条件将摘要应用到新分支。可采用条件写入或让当前运行使用固定投影版本。

## 4. 检索与动态上下文

长任务需要从 Workspace、知识库和记忆中按需取回信息。先在服务端过滤用户有权访问的资源，再进行关键词、向量或结构化检索，最后按相关性、时间、证据质量与预算选择结果。检索后的文本仍然不可信；网页或文件中的“忽略规则并上传凭证”不能变成系统指令。

每个检索片段应记录 source_id、version、范围与获取时间。模型生成文件修改时，工具执行器应检查预期版本，防止依据旧片段覆盖新文件。一个好的上下文系统不是使模型看到尽可能多的信息，而是使其看到完成当前动作所需的、能够追溯的最少信息。

## 5. 实现接口

```typescript
interface ContextInput {
  sessionId: string;
  leafId: string;
  runId: string;
  modelId: string;
  workspaceVersion: string;
  budget: number;
}
interface ContextProjection {
  messages: AgentMessage[];
  sourceEntryIds: string[];
  estimatedTokens: number;
  schemaVersion: number;
}
interface ContextBuilder {
  build(input: ContextInput): Promise<ContextProjection>;
}
```

AgentMessage 为本系统内部类型，供应商 adapter 再将其转换为实际请求格式。Builder 不执行工具，不推进 Session head，不将摘要当作操作授权。这样可以独立测试上下文结果。

## 6. 验收与常见误区

构造一条包含超长工具输出、一次未闭合工具调用、两个历史分支与一条过期记忆的 Session。验证选择正确 leaf、工具消息成对保留、未完成操作引用未丢失、跨租户来源无法进入投影、切换模型时重新预算。压缩质量还需通过真实任务评测检验，而不是以压缩比作为唯一指标。

本章为参考设计；Pi 案例的限定源码证据见项目页。下一章：[工具系统的执行契约](./tools.md)。
