# 3.2 Runtime Pool：多租户 Worker 的调度、租约与接管

> V3 正文 · 在 2026-12-22 深化版上修订。本机实际进程接管实验为 L4；架构、容量与公平调度为设计推演（L1）；PostgreSQL 官方文档为 L2，源码剖析固定到仓库提交 `937e9f3`（L3）。本地 SQLite 和 PostgreSQL 集成实验有各自的验证边界，不能代表生产吞吐。

最常见的误解是“一名用户需要一个 Agent 进程”。如果用户只偶尔提交任务，让每个身份永久占用计算资源，系统成本会随注册用户数增长，而不是实际活跃任务数。Runtime Pool 的目标是将任务身份与实际执行单元分离，同时保证每次运行的写入权有明确所有者。此前 R1 的各个独立教学切片已验证[持久接受](./agent-server.md)、[版本化 Session](./session.md) 和[连续事件重放](./event-stream.md)；本章从任务规模和旧执行者复活的反例继续，解决谁有资格推进 Run。

## 1. Worker 到底是什么

| 形式 | 资源边界 | 适用 |
|---|---|---|
| async task / coroutine | 共享进程地址空间 | 可信、I/O 密集型 Harness |
| thread / process pool | 线程或独立进程 | CPU 任务、CLI 兼容、故障隔离 |
| 每任务容器或 VM | 独立执行环境 | 不可信扩展或整 Agent 隔离 |
| Actor activation | 持久身份按事件唤醒 | 长期空闲、事件驱动任务 |

Worker 是调度单位，不一定是操作系统进程。共享 Runtime 可同时驱动多个 Agent Loop，但绝不能把协程当作租户安全边界。Sandbox Worker 则是隔离执行资源的承载者，两种池的数量和生命周期不必一一对应。

### 1.1 一个进程究竟服务多少用户？

设系统有租户 A、B，两个租户各有多个 Session。用户不在线时 Session 仍然存在，但没有理由分配专属 OS 进程。一次请求被接受为 Run，在允许的并发范围内领取一个逻辑 Worker；模型返回后，该 Worker 将工具调用发送到独立 Sandbox。模型、工具等待和 Agent 的持久状态占用不同的资源。

![多个租户共享 Runtime，但分别使用隔离执行环境；Session 与 Run 保存在控制面](/diagrams/runtime-pool-topology.svg)

图 3-4：共享可信 Runtime 参考拓扑。两个进程只是示意；Worker 槽位不等于 OS 线程，Sandbox 不一定与 Run 一一对应。实线是请求或调用路径，数据库保存权威状态。 [查看原图](/diagrams/runtime-pool-topology.svg)

注意图中的四类身份：

| 对象 | 示例 | 何时创建、回收 | 谁拥有权威状态 |
|---|---|---|---|
| Session | S-A1 | 用户长期交互；删除或归档时结束 | Session Store |
| Run | R-A1 | 接受一次任务时创建、终态后归档 | Run Store |
| Attempt | R-A1 / epoch=2 | 每次领取开始，丢租约或结束即失效 | Run Store 的世代与事件 |
| Sandbox | X-A1 | 创建、认领、暂停或回收按资源策略执行 | Sandbox Manager / Provider |

假设一名用户连续发来两条消息。串行策略应在 Session 级排队，而不是为每条消息启动一个互相覆盖的 Worker。如果允许独立分支，则各 Run 应绑定其基线 Session 版本，并在会话合并或 Workspace 发布时比较版本。一个用户、一个 Session、一个 Worker、一个 Sandbox 不是四种名称指向同一实体。

### 1.2 共享进程中怎样组织异步 Worker

可以将逻辑 Worker 实现为一个异步调度槽：从权威队列领取 Run，加载快照，驱动 Harness 到下一处持久边界，释放槽位或继续。每个进程内共享连接池、模型客户端与只读工具定义；每个 activation 独立持有租户上下文、Run ID、Attempt、取消令牌、预算及短期资源授权。不要把当前会话放进跨请求可写的全局对象，否则并发切换会导致串租户。

