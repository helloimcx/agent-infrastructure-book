# 3.4 Session 持久化：历史树、单写者与恢复边界

> V3 正文 · L1 分支与恢复契约；L3 固定版本 Pi SessionManager 及本书 SQLite 事务实现；L4 两个真实 SQLite 连接竞争 Session head 的实验。示例中的 Workspace 版本只是引用标签，不是文件快照。

R1 已持久接受，Worker 读取失败的加法测试并准备修改。用户不满意原来方案，回到读取文件的那一步，要求尝试另一种补丁。此时原先的模型请求可能还在网络中。它晚几秒返回后，能否把旧方案写进新分支？

传统聊天应用经常把一串 message 存成列表，以最后一条消息代表状态。只要支持分支、多端接续或跨 Worker 恢复，这种结构就不够：**记录在哪个时间追加，与记录属于哪一条历史，是两件事。**

## 1. 四类身份是四个不同的聚合

| 对象 | 权威记录 | 生命周期 |
|---|---|---|
| Session S1 | 不可变历史 entry、当前 head 与 revision | 多次交互 |
| Run R1 | 用户目标、状态、预算与领域事件 | 一次逻辑任务 |
| Attempt A1 | 当前 Worker、epoch、expiry | 一次领取到交还或失效 |
| Workspace W1 | 文件树的权威版本与产物 | 可以比 Session 分支或 Run 更长 |

Run 不是一次 Attempt。用户从另一设备提交新的目标可能是 R2，它仍属于 S1；R1 在故障重试时保持自己的 run_id，但 Attempt 变更。先理解这四个对象，才能决定什么需要恢复、什么可以重建。

某个 Run 开始时应绑定具体 Session head/revision 与 Workspace 版本；长期历史绝不能被某个 Worker 的内存列表覆盖。若允许同一 Session 的多个独立 Run 同时修改历史，平台必须定义合并、串行或分支规则。

## 2. 为什么一维 append log 中还需要 parent

考虑下面的实际记录：

| append 顺序 | entry_id | parent_id | Workspace 引用 |
|---:|---|---|---|
| 1 | u1 | null | w1 |
| 2 | a1 | u1 | w1 |
| 3 | u2 | a1 | w2 |
| 4 | u3 | a1 | w3 |

u2 与 u3 是两个不同尝试。按 append 顺序向模型发送四条消息，会混淆两个方案。沿 parent 从指定 leaf u3 回溯，则模型历史为 u1、a1、u3；u2 仍然可审计。

![图 3-2：相同 append log 中两条独立分支与 head revision](/diagrams/v3-session-head.svg)

图 3-2：从 u2 回退到 a1 再形成 u3，不删除旧 entry。head 值重复时 revision 仍单调变化，旧观察无法提交。[查看原图](/diagrams/v3-session-head.svg)。

历史树中的节点可存放消息、模型变更、工具交互、摘要、标记等。模型适配器真正接收到的内容还必须遵守 [Context Engineering](../02-agent-harness/context.md) 的完整工具批次约束。树的路径只是原始历史，不一定是可直接发送的模型请求。

用关系数据库表示这棵树，至少需要以下数据：

```text
history_entries(session, id, parent, body, workspace_version)
history_heads(session, head, revision)
```

主键 (session, id)，父引用必须同 Session；新 entry 指向已存在且不能被后续改写的 parent。已知叶子路径长度为 d，朴素回溯需 O(d) 次查询；可以使用递归查询减少来回次数，或者缓存经验证的路径。缓存和版本不应使旧 head 的投影被误认为当前投影。

## 3. 只比较 expected_head 仍然会失败

两个 Worker 在 a1 处构造模型请求。如果采用「先读取 head，再无条件 UPDATE」的写法，两者可能都认为自己的输出应成为当前 head，后写者覆盖先写者的决定。最简单的改善是 Compare-and-Swap。

然而只做 head=a1 的条件检查还有 ABA 问题：

```text
t1: head=a1, revision=1       Worker A 读取
t2: head=u2, revision=2       Worker B 提交
t3: head=a1, revision=3       用户回退
t4: Worker A 尝试提交基于 revision=1 的旧输出
```

t4 时 head 又是 a1，但在此期间用户已经做过新的决定，旧模型响应不应自动被接受。head 和 revision 必须一起参与提交。revision 记录控制面状态的变更次数，不能用 append 数量替代：回退不插入新 entry，但应增加 revision。

