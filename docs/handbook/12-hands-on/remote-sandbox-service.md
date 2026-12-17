# 12.19 Remote Sandbox Service：网络边界、可恢复 RPC 与身份校验

12.18 已经把资源创建和销毁从 Agent Harness 循环中分离，在 PostgreSQL 里提交生命周期意图，由独立 Control 副本协调。但是 Worker、Control 与 Provider 仍需要共同挂载执行卷，这限制了 Runtime 与 Sandbox 在不同主机部署的能力，也使模型服务侧直接依赖 Sandbox 内部 SQLite 实现。本节将这条依赖变成网络协议：Runtime 只持有稳定 Provider 身份、资源 ID、Run ID、epoch 与 Operation ID；Provider 独自管理 Journal 和隔离执行环境。

这是在新 schema `agent_remote_managed` 上运行的独立参考实现，复用 PostgreSQL Agent Server 与 Project Harness。它验证多容器和真实 HTTP/TLS 契约、重启恢复和数据库接管，不是 E2B/OpenSandbox 协议的实现或真实跨主机集群。当前 Provider 仍由一份本地持久卷、SQLite Registry、固定测试 executor 组成，Provider 侧存在单机故障域。

## 网络与信任区域

```mermaid
flowchart LR
    U[HTTP / SSE API] --> PG[(PostgreSQL)]
    W[Agent Workers] --> PG
    C[Control Replicas] --> PG
    W --> CAS[(Runtime Manifest CAS)]
    W -->|worker credential / RPC| P[Sandbox Provider Service]
    C -->|control credential / RPC| P
    P --> J[(Provider registry + per-Run Journals)]
    E[Network-disabled fixed executor] --> J
```

Compose 启动两个 Runtime Worker、两个 Control 以及一个 Provider Service。Runtime 与 Provider 共用的是服务网络而不是文件系统：Worker 只挂载 Runtime CAS，Control 和 API 不挂载执行卷，Provider 及 executor 独占 spool。Provider 不在数据库网络上，也没有数据库、模型或对象存储凭据；executor 完全无网络，非 root，rootfs 只读且具有资源限制，也不接收 RPC token。此隔离模型并不意味着每个 Run 都拥有独立容器：当前是一套可信 executor 跑多个逻辑 Journal 的固定算术测试。

Provider 的网络监听独立于 Agent API，支持 TLS 证书与密钥；默认 CLI 不允许明文 HTTP，Compose 在显式声明的内部实验网络上以 `--allow-insecure-http` 启用 HTTP。客户端默认校验 HTTPS 证书，通过 `ssl_context` 可配可信 CA，禁止重定向并关闭环境 HTTP 代理，防止认证头转发给意外目的地。实际部署应配置服务身份、证书轮换、网络策略、速率限制及租户权限，不应直接暴露示例端口。角色 token 由操作者提供且互异；这是可信服务角色认证，不是对每个 Run 的细粒度授权或动态能力 token。持有 Worker token 的可信 Worker 还须依照 PG Run 租约执行调用。

## Provider API：少而明确的命令协议

数据面只暴露经过认证的 `POST /v1/rpc`，使用 JSON v1 envelope。`GET /healthz` 只返回布尔就绪状态，不暴露资源详情。请求包含随机 `request_id`、目标 `provider_id`、method、args；服务返回相同 ID、method、请求规范化摘要和自身 Provider ID。初次 identity 调用发现身份，随后请求固定目标 ID；PG profile 在之后的 Worker/Control 启动时固定预期身份，服务若在相同地址被另一份 Registry 替换，旧客户端拒绝访问。

| Method | 角色 | 关键入参 | 返回 |
| --- | --- | --- | --- |
| identity | Control / Worker | 空参数 | Provider ID |
| lifecycle | Control | resource_id、run_id、claim epoch、create/destroy、预期 Journal ID | 创建 Journal ID 或销毁确认 |
| submit | Worker | resource/run/Journal ID、Run epoch、operation_id、digest、完整 manifest | 持久接收回执 |
| lookup | Worker | resource/run/Journal ID、Run epoch、operation_id | 同一操作回执或确定不存在 |
| cancel | Worker | 与 submit 同样的身份和输入 | 已记录取消状态或原执行结果 |

这是受限 RPC，不支持客户端自选 URL、任意 shell、任意路径读写或递归上传。HTTP framing、Content-Length、最大请求 256 KiB、最大回执 32 KiB、JSON 重复 key、类型、字段集合、Run/Operation scope 都验证，服务只接受已知方法及对应角色；线程并发上限为 32，socket 设定读超时，错误返回固定类别而非堆栈或秘密。它并不实现生产级流量整形、完全的端到端 deadline 或 mTLS，过载可表现为连接中断。HTTPS 由调用方信任链决定；JWT、短期签名的每 Run 授权、撤销与审计仍需后续设计。

输入文件以 12.16 版本化 UTF-8 manifest 的方式通过 RPC 传输，Provider 再校验内容、路径、版本和全量 digest 并交给原 Journal。Worker CAS 与 Provider 没有共享文件系统；结果仍是有界日志及允许的报告 artifact，Runtime 复核原输入摘要并在 PostgreSQL 事务中回收报告。未实现大文件、任意差分、实时字节流或对象存储直传。请求 ID 仅用于关联回执，**不是幂等执行键**；真正的幂等身份仍是 resource ID 或 Operation ID 与输入摘要。

## 连接失败与远端结果未知是不同状态

网络请求可能未抵达，也可能已完成而回执丢失。HTTP socket 超时与短读不能证明操作不存在，不能通过换一个资源来重试。`RemoteDriver` 自身不对有副作用的 RPC 自动重发；Control Plane 复用上一节的持久化 lifecycle intent 机制；Runtime 的新策略只在原调用及随后查询均属于 `TransportUnavailable` 时，提交一个持久化 deferral count，释放当前 Run 租约，下一次 Worker 领取时只查询原 Operation ID（cancel_requested 仍按同键重复取消）。