可信代码卡住整个事件循环时，一个 Worker 的错误可能拖累进程内其他 Run。CPU 密集工作下沉到进程池；不可信命令下沉到 Sandbox；长期阻塞的第三方 CLI 采用独立进程，并将进程退出与 Run 终态分开。异步只改善等待期间的利用率，不创造 CPU 或模型额度。

一个可实现的 Worker 主循环如下（伪代码，不是现有适配层）：

```python
while accepting:
    lease = claim_with_admission()
    if lease is None:
        await wait_for_wakeup_or_poll()
        continue
    try:
        state = load_checkpoint(lease.run_id)
        await drive_until_durable_boundary(state, lease)
    except LostLease:
        stop_local_activation()  # 不据此推断远端操作已取消
    finally:
        release_local_slot()
```

claim 与执行不能包在一个数据库事务里。模型可能等待几十秒、命令可能等待数分钟；这些时间若持有行锁，会阻塞接管、取消和进度写入。续租机制应与 activation 生命周期关联；当活性检测失败时停止后续发起操作，并靠权威 fencing 拒绝旧写入。

## 2. 调度器与执行器

![持久任务领取与接管](/diagrams/runtime-lease.svg)

图 3-5：领取与接管的逻辑边界；运行资格由权威存储判定，不由本地线程是否仍在运行判定。

控制面持久接受 Run 后创建可调度记录。Worker 可自行拉取，也可由调度器选择再推送；两种方式都必须以原子领取作为执行权的依据。消息队列仅用于唤醒或分发，不能独立决定 Run 的权威状态。

至少区分租户公平性、Session 写入冲突、Runtime 可用槽位、模型并发、Sandbox 配额和预算。可先按租户轮询选候选，再在选中的租户内按时间领取。高优先级任务也应有上限和普通任务的最低服务机会。

### 2.1 多资源准入和公平性不是 FIFO

队首的 A 用户任务可能需要 GPU 沙箱，但此刻只有普通 Sandbox 可用。如果全局 FIFO 只看队首，后面的 B 用户即使可运行也会空等；反过来无限跳过 A，又可能使 A 永远没有机会。推荐先按能力与租户选候选集合，再根据可用资源和等待年龄选中一个 Run。

实际可将控制面拆为三层：租户级公平（轮转、权重或额度）、资源匹配（环境类型、并发限额、预算）、原子领取（Run 状态 CAS/锁）。公平计数必须由可信控制面更新，不能只依赖每个 Worker 的本地计数。在一个事务中预留本地的并发槽和预算、写入 Run 的领取事件；涉及远端 Sandbox 时先持久化预约意图，再由资源管理器分配和对账。只有权威证据确认未创建或原资源已回收，才释放对应预约；结果未知时仍保留容量占位，等待[生命周期对账](../04-agent-sandbox/lifecycle.md)，不能把超时当作失败，也不能把失败的 allocation 当成 running。

例如 A 有 100 个待跑、B 有 1 个待跑，四个空槽。按每租户最大 2 个活跃任务准入，则 A 先获 2 个，B 获 1 个，其余槽可按明确的借用和回收规则使用。仅以 `ORDER BY created_at` 领取时，A 的积压可能占满四槽。这里的目标是展示策略的不同，而不是假定所有业务都应平均分配；实时任务、付费档位和长任务会改变权重。

## 3. 从数据库实现领取协议

一个生产化设计通常需要 runs 表的 status、worker_id、epoch、lease_until、available_at 与 session_id；run_events 保存同一 Run 内单调 seq；Session head 持有版本或独立租约。

PostgreSQL 的 FOR UPDATE SKIP LOCKED 适合多消费者领取队列式数据，它不提供一般意义的一致视图，不能用跳过锁行的结果作为总库存。下面只展示单个 Run 的领取，不实现公平性或 Session 级锁：

```sql
WITH candidate AS (
  SELECT id FROM runs
  WHERE status = 'queued' AND available_at <= clock_timestamp()
  ORDER BY available_at, id
  FOR UPDATE SKIP LOCKED LIMIT 1
)
UPDATE runs r
SET status = 'running', worker_id = :worker,
    epoch = epoch + 1,
    lease_until = clock_timestamp() + interval '30 seconds'
FROM candidate c WHERE r.id = c.id
RETURNING r.id, r.epoch, r.lease_until;
```