本书 `examples/v3_session_history.py` 复用 [RuntimeStore.transaction](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 的 SQLite BEGIN IMMEDIATE 事务。核心更新为：

```sql
UPDATE history_heads
SET head=?, revision=revision+1
WHERE session=? AND revision=? AND head=?
```

若未修改恰好一行，拒绝本次更新。插入 entry 与推进 head 在同一事务；如果发生冲突，不能遗留一条本应失败却被误认为已接受的历史 entry。这是本地实例的单写者契约，不代表分布式租约已经集成。

生产环境除了 expected revision，还必须检查当前写者的授权和有效 fencing token；如果 Session 与 Run 存在同一权威数据库，可在同一事务加锁检查。若分别位于不同服务，需要明确协调协议，不能只在 HTTP 调用前读一次 lease 就认定随后写入安全。另一条路线是一个 Session 固定由一个逻辑 Actor 串行接受消息，但 Actor 的故障接管仍需权威所有权。不能把「进程内 mutex」直接当作多进程的单写者。

### 3.1 串行、分支和合并的取舍

- 串行推进 head：读者看到一条确定的历史，状态简单；必须处理队列和长任务阻塞。
- 每个 Run 建立独立分支：允许并发推理；发布结果时需要显式选择分支，不能自动覆盖共享 Workspace。
- 并行生成再合并：适合可合并的独立信息，必须定义冲突与授权，不等于任意工具作用都可合并。

分支和撤销不是同义词。回到 a1 不会回滚已经发生的 PR 发布、邮件发送或外部文件修改。若历史 entry 引用 w1，实际执行环境仍是 w2，系统必须准备 w1 或明确告知当前分支不能直接执行；不能由字符串标签声称 Workspace 已恢复。

## 4. 实验：同一 SQLite 事务内的分支与竞争

在根目录运行：

```bash
python examples/v3_session_history.py
python -m unittest discover -s examples -p test_v3_session_history.py -v
```

Python 3.12.15 实际输出：

```json
{
  "stale_rejected": true,
  "head": ["u3", 4, "w3"],
  "old_branch": ["u1", "a1", "u2"],
  "new_branch": ["u1", "a1", "u3"]
}
```

前两次 append 将 revision 增加到 2，checkout 回到 a1 将 revision 增加为 3。旧模型携带 (a1,1) 被拒绝；新 append 才产生 (u3,4)。四项单测还启动两个独立 SQLite 连接、同时竞争同一旧 revision：恰好一项成功、另一项冲突、总 entry 数为二（root 加赢家）。另测试 cross-session checkout 拒绝和 ABA 后无失败 entry。

这是关系数据库中可重复验证的控制面性质。它没有运行真实 LLM、恢复真实 Workspace 或验证 Session 与远程 Run lease 原子绑定。示例仅支持新增节点与 checkout，不支持删除或任意重接 parent。生产需加入数据治理、身份和资源权限及磁盘故障处理。

## 5. Checkpoint：恢复什么，不恢复什么

可靠恢复要读取一组互相关联的引用，而非把「聊天最后一条」当作检查点。建议持久 manifest 包含：

```text
checkpoint:
  run_id, last_committed_run_seq
  session_id, leaf, revision
  workspace_id, workspace_version
  committed_model_response_id
  unresolved_operation_ids
  optional_execution_id, optional_snapshot_id
```

例如 epoch=2 的接管者读到最后已提交 Run event=42、Session leaf=a1、w1；工具结果还未确认，外部 Workspace 可能已经发布 w2。恢复之前要先确认本次操作是否实际发生，不能仅从 leaf=a1 推断可以重发。若已持久化的测试结果对应 w2，而 manifest 指向 w1，则这两个事实不能合成「w1 已验收」。应选择一致的版本边界，或重新核验。checkpoint 的整合机制见 [Event Store](../07-state-and-memory/event-store.md) 与 [Durable Execution](./durable-execution.md)。

Run event seq 与 Session revision 也不能互换。一次 checkout 可以改变 revision 而无新 Run；某个 Run 内追加多个事件却不一定移动 Session head。跨对象引用必须明确聚合与版本。

## 6. 对照真实 Pi 源码

固定版本 [Pi SessionManager](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts) 的 JSONL entry 以 parentId 组织树，append 顺序与 leaf 路径不同。其 `buildSessionProjection` 取指定 leaf 路径、处理 compaction 及 context edit；`createBranchedSession` 生成新 Session 记录并处理引用。对应源码路径、行号与验证限制已记于 [Pi SessionManager 专题](../../projects/pi-session.md)。

该案例说明树状历史、派生投影和上下文裁剪的机制；并不证明 Pi 的这一段 JSONL 路径带有多节点 CAS 或分布式 fencing。其 append 错误时回滚内存记录也不是磁盘回滚保证；异常后仍需检查权威文件。我们选用 SQLite 演示服务化竞争，就是为了独立验证这部分契约，而不是声称 Pi 本身使用它。

## 7. 练习

1. 去掉 revision 比较，重跑 ABA 测试，解释为什么只比较 leaf 失败。
2. 将插入 entry 与推进 head 分为两个事务，注入第二次提交失败，检查孤立 entry；再区分这种失败记录与用户主动建立的未选分支。
3. 为两个同时修改同一 Workspace 的 Run 设计与 Session 分支相对应的版本隔离策略。旧结果晚到时，给出拒绝或合并的可检验条件。
4. 设计跨 Session fork，要复制哪些引用、何时创建新的 Workspace 版本？哪些外部效果绝不能随 fork 复制执行？

Session 维护可解释的交互历史，Run 管理任务事实；把两者的持久身份和版本分清后，我们才能定义连接断开时客户端究竟该重放哪些事件。

[上一章：Agent Server](./agent-server.md) · [下一章：Event Stream](./event-stream.md)
