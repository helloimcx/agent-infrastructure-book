# 12.20 Multi-node Sandbox Scheduler

上一章把 Provider 放到独立网络服务中，但只有一个 Provider registry。现在引入多个独立的 registry 与执行环境，让 Runtime Worker 不必知道 Run 将在哪里被执行。调度和执行恢复是不同的责任：**新资源可以选择可用节点，已经绑定的资源不能因为节点失联而被自动迁移或重新执行。** 本章的可运行实现位于 reference/cluster_*，保留原有单节点 Profile。

## 从单节点到集群控制面

```mermaid
flowchart LR
  A[Run API] --> DB[(PostgreSQL)]
  W[Runtime Worker Pool] --> DB
  C[Control Worker Pool] --> DB
  M[Health Monitor Pool] --> DB
  W --> R[固定资源路由]
  C --> R
  R --> PA[Provider A]
  R --> PB[Provider B]
  M -. 认证探测 .-> PA
  M -. 认证探测 .-> PB
  PA --> SA[Spool A / Executor A]
  PB --> SB[Spool B / Executor B]
  W --> CAS[(Manifest CAS)]
```

API 不持有节点令牌；Runtime Worker 和 Monitor 持有 worker 角色令牌，Control Worker 持有 control 角色令牌。两个 Provider 各自拥有独立的持久 registry 与 spool 卷，执行器没有网络、数据库凭据或模型密钥。CAS 仍由 Runtime 管理，Provider 通过有限 manifest RPC 收发内容。Compose 在同一宿主机上模拟两个逻辑节点，网络及存储边界不等于独立物理主机故障域。

## 注册、身份与容量

节点由受信任的操作者在启动配置中声明，不能由模型或 Run 动态指定。每个配置包含 node_id、URL、capacity；init 通过认证 RPC 查询实际持久 Provider 身份，拒绝重复 registry，再将配置写入独立 PostgreSQL schema。重启时必须匹配已注册的 inventory；数据库触发器禁止改变节点配置或资源 node_id。这里没有实现服务发现、动态扩容或节点替换流程。

| 数据 | 权威来源 | 生命周期 |
|---|---|---|
| Run、操作账本和 Workspace | PostgreSQL | 与 Runtime Worker 无关 |
| node_id、URL、capacity、provider_id | sandbox_nodes | 初始化后固定 |
| resource_id、Run、node_id、sandbox identity | sandbox_resources | 分配后固定路由；销毁确认前占容量 |
| 远端执行 receipt | 原节点独立 registry | 以 operation_id 查询 |
| 健康状态与 probe epoch | sandbox_nodes | 短期、可过期 |

在准备新的测试操作时，若 Run 还没有绑定可用的 Sandbox，调度器先持有 Run 记录锁，再持有全局 sandbox_config 锁并按节点 ID 顺序锁住 inventory。使用数据库时钟排除不健康、过期、未探测或已隔离节点，统计 provisioning、ready、draining 三类资源占用；在全局容量和节点容量的共同约束内选择当前占用率最小的节点。占用率相同时按历史分配数量、节点 ID 排序，使选择确定。资源意图与节点绑定在一个事务提交之后，Control Worker 才能调用远端创建接口。没有可用容量则延迟领取，不在事务中执行 RPC。

全局锁适合教学实现，能让多个 Runtime Worker 的容量检查和写入串行化；它不是大规模集群调度方案。分片准入、配额、拓扑约束和公平队列需要独立设计与基准验证。

## 健康不是资源死亡证明

每个 Monitor 使用 PostgreSQL 的 FOR UPDATE SKIP LOCKED 领取待探测节点，写入 probe worker、epoch 和 expiry 后提交。随后在事务外通过受控 HTTP/TLS 请求验证原 Provider identity。确认结果再次校验领取者、epoch 与数据库时间；过期监控者的结果不能覆盖新结果。实验探测周期为 1 秒、健康有效期 8 秒、探测领取有效期 15 秒；网络调用超时为 3 秒。这些不是生产 SLA。

| 观测状态 | 新分配 | 已绑定资源 |
|---|---|---|
| healthy 且未过期 | 有容量时允许 | 原节点调用 |
| unknown / stale / unavailable | 禁止 | 保持绑定；未发起的操作等待 |
| quarantined（身份或协议不符） | 禁止 | 拒绝该路由，不信任替换后的 registry |

