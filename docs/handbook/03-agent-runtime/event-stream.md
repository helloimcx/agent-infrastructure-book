# 3.6 事件流：网络连接可以消失，任务事实不能消失

> V3 正文 · L1 连续游标、追赶与容量推导；L3 本书固定版本 Agent Server；L4 真实 loopback SSE 重连、确定性客户端缺口与快照测试。后者不代表已部署的分布式事件总线。

R1 已开始修复失败的测试。手机收到 seq=40 后切到后台，几分钟后重连。服务端数据库将历史读到 seq=45；在查询结束与新订阅建立之间，Worker 写入 seq=46（测试通过）。之后再没有新事件。如果我们实现的是「读历史，然后开 WebSocket」，用户可能永远看不到完成。

这不是 SSE 和 WebSocket 谁更好的问题，而是一个经典的**历史与实时订阅之间的丢失更新**。系统必须有权威、可重新读取的事实，以及对「我已经看到了哪里」的精确定义。

## 1. 三类事件、三种持久性

| 事件 | 例子 | 语义 |
|---|---|---|
| Provider 增量 | 模型 token delta、未完成 JSON | 临时传输，不自动成为可执行工具调用 |
| Run 领域事实 | model_completed、tool_requested、tool_completed | 可信系统已确认的状态变化，与持久状态对应 |
| 展示或传输事件 | UI progress、SSE event、WebSocket frame | 对事实的传递或投影，不是权威存储 |

例如收到工具日志中的一行「tests passed」并不代表命令已经退出。只有关联正确 operation、输入版本，通过退出状态和实际验收，再将结果提交，才有资格产生相应的完成事实。把临时展示与持久事实分开，可以降低重连复杂度：若没有保存逐 token delta，重连时以已提交最终消息或明确的快照替代，而非假装能重放每个字符。

定义本书参考事件（L1 全字段，SQLite demo 只实现其中的子集）：

```json
{
  "run_id": "R1",
  "seq": 42,
  "schema_version": 1,
  "kind": "tool_completed",
  "operation_id": "op7",
  "attempt_epoch": 2,
  "payload": {"result_ref": "artifact-9", "exit_code": 0}
}
```

seq 按 Run 聚合递增，必须定义是否密集。本章算法采用 `1,2,3,...` 密集的已提交领域事件序列，组合键 (run_id,seq) 唯一。时间戳用于观测，不代表提交顺序；不同 Run 的 seq 也不可直接比较因果关系。若系统还将某些事件按权限过滤，不能把过滤后不连续的原 seq 直接交给本章客户端：应另设有契约的投影游标、允许明确的跳跃标识，或者推送关联权威 snapshot。

## 2. 提交事实与发送通知不能反过来

若 Worker 先向 WebSocket 推送 succeeded、再保存数据库状态，崩溃可能导致用户看到了一个从来未提交的成功。若在一个事务中同时推进 runs.seq、变更 state、插入领域事件，即使发送失败，事实仍然能重新读取。

