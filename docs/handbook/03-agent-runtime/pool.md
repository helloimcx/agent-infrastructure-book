# 3.2 Runtime Pool：多租户 Worker 的调度、租约与接管

> 第二版正文 · 2026-12-14。SQL 为 PostgreSQL 参考设计；本地 SQLite 实验见文末，不代表生产吞吐。

最常见的误解是“一名用户需要一个 Agent 进程”。如果用户只偶尔提交任务，让每个身份永久占用计算资源，系统成本会随注册用户数增长，而不是实际活跃任务数。Runtime Pool 的目标是将任务身份与实际执行单元分离，同时保证每次运行的写入权有明确所有者。

## 1. Worker 到底是什么

| 形式 | 资源边界 | 适用 |
|---|---|---|
| async task / coroutine | 共享进程地址空间 | 可信、I/O 密集型 Harness |
| thread / process pool | 线程或独立进程 | CPU 任务、CLI 兼容、故障隔离 |
| 每任务容器或 VM | 独立执行环境 | 不可信扩展或整 Agent 隔离 |
| Actor activation | 持久身份按事件唤醒 | 长期空闲、事件驱动任务 |

Worker 是调度单位，不一定是操作系统进程。共享 Runtime 可同时驱动多个 Agent Loop，但绝不能把协程当作租户安全边界。Sandbox Worker 则是隔离执行资源的承载者，两种池的数量和生命周期不必一一对应。

## 2. 调度器与执行器

![持久任务领取与接管](/diagrams/runtime-lease.svg)

控制面持久接受 Run 后创建可调度记录。Worker 可自行拉取，也可由调度器选择再推送；两种方式都必须以原子领取作为执行权的依据。消息队列仅用于唤醒或分发，不能独立决定 Run 的权威状态。

至少区分租户公平性、Session 写入冲突、Runtime 可用槽位、模型并发、Sandbox 配额和预算。可先按租户轮询选候选，再在选中的租户内按时间领取。高优先级任务也应有上限和普通任务的最低服务机会。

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

同一个 Run 的 epoch 不能保护另一个 Run 修改同一 Session 或 Workspace。共享资源需要自己的版本条件、单写者租约或分支。向外部工具传递 fencing token 只有在下游真正校验并拒绝旧值时才有效。未参与协议的外部系统仍需要独立幂等或对账。

## 5. 释放 Worker 与等待恢复

运行中遇到用户审批、远端长命令或异步任务时，可以将等待条件、operation ID、关联事件和下一次唤醒条件持久化，释放逻辑 Worker。结果到达后按稳定事件 ID 去重，将 Run 重新变为可领取。旧 Worker 不再继续写入。

这需要处理结果先于 waiting 状态提交的竞争。一个方案是先持久化 inbox，再通过事务判断是否满足当前等待条件；即使回调早到，也能在进入等待后重新读取。不要依赖进程内 Future 作为唯一事实。

## 6. 容量估算与调度指标

假设每秒 5 个任务，平均从接受至终态 120 秒，稳态在途约 600 个 Run。若每个任务平均只占用 20 秒模型请求、50 秒 Sandbox 独占时间，则平均需求分别为 100 模型并发单位和 250 Sandbox 并发单位。以上假设每种资源的累计占用时间可加总，不是实测容量上限。

系统需为突发、重试、长尾和安全余量留出空间。调度看 queue age、活跃 lease、续租失败率、每租户等待、模型并发、Sandbox 库存，而不只是进程 CPU。

## 7. 可复现实验

[持久 Worker 领取实验](../../labs/persistent-runtime.md) 使用 SQLite 文件数据库、独立连接和注入时钟，验证并发领取、进程逻辑重建、租约过期、旧世代提交拒绝、续租与事件原子性。它不实现 Session 级互斥或跨节点高可用。生产 PostgreSQL 的锁与时钟语义参考[SELECT](https://www.postgresql.org/docs/18/sql-select.html)和[时间函数](https://www.postgresql.org/docs/16/functions-datetime.html)。

进一步阅读：[Substrate Actor 与 Worker](../../projects/substrate.md)、[Agent Server](./agent-server.md)、[事件流与重连](./event-stream.md)。

第二版工程补充：[PostgreSQL 与多 Worker 部署](../12-hands-on/postgres-reference.md) 将本章领取协议实现为实际数据库服务，并增加真实行锁竞争与事务回滚测试。
