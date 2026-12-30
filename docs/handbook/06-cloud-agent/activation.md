# 6.3 持久身份与按需激活：通知丢失以后

> V3 正文 · L3 固定 RuntimeStore、Agent Server、Substrate 与 Cloudflare 研究；L4 真实 SQLite inbox 原子物化、并发扫描、重连 SSE 与审批实验，事件和子任务结果是教学 fixture。没有完整跨机激活服务、第三方 webhook 或真实设备会话。

R1 的测试执行器发来一个完成事件。Agent 刚检查完队列为空，准备退出；在它退出之前，事件写进数据库，通知却发给了即将消失的 Worker。若通知就是唯一唤醒依据，这条消息将永久等待，即使持久消息还在数据库里。另一种失败是两个入口副本各自启动一个 Activation，同时处理同一条事件。

我们需要一个允许重复提示、可找回遗漏提示、但只允许一个权威进展的协议。

## 1. 唤醒的边界

![持久身份与临时计算](/diagrams/agent-activation.svg)

Agent identity、Inbox、Run、Activation、Workspace 与 Sandbox 是独立资源。本书 [Runtime Pool](../03-agent-runtime/pool.md) 已处理单 Run lease；按需激活更前面一层，要保证已接受的义务终究进入可领取状态。概念结构如下：

```text
inbox(scope, source, event_id, payload_digest, accepted_at, disposition)
wake_hint(agent_id)  # 只是加速提示
activation(agent_id, owner, epoch, expiry, checkpoint_ref)
run(source_event_ref, run_id, state, worker_epoch)
```

真实接收网关必须先验证来源、签名/凭据、租户、事件与当前资源的关系和有效窗口，以及 payload 上限。不同事件来源使用独立 ID 命名空间。客户端不能通过自报 tenant/agent 身份获得其他人的能力。按稳定 key 去重并拒绝与原键不同的语义，签名有效的消息也并不天然构成任意操作授权。

如果每个事件触发独立 Run，可以令 `(scope,event identity) -> stable run_id`；若同一 Session 单写者需串行处理多个事件，则在 activation 上另建 lease、顺序和检查点，不能仅凭每个 Run 的 lease 保护共享 Session head。业务可主动合并重复的只读检查，但历史记录仍应说明何者被合并。

## 2. 从 inbox 到 Run：两个不同的持久事实

有两种实现：

- 同一个事务接受消息并创建 queued Run，随后发布 wake hint，未收到提示也可以直接扫描 Run。
- 接受先写 inbox，异步 materializer 扫描 pending；在同一个事务建立 queued Run、初始事件和 materialized 标记。若队列与 inbox 跨存储，则用 transactional outbox + 幂等消费，不假定跨存储原子提交。

![通知丢失时的扫描恢复](/diagrams/v3-durable-inbox.svg)

图 6-3：Worker 已判断无任务，随后事件提交；通知丢失不改变 pending 义务，另一个扫描器原子物化一次 Run；同键重投/第二次扫描不重复创建。[查看原图](/diagrams/v3-durable-inbox.svg)。

若扫描器接受后只设置一个进程内 flag，进程崩溃又会漏掉义务。为了识别永久等待，至少保留 oldest pending age、接受时间、扫描进度/错误原因，并给扫描定期机会而非只依赖即时通知。大规模系统可按 tenant/shard 分片，并限制每轮批量、退避、poison event 隔离；空闲时降低轮询开销，延迟与成本必须显式取舍。

空闲检查和释放不能引入不可观察的缝隙。若用 durable idle 位：检查队列 watermark 在同一事务内切换 active→idle，新事件写入时提交 wake intent；若用扫描模式，已接受事件行一直保持 pending，扫描并原子物化。仅 HTTP 请求成功唤醒进程不证明它已取得执行权。

## 3. 本地实际实验：丢掉通知、重开数据库

