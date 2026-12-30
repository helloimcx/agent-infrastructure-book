# Agent 持久执行的本质：一次操作，到底有没有发生？

> V3 样章 · L1 故障模型与设计推导，L2 Temporal / Cloudflare 官方文档，L3 本书固定基线源码，L4 本书的本地真实进程中断实验。模拟供应商使用独立 SQLite 账本；它不是 GitHub 或生产网络系统。

上一章的 R1 已经修复测试，临时文件和测试结果对应一个确定版本。接下来假设用户允许 Agent 将该版本交付到 GitHub。Worker A 向外部服务发出创建 PR 的请求，在获得响应或保存结果之前退出。

用户重开浏览器时，会期待看见那条 PR，而不是让 Agent 再创建一条。要回答如何可靠恢复，必须先回答一个更困难的问题：**如果 Worker 没有保存响应，我们能知道远端到底发生了什么吗？**

## 1. 反例：本地状态完全相同，但真实世界不同

假设协调器已把 operation O1 的执行意图提交到本地数据库，状态为 pending。比较两条故障轨迹。

### 历史 A：请求尚未发送

1. Worker 写入 O1 的 intent 并提交。
2. Worker 在发送请求之前退出。
3. 本地 ledger 记录 O1=pending；外部服务没有任何效果。

### 历史 B：请求成功，响应丢失

1. Worker 写入同一 O1 的 intent 并提交。
2. Worker 发送请求，外部服务创建一条记录。
3. Worker 在提交 result 之前退出。
4. 本地 ledger 同样记录 O1=pending；外部服务却已完成。

![图 3-8：两个不可由本地账本区分的执行历史](/diagrams/v3-indistinguishable-crashes.svg)

图 3-8：恢复程序只能读取左侧相同的本地状态，无法由 pending 推出右侧效果不存在。真实区别必须来自新的外部证据或外部契约。

设恢复函数只接收本地持久状态 S。在 A、B 中 S 完全相同，因此它无法只根据 S 选择不同的行为。若它重发：

- 在 A 中，可能完成缺失的效果。
- 在 B 中，若下游动作非幂等，则可能产生第二个效果。

若它不重发并直接标记完成，则 A 可能永远缺失实际交付。若它永远停下等待，则 B 的效果虽然存在，却无法自动完成本地状态记录。

这是一个简单的不可区分性论证。不是关于某一种框架的限制，也不是说所有系统都无法提供恰好一次保证。它只说明，在给定的故障模型下，**仅靠发送者自己的本地数据库不能同时保证外部效果不重复且一定完成**。若下游参与原子协议，或提供足够强的持久幂等及查询契约，就改变了这个前提。

## 2. 三种恢复经常被混为一谈

- **进程恢复。** 新进程能够启动并加载配置。
- **Session 恢复。** 可以恢复对话与模型输入，知道上次用户要求什么。
- **任务恢复。** 已提交的模型决定、外部操作与真实效果具有足够证据，能够继续而不破坏业务不变量。

重新加载聊天记录可以恢复上下文，但无法保证外部服务没接收那个已发送的请求。重新启动模型循环也不安全：它可能生成完全不同的计划和参数。模型推理是非确定性的，因此，重新推理只能发生在允许丢弃尚未提交决策的边界；不能在重放一条已提交的 tool call 时默认接受另一个调用。

区分四类身份：

| 身份 | 本例中的含义 | 能否因 Worker 崩溃改变 |
|---|---|---|
| Session S1 | 长期会话 | 通常不应 |
| Run R1 | 这次修复任务 | 不应 |
| Attempt A1/A2 | 两次 Worker 领取与生存期 | 必然可以改变 |
| Operation O1 | 将固定文件版本发布的逻辑动作 | 恢复同一动作时不应 |

如果 O1 的 id 使用了 Attempt ID，那么接管者 A2 会得到新 ID，原本下游支持的去重也不再有效。这是许多自动化系统升级「安全重试」后仍然发出重复请求的原因之一。

## 3. 将不确定性建模成状态，而非异常

从不可区分性反例推出一个最小的操作状态机：

