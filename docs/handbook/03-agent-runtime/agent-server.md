# 3.1 Agent Server：一次任务究竟何时被接受？

> V3 正文 · L1 控制面协议与事务推导；L3 固定参考实现；L4 本机 SQLite + 真实 loopback HTTP 故障实验。实验 Worker 执行纯计算，不连接真实模型、Sandbox 或 GitHub。

R1 是一个修复测试的任务。现在不再把它交给命令行，而是通过浏览器发给远端 Agent Server。用户点击「开始」，页面显示网络断开。服务器是否已经接受 R1？用户再次点击会发生什么？

考虑下列两条历史：

- 请求尚未到达服务器，客户端连接中断。
- 服务器已将 R1 写入数据库，返回接受响应时客户端连接中断。

从客户端观察，两者均为「请求没收到响应」。如果简单再次执行 POST 并生成新的 Run ID，第二种历史就会产生两个逻辑任务。对于修复加法测试，这也可能意味着打开两个工作区、消耗两份模型费用，甚至发起两次外部发布。正确的解决方法不在于把 HTTP 超时调长，而在于让客户端能够表达「还是上一次提交的那个任务」。

## 1. 三个不同的时间点

先区分接受、执行和观察：

| 事实 | 权威边界 | 不意味着 |
|---|---|---|
| 任务已接受 | Run 与接受记录已持久提交 | Worker 已开始 |
| 任务已领取 | Attempt 的有效租约已建立 | 模型已正确完成 |
| 用户已观察 | 客户端收到了状态或事件 | 用户始终在线，或未来仍收到所有事件 |

如果把它们都绑定在 HTTP 连接上，网络断开就会变成任务生命周期事件。异步 Agent Server 将连接视为可替换的观察和控制端点。对于持续几分钟的操作，返回 202 Accepted 并交给调度器比保持一个不可替代的同步请求更容易恢复。这里的 202 是本服务约定的 durable acceptance；HTTP 状态码本身并不自动提供数据库持久性。

## 2. 建立稳定的请求身份

客户端在第一次发起 R1 前生成 request_key（例如 r1-submit），直到得到确定结果或者主动放弃该逻辑意图时保持不变。服务端不能仅凭目标文本判重：同一个人完全可能两次明确要求修复同一个测试。

在多租户服务中，稳定键至少包含作用域 `(tenant_id, request_key)`，并绑定约定的提交语义：目标、Session、Workspace 版本、运行选项等规范化内容。示例数据库只有单用户，直接对 request_key 建立 UNIQUE 约束。

形式上定义接受映射 A(k) = (run_id, request_fingerprint)。一个合法重试必须满足三个不变量：

1. 同一作用域、同一 key、同一提交语义：返回同一个 run_id，不再次创建 Run。
2. 同一 key 但提交语义不同：冲突，不能悄悄用旧任务代替新意图或覆盖它。
3. 不同 key：通常是独立的逻辑意图，即便目标文字相同。

request_key 并非 Tool Operation 的 operation_id；它只负责接受这一个 Run。操作本身的幂等问题将在 [Durable Execution](./durable-execution.md) 中处理。

![图 3-1：丢失接受响应后的安全重试](/diagrams/v3-agent-acceptance.svg)

图 3-1：第一次 POST 已提交 Run，但客户端没有读取响应。重试只读取既有映射，不重新创建任务；改变参数则返回冲突。[查看原图](/diagrams/v3-agent-acceptance.svg)。

### 2.1 过早回复有什么风险？

假设 API 先返还 run_id，再写入数据库。客户端得到 202 后查询 run_id，却得到 404；即使服务端崩溃，该 run_id 可能从未存在。反过来，若 Run、请求身份与初始事件在三个独立事务中提交，崩溃可以留下没有请求身份的队列任务或无法重放初始状态的 Run。

因此，接受操作的线性化点应是权威事务成功提交，而不是 UUID 生成时刻或 HTTP 响应发送时刻。

## 3. 阅读真实代码：一个 SQLite 事务如何保持接受映射