复用 [RuntimeStore](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 的真实 SQLite transaction、Run 领取及 event log；新增 [v3_activation.py](https://github.com/helloimcx/agent-infrastructure-book/blob/500735eac477c029c3c28b2e0ee988e8fc306c5b/examples/v3_activation.py) 的 InboxStore。实验已经建立可信的合成 scope，不涉及真实身份鉴权；payload 是固定 fixture。

```python
with self.transaction():
    row = self.db.execute("SELECT run_id FROM inbox WHERE materialized=0 ORDER BY rowid LIMIT 1").fetchone()
    # 无行直接结束；有行时在同一 txn 写入 Run、初始事件和 marker
    self.db.execute("INSERT INTO runs(id,state) VALUES(?,'queued')", (rid,))
    self._event(rid,"queued",0)
    self.db.execute("UPDATE inbox SET materialized=1 WHERE run_id=?", (rid,))
```

节选省略空行判断。实际 BEGIN IMMEDIATE 加独立连接保证两个扫描器不能重复物化。accept 只持久保存 pending inbox 与稳定 run_id，不承诺此时已经创建/启动 Run；重复 key 和相同 canonical body 返回原 ID，冲突内容拒绝。

```bash
python3 examples/v3_activation.py
python3 -m unittest discover -s examples -p test_v3_activation.py -v
```

实际 Cloud Linux x86_64/Python 3.12.16 输出：

```json
{"duplicate_created":false,"events":["queued","claimed","succeeded"],"initial_claim":null,"materialized":1,"pending_after_reopen":1,"repeat_scan":0,"run_state":"succeeded"}
```

4 项回归在 Mac/Darwin 与 Cloud/Linux 均通过（含前章的时区实验）：

- idle claim 返回 None；事件写入后关闭连接，模拟通知丢失。重开时有一条 pending，重复 accept 不创建新事件；先 materialize 1，后 0。新 Worker 领取并完成固定逻辑任务，event 序列 queued/claimed/succeeded。
- 在 Run/初始事件写入但 marker 尚未提交时注入异常，三个写入回滚，pending=1、没有任务可领取；下一轮安全物化。
- 两个独立连接同时竞争 materialize，一个返回1，另一个0，只有一条初始 event；不同 scope 的同 event_id 产生不同 run_id。

这不是实际事件代理、完整 Session 激活状态机或外部回调服务；并发是本地两连接，未验证多个数据库实例或真实推理，完成是固定 queued/claimed/succeeded 路径。若实际远端工具已执行且回执丢失，新的激活仍必须按原 operation/receipt 恢复，不能把上述入站去重当外部效果去重。

## 4. 恢复是检查点驱动，而不是任意指令续跑

Activation 获取资源应沿用稳定身份、lease 和 epoch。释放前保存 Session revision、Run checkpoint、未决操作、Workspace ref 与下次唤醒条件；逻辑状态、文件和机器内存不同。若远端无查询契约且必须维持连接，不能假设任意 suspend 都安全。

固定 [Substrate](../../projects/substrate.md) 的 [workflow_resume.go](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/ateapi/internal/controlapi/workflow_resume.go#L917-L968) 在 finalizeRunning 比较恢复返回的 workerEpoch 与登记世代，通过 store precondition 更新 Actor activation；同项目 ingress [resumer.go](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/atenet/internal/router/ingress/resumer.go#L179-L261) 按 ActorRef 在进程内合并同一 flight，单调用取消不终止其他等待者。singleflight 只能消除同进程重复请求；跨 Router 的唯一权威来自持久 Actor 状态和 lease。已固定源码范围不证明整链事务、跨节点快照上传或运行时兼容性。

[Cloudflare Fiber](../../projects/cloudflare-agents.md) 关注应用逻辑 checkpoint/recover，Substrate 关注隔离执行身份与 Worker 分配，两层可组合。若只是代码工作，逻辑恢复+固定 Workspace 通常足够；只有真实交互态不可重建时才考虑机器快照。实际跨节点恢复需完整依赖/兼容资格和重新授权，见 [快照](../04-agent-sandbox/snapshots.md)。

## 5. 跨设备：新连接不是新目标

用户在手机提交 R1，电脑观察后断开，稍后手机再次接入。设备只持有用户授权及 view cursor，服务器保存 Run、Session revision、Workspace、操作账本。重新连接应首先确认身份/权限、读取 Run 的权威快照，随后使用 last contiguous event seq 追赶；游标失效则取 snapshot 并告知缺口。不要用手机收到的最后屏幕内容覆写 Session head。

预约审批同理。界面显示 `approval_id` 及具体动作、参数摘要、作用域、有效期；用户在任一授权设备批准，服务器核对该 ID、期望状态、参数与当前权限后原子接受，Run 重新 queued。如果另一个设备取消先完成，迟到批准不能再启动操作。发送通知的 receipt 与审批状态也独立；没有通知送达不意味着审批已拒绝。

固定 [agent_server.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/agent_server.py) 的 AgentStore 是有界教学协议：approve 核对 run_id、approval_id、goal_digest、waiting_approval/pending，重复相同决定直接返回；取消等待任务后不会被迟到批准重新排队。其摘要仅是合成 Run goal，不包含真实外部工具参数或完整细粒度权限/审批有效期，不能当作生产授权。

本轮实际运行：

```bash
python3 -m unittest discover -s examples -p test_agent_server.py -v
python3 -m unittest discover -s examples -p test_agent_lifecycle.py -v
```

7 项 HTTP Server 和 8 项 lifecycle 回归：SSE 初接收事件 1,2,3,4，新的请求 cursor=2 得 3,4，超出 cursor=9 拒绝；独立连接新 Worker 接管旧 epoch=1，结果为 succeeded/epoch2/words=3，旧完成被 fence；错误 approval_id HTTP409，正确 ID queued，取消后不再运行；重复决定、取消等待、迟到批准等通过。真实 localhost HTTP/SSE 与 SQLite，非真实手机/电脑登录、推送通知、多租户审批或 LLM。

## 6. 验收与练习

1. 若 webhook 在 Run 落 waiting 状态前到达，如何保存它？写出匹配条件与事件 body 不可变验证，不把「当前没等待」等同「事件无效」。
2. 把 materialize 的 marker 移到独立事务，注入 Run commit 后崩溃，用同一 event_id 说明重复创建窗口。比较原子事务与跨存储 outbox。
3. 两设备对同一动作发 approve 与 cancel，画出只允许一个权威结果的状态机；若发布已发生，取消为何不等于回滚？
4. 以实际 SSE 断线实验复演 cursor 2 的追赶，再说明 UI 为什么必须区分 queued、waiting_approval、waiting_resource、unknown/parked 及 terminal。

Cloud Agent 至此具有可恢复的受理、分配、等待、唤醒与交付契约。下一篇 [State & Memory](../07-state-and-memory/) 将进一步讨论如何保存长期证据、重建投影与检索结果，而不混淆模型记忆和执行权威状态。
