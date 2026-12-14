# 12.11 PostgreSQL 与多 Worker：从单机实验到可部署服务

前面的 SQLite 实验通过单文件写事务保证状态一致性。它适合验证机制，但不应直接将该文件放到多个机器共享的网络文件系统上，宣称完成分布式调度。本章实现一个独立的 PostgreSQL 参考服务：API、数据库迁移、Worker 分别运行，允许多个 Worker 通过数据库竞争领取持久任务。

![PostgreSQL 参考服务](/diagrams/postgres-reference.svg)

## 1. 为什么数据库队列能够成为第一版控制面

在中小规模任务系统中，可以先使用事务数据库作为权威状态与领取队列，而不是同时引入消息系统、锁服务与状态数据库。提交任务时，唯一请求键、Run 与 queued 事件在同一个事务提交；领取时锁定候选 Run；结束时在同一事务保存结果和 succeeded 事件。

本章仍是单用户教学服务，只有纯计算 analyze 工具。不接真实模型或 Sandbox，不实现 Session 互斥、租户公平性、外部操作幂等及多区域数据库。此前独立模型用量和远端执行账本暂不迁入 PostgreSQL，后续需要明确统一的 schema 和契约，不能把三个演示数据库直接拼接。

## 2. 数据模型与幂等提交

| 表 | 权威事实 |
|---|---|
| runs | 请求键、目标、状态、领取者、epoch、expiry、seq、审批与结果 |
| run_events | 每个 Run 内唯一递增的 seq、事件类型及 epoch |

请求键有唯一约束。INSERT ... ON CONFLICT DO NOTHING 返回空时，在 READ COMMITTED 的下一条语句读取已经提交的获胜记录；若目标或审批选项不同，则返回冲突。同一请求键重复提交不会重复写 queued 事件。

每个状态改变持有对应 Run 的行锁，更新 seq 后插入事件。若事件插入失败，整个事务回滚，状态、结果与序号不会分离。SSE 从事件表按 cursor 读取；连接关闭不取消任务。

## 3. 多 Worker 领取

核心 SQL：

```sql
SELECT id FROM runs
WHERE state = 'queued'
   OR (state = 'running' AND expiry <= clock_timestamp())
ORDER BY created_at, id
FOR UPDATE SKIP LOCKED
LIMIT 1;
```

领取者在同一事务更新 worker、epoch、expiry 和 claimed 事件。SKIP LOCKED 跳过已经被其他事务锁住的候选，允许继续处理不同 Run；它不提供严格 FIFO、公平性或一致库存视图。排序与部分索引只是初始设计，生产应测量实际查询计划、表膨胀、热点及连接数。

旧 Worker 可能阻塞在行锁上，等待结束时租约已经过期。因此续租、追加事件、完成与失败操作均先取得行锁，再用数据库 clock_timestamp() 检查真实期限和 epoch。避免用事务开始时间 now() 误判仍在有效期内。时间权威仍依赖数据库主机时钟与故障切换策略；不能因此推断跨区域时钟安全。

参考 PostgreSQL 官方 [SELECT 锁定子句](https://www.postgresql.org/docs/16/sql-select.html)、[显式锁](https://www.postgresql.org/docs/16/explicit-locking.html) 与[时间函数](https://www.postgresql.org/docs/16/functions-datetime.html)。

## 4. Compose 部署

在仓库根目录生成仅用于本地演示的随机密码与 API token：

```bash
export AGENT_PG_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(24))')"
export AGENT_DEMO_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(24))')"
docker compose -f reference/compose.yaml up --build -d --scale worker=2
```

Compose 包含 PostgreSQL 16、一次性 init、API 与可横向扩展 Worker。数据库健康检查通过后运行 init；init 成功退出后 API 和 Worker 才启动。应用镜像采用非 root 用户；仅 API 端口绑定宿主 127.0.0.1，数据库不发布宿主端口。应用容器内部 API 监听所有接口以便端口映射。当前服务仍只有单用户 token，Compose 内部网络不是租户安全边界。不要暴露到公网，不要使用生产数据库或把环境变量秘密提交到 Git。

运行端到端检查：

```bash
docker compose -f reference/compose.yaml exec -T api python /app/reference/smoke.py
```

使用 [原 Run API](../../labs/agent-server.md) 的 curl 示例也可以提交任务、审批、取消、查询与重连。预期固定文本 one two three 返回 words=3。真实数据库集成测试：

```bash
docker compose -f reference/compose.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_pg_store.py' -v
```

测试会创建随机命名的专用 schema，结束后删除该 schema；只应在独立测试数据库运行。CI 使用真实 Compose 数据库和两个 Worker 容器执行 smoke 及数据库测试，不使用模拟 SQL。

停止容器并保留持久卷：

```bash
docker compose -f reference/compose.yaml down
```

仅在明确不再需要数据时执行 down -v，它将删除该项目的数据库卷。重新启动已有卷必须使用原数据库密码；修改 PostgreSQL 容器环境变量不会自动重设已有数据库角色密码。镜像标签目前固定主版本/系列而非内容 digest，Python 驱动固定版本，完整依赖锁定和镜像供应链验证仍待实施。

## 5. 真实验证边界

九项数据库测试覆盖并发幂等提交、独占领取、锁行跳过、过期接管与 fencing、续租、事件失败回滚、审批与取消竞争、过期取消清理和真实 HTTP/SSE/Harness。接管测试通过管理连接显式设置过去的 expiry，避免等待真实长租约；数据库行锁、事务与独立连接均为真实 PostgreSQL。

Worker 当前只运行无外部副作用的文本计数。因此过期 cancel_requested 可以清理为 canceled；这个规则不能复制到真实远端命令。没有消息 outbox、持久 checkpoint、模型用量账本和远端 Operation Ledger 的统一实现，也没有 PostgreSQL 主从故障转移、Kubernetes 或 Linux 5.15 集群测试。API 连接为逐请求建立，未加生产级连接池、TLS、限流和故障错误映射。

下一阶段应将 Profile、Usage Ledger、Operation Ledger 和 Workspace 引用迁移到统一事务模型，然后建立受控模型与 Sandbox 的组合执行链路。先保持故障语义正确，再优化并发与吞吐。

后续：[第 12.12 章统一 Cloud Agent](./unified-agent.md) 已实现固定两轮模型与探测的统一事务模型及独立 Compose 入口。通用长任务及真实供应商仍需验证。