| 状态 | 可据此断言的事实 | 允许动作 |
|---|---|---|
| 不存在（absent） | 未写入本地操作记录，仅在账本未丢失、未回滚、覆盖该操作的有效历史且任何合法外部调用都必须先写 intent 时，才能推断未合法发送 | 形成并提交新的意图 |
| pending | 意图已提交，远端可能尚未发生、正在发生或已完成 | 查询、按契约重试或停放 |
| completed | 已经持久化有权威性的结果，并绑定原始 ID 与参数 | 返回原结果，无需再次执行 |
| needs_reconciliation | pending 的一种处理状态：尚无充分证据或重试契约 | 继续独立任务，核实该操作 |

在现有教学 `Ledger` 中，needs_reconciliation 表达为异常和保持 pending，并没有独立持久状态。生产实现应把停放原因与证据显式记录；不能假装这是已经部署的状态机。

旧备份、截断历史或被替换的账本中查询 absent，并不能判断原环境是否发送；见[灾备恢复反例](../11-production-engineering/reliability-cost.md)。

注意：pending 不是失败。即使网络超时，远端可能正在执行。直接把 pending 变成 queued 会抹掉一个决定恢复正确性的事实。

### 不变量

对于本地账本和外部副作用，可拆成三组可以测试的性质：

1. **先有意图，再有外部请求。** 对每个合法发送，存在已提交的相同逻辑操作记录。
2. **逻辑操作身份保持。** 恢复时沿用 operation_id 和参数摘要；同键不同参数被拒绝。修改审批对象、目标分支或内容版本，应创建新动作，而不是借用旧键。
3. **完成必须有证据。** 已持久化结果才允许完成或沿原结果继续。不能确认的写操作停放；不把没有回执的任务计为成功。

第四条「同一个 operation_id 最多只产生一个真实外部效果」不是本地不变量能推出的结论。它必须由下游契约保证，或通过更强的分布式原子协议建立。即使下游支持幂等键，也需核对作用域、参数一致性、保留期限、跨区域恢复和去重服务自身的可靠性。

## 4. 一个足够小的账本

仓库固定版本 [durable_recovery.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/durable_recovery.py) 创建四字段 SQLite 表：

```sql
CREATE TABLE IF NOT EXISTS ops (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT
);
```

其中 digest 保存输入参数的 SHA-256，而非执行次数。相同 ID 却不同 digest 的请求不能覆盖已有记录。

核心逻辑如下（按原实现简化）：

```python
digest = hashlib.sha256(payload.encode()).hexdigest()
row = db.execute(
    "SELECT digest,status,result FROM ops WHERE id=?", (key,)
).fetchone()

if row:
    if row[0] != digest:
        raise ValueError("operation key reused with different parameters")
    if row[1] == "completed":
        return row[2]
    if not retry_safe:
        raise NeedsReconciliation(key)
else:
    with db:
        db.execute("INSERT INTO ops VALUES (?,?,'pending',NULL)",
                   (key, digest))

result = downstream(key, payload)  # 网络/外部动作边界
with db:
    db.execute("UPDATE ops SET status='completed',result=? WHERE id=?",
               (result, key))
return result
```

第一次事务提交 intent。第二次事务提交结果。外部动作在两次事务之间发生，因为不能用一个本地数据库事务覆盖 GitHub 等独立服务的内部事务。

读者若试图在整个函数外套一个 SQL 事务，仍然无法撤销外部动作。如果远端已成功，此时本地事务回滚，下一次恢复甚至看不到 O1 的 intent，变得更危险。长时间持锁也会阻塞其他任务。

这个示例故意是单操作、单执行者的教学代码：读取后更新没有租约或并发冲突保护。生产应结合 [Runtime Pool](./pool.md) 中的原子领取、generation、条件提交与 downstream fencing，不能把 SQLite 教学代码直接作为多租户发布器。

### Outbox 的真正作用

当接受 Run 与需要调度的事件必须一致，控制面可在同一个数据库事务写 Run 状态及待发送 outbox 消息。这样不会出现「任务已入库却忘了投递」的本地事务裂缝。