固定版本 [RuntimeStore._event 与 finish](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 的做法是：

```python
self.db.execute("UPDATE runs SET seq=seq+1 WHERE id=?", (run_id,))
self.db.execute(
    "INSERT INTO events SELECT id,seq,?,? FROM runs WHERE id=?",
    (kind, epoch, run_id))
```

调用者在同一个短事务中核验 lease、更新权威状态和 event。上一章的 request_key 实验还验证了初始事件插入失败时三张表一起回滚。生产选择 event sourcing 或当前状态表 + 同事务领域事件，要取决于查询模式、数据演进和审计需求；两种模式都不该在提交前宣告不可撤销的事实。

## 3. 订阅竞态怎样消除？

![图 3-8：先读后订阅的缺口与权威追赶](/diagrams/v3-event-catchup.svg)

图 3-8：错误算法在历史查询和订阅之间丢失 46；正确算法即使收到 46，也不能跳过缺失的 41–45，而应从连续游标 40 查权威历史。[查看原图](/diagrams/v3-event-catchup.svg)。

有三种实现策略：

**始终查询权威日志。** 服务端按 seq > cursor 分页有序读取，直至没有更新，再短暂休眠或收到通知后重新读取。通知只是降低轮询延迟的提示，即使丢失通知，下一次查询仍可追赶。适合简单系统；成本主要是查询频率和连接占用。

**先订阅再获取水位。** 建立有界订阅缓冲，读取当前已提交水位 H，重放 (cursor,H]，再消费大于 H 的缓冲。重复项按 ID 去重。若总线本身可能漏投递，只靠该方案仍可能缺失，需周期性核对权威日志；缓冲满应终止并从连续 cursor 重连。不能无限保存慢客户端的全部待发事件。

**持久消息日志。** 保存 broker 的 offset 与 Run seq 关系，并通过原子提交或 outbox 等机制解决 DB 与 broker 的不同步。它可以减少高频轮询，但不能由「Kafka 已收到」推导数据库事实已持久提交。

选择依据不是开发者对传输协议的偏好，而是系统能否在故障窗口内保持权威历史可重读，以及为此所消耗的资源。

### 3.1 最大 seq 不是连续 cursor

设客户端当前连续处理到 40，收到 46。如果立刻更新 cursor=46，下次查询 seq>46 就会永久跳过 41–45。

本章的消费者仅维护连续 cursor C，对已授权的同一 Run 事件 e：

- e.seq ≤ C：重复，忽略；
- e.seq = C+1：按顺序应用，随后推进 C；
- e.seq > C+1：缺口，从 C 重新追赶，不能越过缺口。

这里假定 (run_id,seq) 唯一且同一个 ID 对应不可变内容。若内容相同 ID 却不同，应视为协议损坏；这个最小示例不保存旧事件摘要来检测篡改。

对于真实持久 UI 投影，「应用事件」与「推进游标」也需要原子性或可幂等操作。比如应用 tool_completed 时新增一张结果卡，应用后崩溃但游标未更新；重新接收该事件可能重复创建卡片。用 (run_id,seq) 或 operation_id 作为卡片键，可让再次应用同一事实不会生成新卡片。如果先保存 cursor 后更新 UI 且崩溃，卡片反而永远消失。它是客户端内部的另一个双写问题。

## 4. 读真实 HTTP SSE 路径

[examples/agent_server.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/agent_server.py) 的 GET /runs/:id/events 使用上面第一种方案。

- 根据 Last-Event-ID（优先于 after 查询参数）读取游标，超出当前 seq 返回 HTTP 400。
- 读取持久日志的 seq > cursor，按顺序发送每一项；服务端自身游标表示已经尝试写出的事件，并非证明客户端已经应用。
- 最长等待约两秒，或已经发送到任务终态水位时关闭。连接中断不会自动取消 Run。
- 教学实现每 50ms 轮询一次，使用 ThreadingHTTPServer，本地单用户 Bearer token；没有保留期截断、跨实例总线或完整 Web 生产网关。

示意响应：

```text
id: 3
event: run
data: {"run_id":"<id>","seq":3,"kind":"analysis_started","epoch":1}

id: 4
event: run
data: {"run_id":"<id>","seq":4,"kind":"succeeded","epoch":1}
```

SSE 用空行分隔事件，客户端最后一个已应用的 id 才是恢复位置。浏览器原生 EventSource 的 Last-Event-ID 行为不能代替应用投影的原子性（页面或进程崩溃时应用持久状态可能落后）。双向 WebSocket 适合终端/高频交互，但控制命令仍应经过独立鉴权与幂等协议。一个新审批请求不因为旧 UI 中有按钮而自动被批准。

## 5. 实验：错序 46、真实 SSE 追赶以及保留期

在仓库根目录运行：

```bash
python examples/v3_replay_client.py
python -m unittest discover -s examples -p test_v3_replay_client.py -v
python examples/v3_acceptance_demo.py
python -m unittest discover -s examples -p test_agent_server.py -v
```

Python 3.12.15 的确定性消费者实验：

```json
{
  "cursor_after_gap": 40,
  "replayed": [41, 42, 43, 44, 45, 46],
  "final_cursor": 46,
  "duplicate_applied": false
}
```

四项测试覆盖缺口、重复、跨 Run 的事件拒绝，以及保留期缺口需要快照、禁止快照回退或跨 Run。这个消费者只记录已应用序号，不实现完整前端持久化、认证或浏览器 SSE parser。

两个不同层次的实验互为补充：上一章使用真实 HTTP 读取了已接受的 Run，最终 seq=1..4；请求携带游标 2 时真实 SSE 返回 [3,4]。既有 server 测试还覆盖游标 9 超水位 HTTP 400、旧 lease 无权提交完成；这些证明当前 demo 的数据库追赶和 HTTP 路径，而非跨实例通知丢失后全部恢复。46 错序来自合成流，用于证明客户端算法，而不是模拟某个供应商服务实际故障。

### 5.1 慢客户端和保留期

假设系统仅保留当前 Run 的 seq=45..50，而客户端连续 cursor=40。它缺少 41..44，服务端不能谎称当前收到的 45 是合法下一项。应返回 NEED_SNAPSHOT（具体 HTTP 状态和错误 body 由协议约定），快照应包含 Run 状态、产物引用、保留边界及确定的 seq=50；安装后从 51 继续。

在 snapshot 的状态和水位之间也有竞态。如果状态来自事务之后、seq 来自事务之前，客户端可能重复应用变化；反向不一致会永久跳过事实。快照需要同一个权威事务或明确的版本验证。若某些历史已按保留策略删除，不承诺原样重放；应提示用户历史范围。

假设一个客户端每秒收到 100 条、每条 2 KiB 的展示事件，消费只有 40 条/s，持续一分钟，那么积压至少 (100−40)×60=3600 条，净负载约 7 MiB（不含容器和连接开销）。有 1000 个独立慢客户端就是约 7 GiB 负载。示例为假设算术，不是压测。对重要领域事件失速时可断开并从连续 cursor 追赶；对临时 delta 可合并或丢弃并明确重建边界，大日志使用独立 artifact/execution cursor。

## 6. 练习

1. 将消费者修改成只保留最大 seq，跑缺口测试并解释失败。再设计允许稀疏 seq 的协议，明确什么是合法的缺口。
2. 给定 cursor=40、retained oldest=45、snapshot seq=50，画出安装 snapshot 的时序，说明并发产生 51 时不遗漏的条件。
3. 将投影卡片与 cursor 分两个事务，注入应用完成但游标未写入的故障。使用唯一键或单事务使重复投递安全。
4. 为服务设计有限缓冲，列出内存上限、最大日志大小、断开条件、重连退避和慢消费者观测指标。计算 1000 条 SSE 每 50ms 查询一次意味着何种数据库 QPS，再提出批量读取或通知唤醒方案。

实时 UI 的基础不是「连接不断」，而是已提交事实可以重读、处理进度连续可解释、资源占用有界。接着要解决的是：当成千上万个 Run 都有这些约束时，如何让 Worker 和执行环境安全地共享资源。

[上一章：Session](./session.md) · [Runtime Pool](./pool.md) · [Sandbox](../04-agent-sandbox/)
