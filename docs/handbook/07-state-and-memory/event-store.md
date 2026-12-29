# 7.2 Event Store、Checkpoint 与一致性投影

> V3 正文：L1 跨存储恢复协议推导；L3 固定 RuntimeStore 源码；L4 两个独立 SQLite 文件实际提交、回滚和重放。延续 [事件流](../03-agent-runtime/event-stream.md)，本章研究的是有状态消费者，而非再讲一次传输协议。

R1 已经完成修复。手机显示的任务列表仍写着 running，服务器记录 succeeded，而后台整理 Agent 又根据客户端记录提取了一条「测试还未完成」的记忆。谁说了算？如果通知丢失，后台重新连接时还会不会误发一次 PR？

前两篇解决了 Run、操作与 Workspace 的权威身份。本章从**可重建视图**的角度解决三个问题：哪些记录代表事实，如何在进程或投影失败后重建，何时多个存储中的恢复点可以组合成一个有效的 checkpoint。

## 1. 状态机事实不是命令，也不是日志行

| 记录 | 权威含义 | 不能据此推断 |
|---|---|---|
| cancel_requested | 请求取消已接受 | 外部操作已经停止或回滚 |
| tool_intent_committed | 操作身份和参数已经持久化 | 调用已抵达外部服务 |
| provider receipt | 特定操作的结果证据 | 当前 Workspace head 已导入结果 |
| run_succeeded | Run 状态已提交 | 后台索引和所有客户端均已更新 |

普通日志可能因缓冲丢失、采样、轮转而不完整，事件日志则必须明确承诺保留的事实。若系统使用纯 event sourcing，当前状态是日志的确定性 fold；若采用状态表加领域事件，只要求事件足以重建约定的视图，不保证能重建整个 Run 对象的所有内部字段。二者都需要定义事务提交点，不能把“先 update、后 publish”未经持久化的通知当作完整日志。

最小 envelope 包含 scope/aggregate_id、seq、kind、schema_version、payload、observed_at、attempt_epoch，跨操作还可有 causation_id 与 operation_id。唯一键通常为 (scope, aggregate_id, seq)，同一 seq 不应在重试中绑定到不同 payload；不同 Run 的 seq 不具备全局顺序。对两个 Run 的因果追踪要记录产生关系（如 parent/child 的关联事件）或采用明确的全局日志偏移，不应拿 wall clock 直接充当因果时钟。

## 2. 选择权威写入点