但是，outbox 投递器也有一个新窗口：消息发送成功，对应 delivery_status 尚未更新。消费者必须容忍重复投递，或提供等价的幂等协议。它不能凭借一张 outbox 表保证所有外部操作恰好一次。对本章 O1，outbox 负责持久化发送意图；provider 的业务去重和真实回执负责外部结果。

这里也适用同一份失败模型：一方没有回执，不代表另一方没有收到消息。

## 5. 实验：真正退出进程，而不是只抛一个 Python 异常

旧实验的模拟服务在测试进程内保存效果，适合验证控制流。为了让读者亲眼看见崩溃窗口，我们新增 `examples/v3_publish_demo.py` 并复用已有 Ledger。

实验使用两个独立 SQLite 文件：

- `ledger.db`：记录 O1 的本地 intent 和 result。
- `provider.db`：模拟外部系统；独立事务记录 delivery 请求和 effect。幂等配置通过唯一 operation ID 保存结果；非幂等配置则按每次 delivery 产生不同效果。

注意，这只是**真实 OS 进程退出及两个持久账本**的实验。它没有真实远程机器、网络分区、数据库崩溃、租户权限或 GitHub 意图。脚本通过 `os._exit(n)` 结束当前进程，不运行 finally，下一次命令是另一个进程。不是模拟数据库断电，也不是分布式 exactly-once 的证明。

### 实验 A：两条历史，本地完全一样

请在仓库根目录的 shell 中执行（临时目录是新建的，不要使用生产文件）：

```bash
D=$(mktemp -d)

python examples/v3_publish_demo.py "$D/before" run --crash before-send
echo "exit=$?"
python examples/v3_publish_demo.py "$D/before" inspect

python examples/v3_publish_demo.py "$D/after" run --crash after-effect
echo "exit=$?"
python examples/v3_publish_demo.py "$D/after" inspect
```

本机观察：

```text
exit=71
{"effects": 0, "local": "pending", "requests": 0}
exit=72
{"effects": 1, "local": "pending", "requests": 1}
```

请只看 local 字段：两者完全一样。inspect 能读取 provider.db 是实验额外获得的外部视角；这不意味着现实中发送者有幻觉般的全知视角。它必须通过可信 provider 接口或者独立观察来获得证据。

### 实验 B：持久幂等契约改变推论

```bash
python examples/v3_publish_demo.py "$D/after" run
python examples/v3_publish_demo.py "$D/after" inspect
python examples/v3_publish_demo.py "$D/after" run
python examples/v3_publish_demo.py "$D/after" inspect
```

本机观察：

```text
accepted:create synthetic PR for verified artifact
{"effects": 1, "local": "completed", "requests": 2}
accepted:create synthetic PR for verified artifact
{"effects": 1, "local": "completed", "requests": 2}
```

第一次恢复确实向 provider 发送了第二次请求，provider 的 effects 唯一键使逻辑效果仍为一个。第二次恢复直接从已持久化 result 返回，requests 不再增加。**请求次数与业务效果次数是两个指标**。只统计模型调用或 HTTP 200 无法得到可靠交付率。

### 实验 C：不支持幂等写时，停放未知结果

```bash
python examples/v3_publish_demo.py "$D/hold" run --unsafe --crash after-effect
python examples/v3_publish_demo.py "$D/hold" run --unsafe
echo "exit=$?"
python examples/v3_publish_demo.py "$D/hold" inspect
```

本机观察：

```text
needs_reconciliation
exit=2
{"effects": 1, "local": "pending", "requests": 1}
```

这里 provider 配置为每次请求均产生独立效果。恢复器拒绝再次访问 provider，不用「自动重试成功率」为理由绕过契约。CLI 固定该实验目录的 provider 模式，避免将不支持幂等的原操作在接管时任意改成允许重试。生产契约应由可信工具注册与版本化策略决定，不能由模型或恢复者随意指定。

最后运行完整回归：

```bash
python -m unittest discover -s examples -p 'test_v3_publish_demo.py' -v
```

测试还覆盖了本地 result 已提交后进程退出：下次恢复不应重发；以及 unsafe 策略不可事后改写。观察与测试代码均来自本章对应仓库版本。

## 6. Lease、Fencing 和取消不等于外部操作终止

