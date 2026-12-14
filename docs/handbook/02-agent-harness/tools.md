# 2.3 Tool System：从工具调用到可追踪的执行

模型输出工具调用，只意味着模型提出了一个动作，并不意味着该动作已经授权、执行或成功。工具系统需要将这几种状态分开。尤其当 Agent 可以执行代码、写文件或调用外部业务时，简单的 name → function 映射远远不够。

## 1. 工具注册与调用身份

工具注册记录应包含 capability_id、schema_version、输入 schema、执行位置、权限范围、风险类型、超时与重试语义。给模型展示的 schema 是描述，不是权限。真实租户、用户、Run 与 Workspace 身份由已认证的 Runtime 注入，不能信任模型自己填写的 tenant_id。

一次逻辑调用使用稳定 operation_id，例如 Run ID 与已持久化 tool call ID 的组合。重复提交相同 operation_id 时，必须核对参数摘要；若参数不同，返回冲突，不执行新的动作。execution_id 则标识执行服务的一次实际执行，不应与 operation_id 混用。

## 2. 调用状态机

模型最终响应确认后，按以下边界推进：

| 状态 | 已知事实 |
|---|---|
| proposed | 模型生成了结构化调用 |
| rejected / waiting_approval | 权限拒绝或等待明确批准 |
| accepted | 权限通过，调用意图已持久化 |
| executing | 下游接受执行，或正在查询确认 |
| completed | 已取得并持久化最终结果 |
| unknown | 无法判断下游是否已产生效果 |

accepted 之后才可以触发外部操作。对非幂等工具，网络超时可能是结果未知而非执行失败。已提交的结果直接返回；无法核对的写操作进入人工核对。参见[持久执行](../03-agent-runtime/durable-execution.md)。

## 3. 多工具并发

假设一轮包含 read_file(A)、read_file(B)、write_file(A)。若全部并行启动，写入可能改变读操作观察的版本。工具并发的安全条件不仅是 CPU 空闲，还包括资源依赖与业务语义。

可以为调用声明资源读写集合和 expected_version。仅当写集合与其他调用读写集合不冲突时才并行；无法确定资源范围时，保守串行。复杂任务可以由外层编排建立依赖图。Pi 在所读版本遇到 sequential 工具时会让整批走串行，提供更简单的取舍，见[Pi Agent core](../../projects/pi.md)。

并行完成事件可能乱序，返回给模型的工具结果需按调用 ID 对应。取消后已启动的调用仍可能完成；不能仅从 Promise 取消或客户端断开推断外部动作停止。

## 4. 审批、重试与结果格式

审批应绑定 operation_id、工具版本、参数摘要、目标、批准者和有效期。参数发生改变时，原审批不能继续使用。恢复 Run 时也需检查权限是否仍有效。

工具错误建议区分 validation_error、permission_denied、execution_error、transient_unavailable、unknown_outcome。编译返回非零退出码是一种已知执行结果，通常应交给模型继续分析；环境创建失败可能需要调度重试；未知写结果则不能按普通错误处理。

```typescript
type ToolOutcome =
  | { status: "completed"; resultRef: string; exitCode?: number }
  | { status: "rejected"; reason: string }
  | { status: "unknown"; operationId: string }
  | { status: "running"; executionId: string; outputCursor: string };
```

真实结果可能包含大文件或大量日志。返回有界文本、退出码、内容摘要和可授权读取的 artifact ID。截断必须显式标记，不能把部分日志伪装成完整结果。

## 5. 一个贯穿案例

模型提出运行测试。工具策略允许在当前 Workspace 执行，Runtime 保存操作意图，Sandbox 返回 execution_id。客户端断开后仍可查询该命令。测试完成并返回失败日志，Harness 将其作为正常结果。之后模型提出创建 PR，策略要求批准，保存待批准对象。用户同意后 Worker 再领取任务，核验参数未变化，执行外部创建请求。

如果创建 PR 成功而 Worker 在保存结果前崩溃，恢复者首先按仓库、分支与稳定操作记录查询对应结果，不能因没有 tool_result 就直接再次创建。

## 6. 实验与实现边界

本书的 [最小 Harness](../12-hands-on/) 验证模型结束、截断和整个批次预校验，不包含真实权限服务与分布式 ledger。生产工具系统需进一步测试重复调用、参数冲突、版本变化、审批过期、取消与完成竞争、超时后的结果核对和跨租户访问。

下一篇：[Agent Runtime](../03-agent-runtime/)。
