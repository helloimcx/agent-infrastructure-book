# 7.2 Event Store、Checkpoint 与一致性投影

Agent 的状态可能散落在模型消息、数据库、远端进程、文件和索引中。恢复机制首先要解决权威来源，再解决如何重建视图。Event sourcing、snapshot 和向量记忆不是同一机制。

## 1. 命令与事实

命令描述希望发生的变化，例如 cancel_run；事件记录已经确认的事实，例如 cancellation_requested。cancel_requested 并不等于 canceled。对于写工具，tool_requested 只表示意图已接受，tool_completed 才表示结果已确认且提交。未知结果应保留为 unknown，不伪造失败事件。

最小事件字段为 event_id、aggregate_id、seq、kind、schema_version、payload、attempt_epoch、timestamp。seq 的范围由聚合决定，本书通常使用 Run 内连续序号。不同 Run 之间不能仅依据 seq 排出全局因果顺序。

## 2. 状态表与事件事务

可以选择纯 event sourcing，也可以将当前状态表与领域事件同事务更新。后者便于高频查询 Run 与调度，并保留审计及重连记录。示意：

```sql
BEGIN;
-- lock and verify current owner, epoch, lease and expected state
UPDATE runs SET status = 'succeeded', seq = seq + 1
WHERE id = :run_id AND epoch = :epoch;
-- require exactly one updated row; otherwise rollback
INSERT INTO run_events(run_id, seq, kind)
VALUES (:run_id, :new_seq, 'succeeded');
COMMIT;
```

省略的校验必须在同一事务、同一权威行锁或等价原子条件下完成，示例不能直接作为完整生产 SQL。事件发送至前端或消息队列发生在提交后。通知失败不会改变已经提交的事实。

## 3. 投影与水位

Projector 从已提交事件构造查询视图，例如用户任务列表、进展统计、Session 当前上下文。每个投影记录 schema version 与已处理水位。若消费者崩溃，重新从水位处理；写入投影和推进水位需要原子性或幂等条件。模型摘要属于派生投影，不是原始记录的替代品。

实时界面可以读取权威状态后按 cursor 拉取新事件。若投影落后，应暴露其水位和延迟；权限、配额、外部副作用判断不应依赖可能滞后的向量或搜索索引。

## 4. Checkpoint 的组合

Run checkpoint 关联已提交事件位置、Session leaf、Workspace version 和未完成操作账本。若使用机器快照，还要记录 snapshot ID 与远端发布状态。一个完整的 checkpoint manifest 只有在所有必要依赖均可用且校验一致时才能发布。

![状态与派生视图](/diagrams/event-projection.svg)

例如事件 42 记录测试完成，Workspace 已提交 v7，但 manifest 仍指向 v6。恢复者不能直接将事件 42 与 v6 组合成“测试已通过”。必须核对测试对应版本，找到匹配的恢复边界，必要时重新验证。

## 5. Schema 演进与治理

事件 schema 应有明确版本和升级策略。旧事件可以由 upcaster 转换为新版内部表示，但不要覆盖原始事实。压缩、归档与删除需要区分技术保留和数据治理要求；无法无限期保存的事件应定义 snapshot 与重建边界。涉及个人数据删除时，同时处理派生索引、摘要和适用备份策略。

## 6. 验收

使用[持久 Worker 实验](../../labs/persistent-runtime.md)观察状态与事件同事务提交；在[Agent Server 实验](../../labs/agent-server.md)中通过 SSE cursor 验证已提交事件可追赶。进一步测试重复消费、投影失败、事件升级、Workspace 版本不匹配以及保留期超出。现有实验不证明跨存储原子性或分布式事件总线可靠性。

延伸：[事件流与重连](../03-agent-runtime/event-stream.md) · [状态所有权](../../architecture/state-and-checkpoints.md)。