实际需要让所有权变更与领取事件在同一事务提交。续租、追加权威事件与完成操作均须检查 epoch、worker_id、当前状态与 lease 是否有效。例如：

```sql
UPDATE runs SET lease_until = clock_timestamp() + interval '30 seconds'
WHERE id = :id AND worker_id = :worker AND epoch = :epoch
  AND status = 'running' AND lease_until > clock_timestamp()
RETURNING lease_until;
```

若没有返回记录，Worker 失去当前写入资格。时间应由权威存储或一致的租约机制决定，不能让不同 Worker 自己判断同一时间边界。PostgreSQL 的 now() 是事务开始时间，长事务中不适合将其误用为即时过期判断。生产事务应短小，并明确数据库时钟与故障模型。

## 4. Lease 与 Fencing 的区别

Lease 表示持有者在期限内拥有执行资格，Fencing token 是每次新领取时递增的世代。假设 A 获得 epoch=1，发生网络分区，租约过期后 B 获得 epoch=2。A 恢复后即使还在运行，也不能推进权威 Run 状态。

将这个条件具体化：令权威行 r 的状态为 (state, worker, epoch, expiry)，提交者持有 L=(run_id,worker,epoch)，在取得权威写锁后读取当前时间 t。一次普通运行提交的必要条件是：

```text
r.id = L.run_id
and r.state = running
and r.worker = L.worker
and r.epoch = L.epoch
and t < r.expiry
```

每次成功领取增加 epoch，不复用旧值。expiry 到达时即使尚无接管者，也应拒绝已过期凭证；成功续租必须在有效期内通过同一条件。检查和写入需在同一个原子边界，避免检查完成后新 owner 接管再被旧 owner 覆写。不要将这个谓词作为跨外部服务的全局事务锁。

同一个 Run 的 epoch 不能保护另一个 Run 修改同一 Session 或 Workspace。共享资源需要自己的版本条件、单写者租约或分支。向外部工具传递 fencing token 只有在下游真正校验并拒绝旧值时才有效。未参与协议的外部系统仍需要独立幂等或对账。

![A 的续租窗口过期，B 取得下一代 lease；远端结果需要独立对账](/diagrams/runtime-pool-fencing-timeline.svg)

图 3-6：接管时序（设计推演）。在 t=18 的外部副作用与 t=30 的租约到期之间，远端可能早已执行，但本地没有回执。B 有当前写入权不等于有重新发送同一个操作的权利。 [查看原图](/diagrams/runtime-pool-fencing-timeline.svg)

需要区分三个失败窗口：

| 时间窗口 | 权威数据库 | 远端 | 新 Worker 应如何做 |
|---|---|---|---|
| 工具意图未提交 | 无已接收的操作记录 | 按协议不应收到调用 | 从已提交检查点重新决策 |
| 意图已提交、回执未知 | 原 operation ID 已保存 | 可能未到达、执行中或完成 | 查询同一 ID；未知则停放 |
| 回执已提交 | 有明确终态 | 可用已保存证据 | 恢复 Harness，不再直接发起操作 |

第二行是分布式系统最棘手的窗口。仅在能够证明远端未执行或供应商保证同一幂等键不会重复创建副作用时，才考虑原操作重试；其他情况保持未知。接管设计没有“恰好一次”的魔法。

### 4.1 对照真实参考代码