```mermaid
sequenceDiagram
    participant W1 as Worker A
    participant DB as PG Operation Ledger
    participant P as Remote Provider
    participant W2 as Worker B
    W1->>DB: commit dispatching + immutable input
    W1->>P: submit(operation_id, digest)
    P->>P: journal accept
    Note over P,W1: connection lost before receipt
    W1->>P: lookup same operation_id
    Note over W1,P: provider unavailable
    W1->>DB: defer count + release Run
    W2->>DB: claim higher Run epoch
    W2->>P: lookup same operation_id / original resource
    P-->>W2: same execution_id and result
    W2->>DB: fence + commit result / report
```

网络断开期间每个 Operation 最多持久化 5 次等待 deferral，间隔 1 秒，预算为累计计数，不因某次查询恢复而重置。超过预算转入 `needs_reconciliation`，Operation 标记 unknown，原资源保留。授权拒绝、身份冲突、无效回执、成功查询却确定无记录不会进入该网络重试流程，仍沿用之前的 fail-closed 停放策略；对于收到无效初始回执但随后可取得合法查询回执的情况，以合法的原操作查询为准。未知提交并不因为查询返回空而重新 submit；这个选择可能降低任务成功率，但避免把不可确认的执行当作从未发生。未来如需同键重发，必须验证供应商的线性一致性、幂等冲突和 delayed request 语义。

| 观察到的现象 | 处置 | 不应做 |
| --- | --- | --- |
| create/destroy 回执丢失 | Control 同 intent 重试，claim epoch 增加 | 分配不同 resource ID |
| submit 回执丢失、lookup 返回合法记录 | 原 Journal 接管 | 重发新操作 |
| submit、lookup 均传输不可用 | 有界等待后只查询 | 立即认定未执行 |
| Provider 重启，Registry 仍相同 | 用原 endpoint、身份与租约查询 | 从空目录初始化 |
| Provider 身份被替换、拒绝或查询无记录 | 停放或拒绝 | 切换到新 Provider |
| 资源操作过期 epoch | Provider 拒绝，PG 最终提交再 fencing | 只依赖客户端时间 |

## Provider 适配接口和未解决边界

`ManagedDriver` Protocol 明确 `identity/lifecycle/invoke`，`RemoteDriver` 实现通过网络访问，而 `DriverRegistry` 是本机 Provider 的底层实现。后续对接 E2B 或 OpenSandbox 时应由独立 Adapter 实现稳定创建键、资源发现、身份/Journal 绑定、销毁确认、服务端 fencing 及取消语义。供应商无同键创建/发现或等价 fencing 时，不能直接声称上述恢复保证成立；需要额外操作账本、人工核对和隔离未知资源。本节不引入任何外部供应商凭据或 SDK 版本假设。

## 可复现实验（L4：真实网络、数据库、子进程）

环境 Linux、Python 3.12、OpenSSL、PostgreSQL 16、Docker Compose。标准库 HTTP/TLS 测试可不依赖 PG/Docker：

```bash
python -m unittest discover -s reference -p 'test_remote_sandbox.py' -v
```

9 项测试包括隔离角色认证、超限与恶意格式拒绝、实际远端固定套件和取消、create/submit/destroy 回执丢失、相同地址重启与身份替换、真实 Provider 进程被强制结束后用原目录重启、关联错误/拒绝重定向、可信证书与不可信证书行为，以及显式 HTTP 开关。测试证书由 OpenSSL 临时生成，不进入仓库。

完整独立 Compose 实验（下面值仅用于本机实验，非生产密钥）：

```bash
export AGENT_PG_PASSWORD='demo-only-password'
export AGENT_DEMO_TOKEN='demo-only-token'
export AGENT_PROVIDER_CONTROL_TOKEN='demo-control-token-1234'
export AGENT_PROVIDER_WORKER_TOKEN='demo-worker-token-12345'
docker compose -p agent-remote -f reference/compose.remote-managed.yaml up --build -d --scale worker=2 --scale control=2
docker compose -p agent-remote -f reference/compose.remote-managed.yaml exec -T api python /app/reference/smoke_managed.py
docker compose -p agent-remote -f reference/compose.remote-managed.yaml restart provider
docker compose -p agent-remote -f reference/compose.remote-managed.yaml exec -T api python /app/reference/smoke_managed.py
docker compose -p agent-remote -f reference/compose.remote-managed.yaml exec -T api python -m unittest discover -s /app/reference -p 'test_remote_managed.py' -v
docker compose -p agent-remote -f reference/compose.remote-managed.yaml down -v
```

7 项真实 PostgreSQL 集成测试覆盖正常 Harness、create/destroy 回执丢失、连接中断后接管原执行、重试预算耗尽、确定不存在时不重发、认证拒绝不重试、取消回执丢失恢复。CI 检查 Runtime 和 Provider 没有共同 spool、Provider 没有 PG/模型/CAS 凭据、executor 无网络；通过真实 HTTP/SSE 提交两个并发 Run，验证各自 1/4 到 4/4 的修复和 v2 报告回收，再重启 Provider 服务并重复 smoke。

下一步要实现真正的节点调度与资源位置路由，使用支持对应安全/幂等语义的供应商驱动器，建立每 Run 独立隔离环境与租户权限，并增加真实主机丢失、网络分区、数据恢复实验。当前故障验证限于一台主机的不同进程/容器；Provider 单卷丢失会导致原执行不可恢复，不会偷偷切换为新资源。真实云 Sandbox、对象存储、LLM 与任意项目命令依然需要独立验证。