考虑两个接管者。A 在 epoch=1 领取 R1，将 O1 请求发出；lease 到期，B 在 epoch=2 领取 R1。只要数据库保存 epoch，A 的过期状态写入应被拒绝。

但若外部 API 已接收到 A 的请求，Run Store 中拒绝 A 的写入并不会撤销那条请求。远端若支持 fencing，可拒绝抵达时过期的调用；已经被接受并产生效果的操作仍需查证。取消任务也必须区分「已请求取消」「provider 确认取消」「效果已发生而不能撤销」。

因此，Runtime 领取协议处理的是**谁有资格写状态**；操作账本处理的是**真实效果的证据**。它们缺一不可，彼此不能替代。

当 B 恢复 O1，优先使用原始 operation_id 查询对应外部对象，按确定匹配结果更新 ledger。无查询、无幂等、或者结果匹配不唯一时，转人工核对或保持未知。这里追求的是可证明的安全恢复，不是保证每个任务永远自动继续。

## 7. 两类工业实现：重放与显式恢复

在较长的工作流中，我们希望代码可以跨越进程边界恢复，这是很多 Durable Execution 框架提供的能力。但是「恢复代码执行」不是「撤销或者重做外部世界」。

| 模型 | 恢复控制流的依据 | 外部工作边界 | 工程取舍 |
|---|---|---|---|
| 事件历史重放（Temporal） | 持久事件历史，在确定性规则下重放工作流决策 | 活动的结果与执行记录 | 需要确定性与版本变更兼容；外部活动可能重试 |
| 显式 checkpoint（Cloudflare 示例） | 持久任务及开发者保存的恢复状态 | 显式 checkpoint、业务恢复 hook | 控制边界灵活；需要清楚定义状态迁移和恢复逻辑 |

对照官方 [Temporal Durable Execution](https://docs.temporal.io/durable-execution)、[Activity Definition](https://docs.temporal.io/activity-definition) 与 [Cloudflare long-running agents](https://developers.cloudflare.com/agents/concepts/agentic-patterns/long-running-agents/)（本书原访问日期 2026-12-13）。固定版本 Cloudflare [源码研究](../../projects/cloudflare-agents.md) 进一步解释 Fiber 的 Tasks 单步适配，不把早期文档描述的实现误认为当前源码事实。两种机制都需要业务层明确外部副作用语义。

对 Agent 来说，模型调用、网络读取、工具写入都不能无条件作为可确定性重放的纯函数。在设计上应将**已经提交的模型输出**记录为事件，并把可能产生副作用的操作移到显式持久边界。Checkpoint 是加速恢复的索引或快照，不是证据的来源；恢复时验证其 schema version 和 event offset。

## 8. 思考与练习

1. 假设幂等键有效期是 24 小时，而 R1 因人工审批停放了 48 小时。根据本章的不变量，恢复器应该先验证什么？不能仅凭 O1 相同就安全重试。
2. 本地结果状态为 pending，但下游查询返回两个同标记对象。为什么任取一个会破坏验收契约？设计一个明确的证据要求，使匹配失败时保持未知。
3. 扩展实验，使 provider 支持 `query(operation_id)`。新增测试：A1 发出动作并崩溃，A2 通过查询证据恢复，不增加 requests 计数。由于本实验能直接读 DB，真实 provider 的查询契约仍需要另行验证。
4. 修改实验使 ledger 不先写 intent 就发送请求，随后在保存 intent 前退出。inspect 结果会如何变化？这能够证明哪条不变量的必要性？
5. 证明仅有 lease 而没有 fencing 时，A2 接管后 A1 恢复仍可能提交过期结果。参考 [Runtime Pool 实验](../../labs/runtime-pool.md)。

本章证明了最重要的一点：**持续工作的 Agent 并不意味着持续运行某一个进程，而是即使进程消失，也能从权威记录与可信外部证据恢复任务的语义。** 不能确认的结果是系统必须正视的状态，不是应被自动化掩盖的异常。

[上一章：Agent Loop](../02-agent-harness/loop.md) · [后续：Event Store 与 Checkpoint](../07-state-and-memory/event-store.md) · [工程实验索引](../../labs/durable-recovery.md)