本书 [PostgreSQL 实现（固定版本）](https://github.com/helloimcx/agent-infrastructure-book/blob/937e9f35a5fee483501cf486796d56233fb73f5a/reference/pg_store.py#L105-L151) 中，`claim` 在数据库事务内挑选 queued 或已过期 running 的任务，增加 epoch，再写 claimed 事件。关键在于 `_owned` **先锁行，再读当前数据库时间**：等待锁自身就可能跨越 expiry。假设 A 在 t=29.9 秒开始请求，直到 t=30.1 秒才拿到锁；如果使用请求发起时刻或事务开始时间检查，就可能把已经过期的 A 误判为合法。

`renew`、`append` 与 `finish_task` 调用同一所有权检查；`finish_task` 更新结果与事件在同一事务，事件插入失败则结果提交回滚。这个实现针对纯计算参考服务，没有公平性、Session 或远端工具账本。不能直接将过期的非幂等外部操作无条件改回 queued。详见[12.11 PostgreSQL 多 Worker 实验](../12-hands-on/postgres-reference.md)。

## 5. 释放 Worker 与等待恢复

运行中遇到用户审批、远端长命令或异步任务时，可以将等待条件、operation ID、关联事件和下一次唤醒条件持久化，释放逻辑 Worker。结果到达后按稳定事件 ID 去重，将 Run 重新变为可领取。旧 Worker 不再继续写入。

这需要处理结果先于 waiting 状态提交的竞争。一个方案是先持久化 inbox，再通过事务判断是否满足当前等待条件；即使回调早到，也能在进入等待后重新读取。不要依赖进程内 Future 作为唯一事实。

一个可能的竞态：Worker A 发出 O1；工具在 100ms 后完成，但 A 仍在写 checkpoint。回调不能仅检查当前 Run 是否已经 waiting，否则早到回执会被丢弃。先用 `operation_id + provider_event_id` 记录有权限且去重的事件，再由事务核对当前等待条件；进入等待时同样要检查 inbox。多个通知重复到达，只应使合法的 waiting → ready 转换发生一次。

等待时间不等于计算时间。用户审批可能持续数日，Runtime activation 完成持久交接后可以释放。在远端命令仍运行时，Sandbox 可能仍需保留；模型请求完成后模型并发槽可释放。不要为了省一个槽同时回收仍承载未确认操作的 Sandbox。

## 6. 容量估算与调度指标

假设每秒 5 个任务，平均从接受至终态 120 秒，稳态在途约 600 个 Run。若每个任务平均只占用 20 秒模型请求、50 秒 Sandbox 独占时间，则平均需求分别为 100 模型并发单位和 250 Sandbox 并发单位。以上假设每种资源的累计占用时间可加总，不是实测容量上限。

![同一到达率下，任务在途数、模型并发和 Sandbox 并发是三个不同的资源量](/diagrams/runtime-pool-capacity.svg)

图 3-7：Little 定律的示例估算（非实测）。假定稳定到达率 5 Run/s，停留时间使用长期平均值；模型与 Sandbox 可重叠占用，三行不能累加。 [查看原图](/diagrams/runtime-pool-capacity.svg)

如果模型供应商仅允许 80 个同时请求，在平均 20 秒模型占用和其他约束均不成为瓶颈的理想条件下，模型侧的稳态吞吐上界约为 4 Run/s，比 5 Run/s 的到达率低。积压近似以 1 Run/s 增长，增加本地 Worker 只会让更多任务等待模型槽。若平均 Sandbox 占用从 50 秒增加到 100 秒，保持 5 Run/s 则需要平均 500 个保留环境，而不要求翻倍模型并发。

系统需为突发、重试、长尾和安全余量留出空间。调度看 queue age、活跃 lease、续租失败率、每租户等待、模型并发、Sandbox 库存，而不只是进程 CPU。

### 6.1 根据指标定位瓶颈

| 观察 | 优先调查 | 不要先做 |
|---|---|---|
| queue age 上升，活跃 lease 低 | 候选筛选、资源匹配、领取错误 | 扩大模型输出预算 |
| 模型并发到顶，Runtime CPU 低 | 模型限流、平均请求时长、负载拆分 | 增加 Worker 进程数 |
| Sandbox 库存耗尽，模型闲置 | 环境保留时间、回收、资源预约 | 强制删除未知操作所在环境 |
| 续租失败率或旧 epoch 写入拒绝上升 | Worker 暂停、数据库锁、时钟与续租间隔 | 放宽 fencing 校验 |
| 程序运行完成但交付率下降 | 外部响应、回执核对、终态定义 | 将 execution success 当成任务成功 |

压测应同时记录外部请求及队列的实际到达分布、p95 等待和服务时间分布，分别验证空闲、饱和、突发和接管故障。仅凭均值的容量公式不能预测尾延迟。

## 7. 可复现实验

[持久 Worker 领取实验](../../labs/persistent-runtime.md) 使用 SQLite 文件数据库、独立连接和注入时钟，验证并发领取、进程逻辑重建、租约过期、旧世代提交拒绝、续租与事件原子性。

### 7.1 从源代码走完一次接管

打开 [固定版本测试](https://github.com/helloimcx/agent-infrastructure-book/blob/937e9f35a5fee483501cf486796d56233fb73f5a/examples/test_persistent_runtime.py)，从 `test_takeover_after_reopen` 入手。时钟是可控的数字，不必真实等待 10 秒：

| 注入时钟 | 操作 | 事件或拒绝 |
|---|---|---|
| 100 | 提交 R1，A 领取（TTL=10） | queued, claimed(epoch=1) |
| 100 | A 记录 progress | progress(epoch=1) |
| 110 | 第二个 Store/连接 B 领取 | claimed(epoch=2) |
| 110 | A 再 append/renew/finish | 全部 LostLease，无成功事件 |
| 110 | B 完成 | succeeded(epoch=2) |

```bash
python3.12 -m unittest discover -s examples -p 'test_persistent_runtime.py' -v
```

另外一项测试通过两个线程、两个连接与 Barrier 制造同时领取，要求只能有一个获胜者。事件失败回滚测试注入 SQLite trigger，确保 failed commit 不会留下 succeeded 状态却没有相应事件。SQLite 使用 BEGIN IMMEDIATE 的写锁，因此这里只验证互斥和事务契约；PostgreSQL 的行级并发由工程实践章的独立数据库测试验证。
该 SQLite 实验不实现 Session 级互斥或跨节点高可用。生产 PostgreSQL 的锁与时钟语义参考[SELECT](https://www.postgresql.org/docs/16/sql-select.html)和[时间函数](https://www.postgresql.org/docs/16/functions-datetime.html)。

### 7.2 真进程退出与存活旧执行者是两种不同实验

在 `examples/test_worker_process_recovery.py`（[固定基线](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/test_worker_process_recovery.py)）中，子进程先持久写入 epoch=1 及 before_crash，再向父进程报告就绪。测试一实际 kill 子进程，从另一进程用注入时钟 110 领取同一 Run；测试二保留旧进程，等待接管完成后让它恢复并尝试提交 stale，必须收到 LostLease。测试三则通过真实 `agent_worker.py` CLI 读取现有数据库并完成纯计算任务。

```bash
python3.12 -m unittest discover -s examples -p 'test_worker_process_recovery.py' -v
```

本机 Python 3.12.15 实跑 3 项通过；前两个用例的持久事件序列：

```text
1  queued
2  claimed        epoch=1
3  before_crash   epoch=1
4  claimed        epoch=2
5  analysis_started
6  succeeded      epoch=2
```

最终状态 succeeded、epoch=2、结果 words=3；旧执行者恢复不生成另一条成功事件。这里是真实本机进程而非线程模拟，租约时间是注入的，不代表生产 NTP/数据库时间、分布式故障检测延迟或多节点吞吐。也因为纯计算没有外部写入，才能在接管边界重新驱动计算。下一章 [Durable Execution](./durable-execution.md) 以及 [分离式远程执行的进程故障实验](./separation.md) 将说明为什么远端操作不能照此无条件重启。

## 8. 练习

1. 修改 lease 条件使 expiry==t 仍有效；运行现有过期测试，解释为什么两个领取世代可能同时认为自己有资格。
2. 两个任务属于同一个 Session 但不同 Run，各有 epoch=1。设计用 head/revision 防止历史覆盖的联合提交协议。
3. 将假设到达率从 5 提至 8 Run/s，保持模型占用 20 秒、额度 80。计算稳态积压速度，提出 admission 和限流，而不是仅增加 Worker。
4. 为一次持续 10 分钟的工具操作设计等待与再领取边界。区分可释放的逻辑 slot、仍在运行的 Sandbox、待确认的外部 operation。

进一步阅读：[Substrate Actor 与 Worker](../../projects/substrate.md)、[Agent Server](./agent-server.md)、[事件流与重连](./event-stream.md)。

第二版工程补充：[PostgreSQL 与多 Worker 部署](../12-hands-on/postgres-reference.md) 将本章领取协议实现为实际数据库服务，并增加真实行锁竞争与事务回滚测试。