固定基线 [examples/agent_server.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/agent_server.py) 中 `AgentStore.submit_task` 与 [RuntimeStore.transaction](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 是最小实现。SQLite 使用 BEGIN IMMEDIATE 串行化写事务。在同一个事务里，它先查 requests，再根据是否已存在处理重试或创建新 Run。

源码核心节选（对齐原方法的事务路径，省略实际 approval 行的插入）：

```python
with self.transaction():
    row = self.db.execute(
        "SELECT run_id,goal FROM requests WHERE request_key=?", (key,)).fetchone()
    if row:
        gated = self.db.execute(
            "SELECT 1 FROM approvals WHERE run_id=?", (row[0],)
        ).fetchone() is not None
        if row[1] != goal or gated != require_approval:
            raise Conflict("idempotency key reused with different goal")
        return row[0], False
    run_id = uuid.uuid4().hex
    state = "waiting_approval" if require_approval else "queued"
    self.db.execute("INSERT INTO runs(id,state) VALUES (?,?)", (run_id,state))
    self.db.execute("INSERT INTO requests(run_id,request_key,goal) VALUES (?,?,?)",
                    (run_id,key,goal))
    # 完整源码此处创建 required approval 记录
    self._event(run_id,state,0)
    return run_id, True
```

真实数据模型由三部分组成：

- runs：当前 state、worker、epoch、expiry、seq；
- requests：run_id、唯一的 request_key、原 goal 和 result；
- events：组合主键 (run_id, seq)，标识已持久化的状态变化。

`_event` 在同一个事务内使 seq 加一、写入对应事件。只有提交成功后，HTTP handler 才有条件向客户端发送 202；若同一提交已经存在则返回 200。如果响应传输失败，提交不会被撤销。

SQLite 的单写者事务足以解释正确性，但不适合无限并发。换成 PostgreSQL 后不能照搬「先 SELECT，没查到就 INSERT」的模式，因为并发事务均可能在查询时看不到另一方未提交记录。[reference/pg_store.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/pg_store.py) 通过唯一约束和 INSERT ... ON CONFLICT DO NOTHING RETURNING id 区分赢家；落败者在新的 READ COMMITTED 查询语句读取已提交赢家并核对参数。它仍是单用户纯计算 reference，后续租户层需要限定身份和资源访问。这里是源码比较，尚未本机运行 PostgreSQL。

### 3.1 必须引入消息队列吗？

已有 teaching server 直接查询数据库中可领取的 Run。因此事务提交后，Worker 可以从同一权威存储读取任务；即使 HTTP 响应丢失，任务也不会因此丢失。它没有外部消息队列，也没有实际 outbox 表。

当需要外部 broker 驱动 Worker 时，写 DB 和发消息就是两个独立的外部动作。考察两种顺序：

| 顺序 | 崩溃后的反例 |
|---|---|
| 先发消息，再提交 Run | 消费者收到一个不存在的 Run |
| 先提交 Run，再发消息 | Run 留在 queued，但永远没有唤醒消息 |

可选择事务性 outbox：在同一事务中写 Run 和待投递事件，另一个投递器发送并记录进度。若投递器发完消息后崩溃、未记录发送成功，将产生重复消息；因此消费者仍需原子领取 Run，不能依赖队列唯一投递。另一个选择是像教学实现一样定期扫描数据库，不经过 broker；吞吐较低时结构更简单。哪种设计合理，要看队列等待、数据库查询成本、负载波峰和恢复策略，而非是否使用了热门消息系统。

## 4. 从提交接口到可管理任务

下面是 teaching server 已实现的实际 API（不等于生产协议）：

| HTTP | 成功条件 | 调用行为 |
|---|---|---|
| POST /runs | goal 有效、request key 合法且提交事务成功 | 202 创建；200 重试；409 冲突 |
| GET /runs/:id | ID 存在且调用身份通过当前示例鉴权 | 返回存储中状态与结果 |
| GET /runs/:id/events | 游标在已有范围内 | 按 seq 重放；最多等待约两秒 |
| POST /runs/:id/approve | approval_id 匹配、等待决策且绑定目标不变 | 修改状态或拒绝冲突 |
| POST /runs/:id/cancel | 已存在任务且允许取消 | 记录取消意图或终态 |

本地 server 使用单个演示 Bearer token，默认监听 loopback，不能直接作为多租户网关。生产增加 tenant-scoped store、访问控制、限流、同一请求 key 的保留规则、鉴权审计；身份必须由服务端认证结果传入，而非请求体中的 tenant_id。

尤其要区分取消请求与取消确认。设 Worker 正在执行已提交的远程命令，API 先将 Run 标为 cancel_requested，防止旧 Worker 正常提交成功，再尝试通知远程端。若远程端失联，仍不能断言其已停止。当前纯计算示例可回收过期的取消状态，因为其没有外部效果；这一假设不能移植到 PR 或远端命令。对应 [资源与生命周期](../01-fundamentals/lifecycle.md) 和 [持久执行](./durable-execution.md)。

### 4.1 接口为何不直接运行模型？

如果 Handler 在数据库事务中等待模型调用，连接和事务可能占用几分钟；旧事务锁无法释放，其他任务接受、取消、查询、续租都可能阻塞。外部网络又不属于本地事务，事务回滚无法取消已经发出的请求。

原则是短事务只改变权威状态，慢 I/O 在事务外完成，随后以新的事务提交可验证的结果。Run 领取和 fencing 在 [Runtime Pool](./pool.md) 中解决；事件观察在 [Event Stream](./event-stream.md) 中解决。一个 Handler 线程、Runtime Worker 和数据库连接是三种不同资源。

## 5. 实验：不读取第一个 HTTP 响应，再提交同一任务

在仓库根目录启动：

```bash
python examples/v3_acceptance_demo.py
python -m unittest discover -s examples -p test_v3_acceptance_demo.py -v
python -m unittest discover -s examples -p test_agent_server.py -v
```

实验使用 Python 3.12.15，临时 SQLite 数据库、系统分配的 loopback 端口和现有 Agent Server。客户端通过 http.client 发送完整 POST，随即关闭连接，不获取响应。独立的观察者在数据库中等待接受记录；这一步只为确认「第一次接受成功、响应未知」故障历史，不是重试真实客户端需要的权限。接着使用同一 key 重试，修改目标再试一次，运行现有纯计算 Worker 并查询状态。

实际输出节选：

```json
{
  "retry_status": 200,
  "changed_goal_status": 409,
  "same_run": true,
  "requests_count": 1,
  "initial_events": [[1, "queued", 0]],
  "final_state": "succeeded",
  "final_result": "words=3",
  "events": [
    [1, "queued", 0], [2, "claimed", 1],
    [3, "analysis_started", 1], [4, "succeeded", 1]
  ],
  "replay_after_2": [3, 4]
}
```

数据库只有一条 requests，初始事件没有重复；同一请求再次得到原 Run。即使分配了新的 Worker，原 run_id 不变。事件最后两项可以由客户端从游标 2 重新获取。结果 words=3 是对 repair the test 的纯计算演示，不是实际修复了测试；R1 的真正测试修复在 [Agent Loop](../02-agent-harness/loop.md) 里完成。这两个脚本验证不同契约，还不是同一部署下完整联网系统。

已有 `test_agent_server.py` 另在成功提交 result 最后的事件写入点注入 SQLite trigger 异常，验证事务回滚到 running、result=None、seq=2；不会产生「任务成功但没有事件」的半提交状态。另有过期 Attempt 接管和旧 Worker 提交拒绝，以及授权与取消测试。新增回归测试还在初始 queued 事件插入时注入异常，检查 runs、requests、events 全部回滚，移除故障后同一 key 能正常接受。上述实验未验证真实 broker 投递、数据库在物理断电下的保证、高并发租户或外部 GitHub 发布。

## 6. 设计取舍与练习

1. 两个浏览器标签用相同 key 并发 POST，分别使用相同和不同目标。预测事务提交之后可以断言的行数、状态码及事件数量；写成并发回归测试。不要要求固定哪一个请求胜出。
2. 构造 key 过期后仍可能收到旧请求的情景。如果服务端删除映射后重新接受，如何防止创建第二个任务？比较延长保留期、客户端请求有效期、保留摘要 tombstone 的成本。
3. 在接受事务中插入一个 outbox 表，并模拟 broker 收到记录后投递器退出。写出数据记录与消息的两条不同时间线，说明为什么「只发送一次」不是可以独立验证的本地事务性质。
4. 使用相同 key 但更换 Session 或 Workspace 目标，设计请求摘要和 409 策略；确保不同租户在权限边界内可以各自使用相同 key。
5. 让客户端只收到 seq=2 后断开，再用旧游标重连。说明客户端是否必须具备事件去重能力，以及 seq 不连续时应该怎么处理。

本章解决的是 Run 如何被持久接受与观察，而不是自动保证所有工具恰好执行一次。下一步应建立 Session 分支、单写者、事件语义，再讨论 Worker 资源分配。

[基础资源模型](../01-fundamentals/lifecycle.md) · [Session 持久化](./session.md) · [Runtime Pool](./pool.md)