健康记录不能证明下一个调用一定成功。在确认健康后到实际 RPC 发送之间仍可能发生节点故障，因此 RPC 本身也校验持久 Provider identity，并复用上一阶段的 operation ledger、请求参数摘要和受限断线恢复机制。

## 故障窗口：只恢复到原节点

```mermaid
sequenceDiagram
  participant W as Runtime Worker
  participant D as PostgreSQL
  participant A as Provider A
  participant B as Provider B
  W->>D: 领取 Run / 读取固定资源绑定 A
  W->>A: submit(operation_id)
  A--xW: 响应丢失
  Note over A,D: Monitor 发现 A 不可达，停止新增分配
  W->>D: 保留待查询操作 / 有界延迟
  Note over B: 新 Run 可分配 B，不承担 A 的未知操作
  W->>A: 原 registry 恢复后 lookup(operation_id)
  A-->>W: 原 execution receipt
  W->>D: 确认结果、版本化产物、checkpoint
```

资源的节点 ID 和远端 registry ID 必须一致。已有 ready 资源在节点健康不足时返回 waiting_node 并停放尚未派发的操作；已经 dispatching、running 或 unknown 的操作只能查询原节点。若原节点失联，沿用有限 transport deferrals；耗尽后进入人工核对状态，而不是借由其他节点重新 submit。节点恢复后若 registry identity 不同，需隔离而非覆盖绑定。

Run 失败、取消或成功也不代表远端资源已销毁。只有在不存在未决执行时才进入 draining，Control Worker 健康后尝试销毁；只有原节点的可信确认才能将资源置为 destroyed 并释放容量。长期离线资源将占用容量，需要运维介入；本实验不提供强制忘记资源的入口。

## 可重复的实验

从仓库根目录启动（仅隔离本地开发环境允许明文 HTTP；生产环境须使用认证 TLS，秘密不要提交仓库）：

```bash
export AGENT_PG_PASSWORD=lab-password AGENT_DEMO_TOKEN=lab-api-token
export AGENT_NODE_A_CONTROL_TOKEN=lab-node-a-control-123456
export AGENT_NODE_A_WORKER_TOKEN=lab-node-a-worker-1234567
export AGENT_NODE_B_CONTROL_TOKEN=lab-node-b-control-123456
export AGENT_NODE_B_WORKER_TOKEN=lab-node-b-worker-1234567
docker compose -f reference/compose.cluster.yaml up --build -d --scale worker=2 --scale control=2 --scale monitor=2
docker compose -f reference/compose.cluster.yaml exec -T api python /app/reference/cluster_service.py --role status
docker compose -f reference/compose.cluster.yaml exec -T api python /app/reference/smoke_cluster.py
docker compose -f reference/compose.cluster.yaml exec -T api python -m unittest discover -s /app/reference -p 'test_cluster_control.py' -v
docker compose -f reference/compose.cluster.yaml down -v
```

status 仅读 PostgreSQL，展示 capacity、active、历史分配数、provider_id 和当前健康，不依赖某一个 Provider 在线。CI 的 cluster-compose job 检查网络、卷与凭据边界，先运行双节点 smoke，再停止 A，等待健康探测判定 A 不可达后确认新 Run 在 B 执行，启动 A 并再次运行双节点 smoke。集成测试包含真实 PostgreSQL 并发容量约束、探测 epoch、健康 TTL、创建前失联、提交响应丢失与恢复同一 receipt、registry 更换隔离、离线回收占用和不可变绑定。真实 HTTP 测试单独验证身份与固定路由。

## 生产设计仍缺什么

本阶段只验证固定计算器项目的受控工具和回收，并未实现任意命令、跨物理节点快照迁移、自动扩缩容、异地 registry 复制、跨租户网络与配额隔离、真实外部 Sandbox 或对象存储服务。生产上先接入真实 Provider 的资源身份、生命周期与执行查询契约；随后验证同一操作在断线、重启和超时下的真实语义，再决定哪些负载可以从已提交 Workspace 版本显式建立新 Run，而不是把未知执行自动迁移。

[12.19 Remote Sandbox Service](./remote-sandbox-service.md) · [第十二篇目录](./)