固定 [persistent_runtime.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 的 RuntimeStore 用 SQLite BEGIN IMMEDIATE 串行化写入。finish 首先检查 state、worker、epoch 与 expiry；修改 runs.state 后，_event 在同一事务增加 seq，并插入 events 行。若 INSERT 失败，两种变化一起撤销。并非先把状态成功告知客户端再写事件。

设 R1 的权威记录为：

```text
runs:   (R1, succeeded, epoch=1, seq=3)
events: (R1,1,queued,0), (R1,2,claimed,1), (R1,3,succeeded,1)
```

这三个事件足以恢复任务列表中的状态与最后 seq，但不能恢复 lease.expiry（renew 未写相应事件），也无法恢复 Workspace 文件。因此这里准确称为状态表 + 领域事件，不能宣称已经具备完整 event sourcing。领域事件中不必重复写入大对象，将 immutable manifest ref、digest 与操作身份关联即可。高频 token delta 是否作为持久事件，应由重连粒度、成本与保留策略决定。

如果把事件送另一套 broker，应先持久化可以重放的 outbox。事务只保证本数据库内的事实；消息发送、外部 PR 发布或对象存储写入不随其事务回滚，仍遵从[持久执行](../03-agent-runtime/durable-execution.md)。

## 3. 水位与派生表是同一个事务问题

![投影写入失败与游标的原子恢复](/diagrams/v3-projection-commit.svg)

图 7-1：权威 Run 已到 seq=3，消费者在 seq=2 更新派生行后发生故障；事务将状态和水位一起回退，第二进程可从 1 继续。[查看原图](/diagrams/v3-projection-commit.svg)。

假如投影器先更新 state 再写 cursor，故障后可能重复累加；先移动 cursor 再更新 state，则可能永久跳过事实。令 P(k) 为前 k 条事件的确定性 fold，C 为已提交游标，要求每次可见提交后 **projection=P(C)**。对于每聚合稠密序列：

- seq ≤ C：在已经验证不可变事件来源的前提下忽略重复。
- seq > C+1：停止，向权威日志补缺，不能直接把水位移到“最新消息”。
- seq = C+1：在事务内应用事件并提交游标 C+1。

形式上由归纳法：初态 P(0)、C=0；一个合法的新事件 e(k+1) 使两者原子变为 fold(P(k), e(k+1)) 和 k+1；故障滚回前一步。该论证依赖确定性 handler 和稠密序列，不适合直接处理模型随机摘要或稀疏全局过滤流。若使用 broker partition offset，水位以 partition 为单位；未授权或不相关的记录也须有明确 advance 规则。并行消费不能只取所有完成位置中的最大值。

新增 `examples/v3_projections.py` 中 RunProjection 使用独立 SQLite 文件模拟派生存储。get 返回 (cursor,state)，apply 只消费可信 RuntimeStore 的 seq/kind/epoch 三元组，状态和游标在同一行事务提交。真实测试：

```bash
python3 -m unittest discover -s examples -p test_v3_projections.py -v
python3 -m unittest discover -s examples -p test_persistent_runtime.py -v
```

Darwin arm64/Python 3.12.15：权威库先生成 1 queued、2 claimed、3 succeeded；投影到 (1,queued)，注入更新后、commit 前异常，实际 read 仍为 (1,queued)。另开连接，从 1 拉取 2、3，最终 (3,succeeded)；重复3不改变结果。直接收到 2 时，空投影仍为 (0,None)。既有 RuntimeStore 的失败触发器也实际验证 finish 状态与 event 回滚。此处 handler 只支持三类状态及其他事件保留状态，可信输入是假设；不是多租户 event broker、包含外部效果的恢复器或完整 UI。跨进程真实 SSE 的游标语义另见[事件流与重连](../03-agent-runtime/event-stream.md)。

## 4. 重建、快照和投影版本

设 view v1 只累计 Run 次数，v2 希望按终态与失败原因统计。不能在旧表里先增加一列并假定它有正确历史值。若保留原始事件，建立 view_v2 独立游标，从起点 backfill 到某个确认水位，然后继续消费直到接近实时；切换读指针时应同时暴露投影 schema、水位和延迟。保留旧视图一段时间作为回滚选择。若日志已截断，需要从同一版本可验证的状态快照重建，再从 snapshot.seq+1 继续，而不是遇到缺口后直接 seek 到最新。

一个非生产的容量例子：1000 万事件 × 400 B = 4 GB 原始净载荷（不含索引、WAL、复制与行开销）。假设实测重放能力为 2 万事件/s，新流入 5000/s，重建时积压的净消耗率为 1.5 万/s，最理想追平约 667s；当重放能力 ≤ 流入率，积压不能下降。实际要测读写 I/O、事务批量和在线请求受影响情况。用 checkpoint 限制冷启动长度，而不是退掉权威历史却仍承诺任意时间重放。

## 5. 多组件 checkpoint 不是按时间挑最近值

若 event42 表示固定输入 Workspace v7 的测试通过，但最近可用的执行环境 snapshot 对应 v6，把二者拼在一个恢复 manifest 会产生虚假证据。

```text
checkpoint CP42 = {
  run: R1, event_cursor: 42,
  session: {leaf: a9, revision: 12},
  workspace: {version: 7, manifest: sha256:...},
  op: {test_id: O4, input_version: 7, result_ref: ...},
  snapshot: {optional_id: ...}
}
```

可发布条件不是每项存在即可，而是相互引用验证通过、必要对象已经可读、测试输入版本与 Workspace 一致、所有未决操作在本地账本中可查。若恢复时发现 v7 对象缺失，不能把 v6 冒充 v7；需要恢复依赖、回到可用 checkpoint 或重新执行且重新验证。对应真实报告导入的版本 CAS 见 [Workspace 版本](../05-execution-environment/workspace-versions.md)，而 [快照发布实验](../04-agent-sandbox/snapshots.md) 验证 manifest 存在但 blob 缺失不能成功恢复。

## 6. 练习与边界

1. 将投影的 cursor 改成独立提交，再注入状态写入失败。说明为什么丢掉的事件无法通过正常增量路径重建；修复并复演。
2. 为 RunProjection 添加 schema v2 的 claimed 次数统计，测试重复、gap、失败重放后累计值相同，且与按权威日志计算的值一致。
3. 假设 event1–30 已不可读取，旧 cursor=12。设计 snapshot 验证及恢复接口，拒绝比 12 更旧且无迁移证据的 snapshot。
4. 若一个 Run 有独立操作账本、Workspace 和外部执行身份，哪些字节/事实无需写入 Run 事件却必须出现在恢复 manifest 中？

对日志的 schema 演进用 upcaster 读取旧事实，不能覆盖原始证据来伪造历史；数据删除则须结合保留约束，不能承诺所有事件永远不可删除。下一章将把同样的权威/派生区分用于长期记忆，但检索索引允许缺失候选，不能把其水位当作权威授权。
