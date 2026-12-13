# Session 持久化与故障恢复

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

Session 是跨 Run 的交互历史，Run 是一次任务尝试，Workspace 是执行环境中的文件状态。三者的持久化对象不同；仅保存聊天消息无法恢复一个正在运行的 shell 命令，也无法保证文件和事件一致。

## 推荐事件模型

事件包含 session_id、run_id、seq、type、payload、created_at。关键事件包括 run_started、model_completed、tool_requested、tool_completed、checkpoint_created、run_completed。追加时按 session_id 与 seq 唯一约束。客户端以游标恢复事件流；历史事件不可被后续推理静默覆盖。

## 恢复与副作用

写入 tool_requested 后执行工具，成功后记录 tool_completed。若发生崩溃，恢复者可能只看到请求事件：对于只读工具可以重新执行；对于可幂等写入使用稳定 operation_id 查询结果或重试；对不支持幂等的外部动作，进入人工核对状态，不能宣称 exactly-once。

Checkpoint 应记录最后已提交的 seq、上下文版本、Workspace snapshot ID 和未完成 execution_id。恢复时先校验快照与事件一致性，再决定是否重启运行。对于持续流式模型响应，可按完整轮次保存边界，避免将未完成输出当成有效工具调用。

参考：[Temporal Durable Execution](https://docs.temporal.io/durable-execution) 的持久历史和重放思路。该机制用于启发设计，不意味着任意模型或工具调用可无条件确定性重放。

## 源码案例

[Pi SessionManager](../../projects/pi-session.md) 展示 JSONL 历史树、上下文投影、分支和压缩边界；[Cloudflare Fiber](../../projects/cloudflare-agents.md) 展示持久任务接受与应用恢复 hook。两者均不能替代执行环境状态。见 [恢复语义对比](../../architecture/recovery-semantics.md)。
