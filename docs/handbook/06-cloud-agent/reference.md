# 6.1 Cloud Agent：从单机 Run 到集群控制面

> V3 正文 · L1 平台架构与容量推导；L3 固定 cluster_control、cluster_nodes、tenant_directory、tenant_command_store；L4 两个本地独立 HTTP Provider/持久 registry 的故障实验。未在本轮部署 PostgreSQL/Docker 多节点 Compose 或真实跨物理机集群。

用户在手机上提交 R1，电脑此时可以完全关闭。平台接受任务、分配 Worker，远端测试已经开始。测试 HTTP 回执未收到，负责它的执行节点 A 又失联了；节点 B 仍有空闲容量。接管的 Worker 若为了可用性立刻在 B 上提交相同测试，可能在 A 的执行仍进行时制造第二次效果。若它拒绝所有新任务，则 B 的空闲资源毫无价值。

Cloud Agent 的核心不是将 Agent Loop 打包成 SaaS，而是将**接受新工作、驱动既有工作、分配资源、恢复真实执行**分成可独立演进的权威协议。这些协议的状态生命周期不随手机、Worker TCP 连接或 Sandbox 变化。

## 1. 先画状态所有权，而不是服务名单

![Cloud Agent 参考架构](/diagrams/cloud.svg)

这是概念架构（L1），不代表所有模块都已在 reference 中作为独立微服务部署。沿前面 Run、Session、Workspace、Execution、Artifact 的契约，把数据所有权放在边界上：

| 对象 | 参考权威 | 典型主键和约束 |
|---|---|---|
| 接受记录 / Run | Run store | (scope,request_key) 映射稳定 run_id |
| Session 历史 / 检查点 | Session、Run store | 稳定 revision 与父引用，当前 Attempt fencing |
| Sandbox 分配意图 | 控制面 | resource_id、run_id、node_id 固定绑定 |
| 远端提交与 receipt | 原 Provider | (resource, operation_id) → execution_id |
| Workspace / 结果 | 版本服务 / 交付账本 | immutable ref、head CAS、输入与报告匹配 |
| 可下载 Artifact | 交付服务 | owner、run、digest、授权和保留期 |

这些记录可以部署在一套 PostgreSQL 中的不同 schema 或服务，未必一张表一个微服务。真正重要的是每一次写入的授权者与提交点。分离服务后，跨存储操作需要 intent/receipt/reconcile，不能假定分布式事务。客户端只携带授权 Run ID 及事件 cursor，不直接选择执行节点、Provider 凭据或资源 identity。

R1 的数学修复、独立对账 fixture、Runtime words=3 和两文件 Workspace smoke 是本书共享的问题与递进契约，当前不是同一次端到端 Run。真实接缝以各章已有实验为准，集成 Compose 则独立 seed 项目。

## 2. 一次请求的完整逻辑链路

```text
Accept(scope,key,R1) -> Run R1 / queued (持久提交)
claim R1 -> Worker A / epoch=1 / running
读取 Workspace W1/V1，形成 operation O1 与输入摘要
reserve_cluster(R1) -> resource S1 / node A / provisioning
Control Worker -> Provider A create(S1)，确认原真实身份 J1 / ready
Runtime O1 -> submit(S1,J1,O1,digest,V1) -> receipt E1
... 客户端断线或 Worker A 丢失 ...
Worker B 获得新 epoch -> lookup 原 A/S1/J1/O1 -> E1
核验 report(V1,E1)；修复并发布 V2，重新测试
verified delivery -> 可授权 Artifact；独立回收 S1
```

这里的名字是教学示意。到第 5 章为止，每段机制已经有相应独立验收，本章将进一步验证路由是如何跨端点稳定恢复的。模型请求、Sandbox 执行和最终 PR 可能具有不同外部效果契约；不能将测试子进程去重外推到任意外部发布。

## 3. 集群分配：为什么健康与容量必须在事务中检查

配置由受信任管理者注册。固定 [cluster_control.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/cluster_control.py) 的 DDL 包含 sandbox_nodes 的 node_id、URL、capacity、provider_id、health、healthy_until 和独立 probe lease；sandbox_resources 记录 node_id，并通过触发器禁止变更已绑定节点。

如果只有 1 个全局空槽，两个 Worker 各自 read count=0，再分别 insert，就可能同时受理两项 provisioning。将 CPU/内存打分做得再精细也无法修复这个检查与提交之间的竞态。参考 `reserve_cluster` 先由调用方持有 Run 行锁，查既有分配；新分配按如下顺序：

1. 锁 sandbox_config 的全局容量记录。
2. 按稳定 node_id 顺序锁 inventory；之后才用数据库时钟评估健康有效期。
3. 统计每节点所有 state != destroyed 的占用，不把 unknown/draining 当成空闲。
4. 全局 active 未达 capacity 时，在健康+有余量节点中执行 [choose_node](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/cluster_nodes.py)。
5. 插入 provisioning + node_id，一次事务提交。Control Worker 随后在事务外调用 create，不能让缓慢 HTTP 占住分配器全局锁。

核心选择独立于 SQL：

```python
available = [(Fraction(active, capacity), total, node)
             for node, capacity, eligible, active, total in rows
             if eligible and active < capacity]
return min(available)[2] if available else None
```

设 A capacity=2、active=1、历史 total=8，B capacity=4、active=1、total=9。占用率分别 1/2 与 1/4，选 B；相同占用率才按 total、node_id 破同分。Fraction 避免浮点近似破坏确定性。若 A 为 unavailable、B 已满，返回 None。这是容量槽位策略而非多资源调度器（下一节讨论 CPU 型与内存型任务公平）。

全局锁降低实现复杂度、便于证明不超配，但限制并发准入吞吐。若一次固定锁内工作平均 t=5ms，单锁不考虑排队和数据库其它事务的理论上界约 200 次/s；真实端到端吞吐还受 IO、冲突、提交时延约束。提高部署实例数不改变该锁热点评估。可考虑按租户/节点池分片、分级配额或 CAS 预留，但需定义跨分片全局预算且重新证明约束，不能只删掉锁。

## 4. 健康探测和不可变路由

![新分配与原执行恢复](/diagrams/v3-cloud-pinned-routing.svg)

图 6-1：A 失联时新任务可分配 B，既有 O1 的 receipt 只能查询原 A/S1/J1；若原节点以不同 registry 身份重启，即使 URL 不变也不得视为恢复。[查看原图](/diagrams/v3-cloud-pinned-routing.svg)。

健康状态有自己的 epoch 和 TTL。Monitor 的 claim_probe 在 SQL 事务中领取待探测节点并提交，再进行认证 HTTP/TLS 查询；confirm_probe 对 probe_worker、epoch、provider_id、expiry 重新核对后更新状态。若旧 Monitor 卡住后迟到，不能覆盖新 Monitor 的不可用判定。实验配置 healthy_ttl=8s、interval=1s、probe claim ttl=15s、HTTP timeout=3s，仅实验参数，并非服务 SLA。

置 unavailable 只意味着此时无法确认可达，**不是原资源已经死亡、外部执行已停止或资源可以复用**。一个探测通过后的服务也可能在下一次请求前故障，所以 NodeRouter 的 `_client` 还有独立检查：

- 从受信数据库 route 得到 node_id 与 provider_id，不采用模型提供的 URL；
- 绑定不存在/不匹配或已 quarantined 时拒绝；
- RemoteDriver 固定对应 endpoint、角色凭据及 provider identity，查询和提交仍验证原绑定。

已分配资源的失败处理因此与新任务不同：原 ready 资源健康过期时返回 waiting_node，不改 node_id；正在派发的操作保留原意图，有限等候和对账，必要时 park 不确定状态。只有原 Provider 确认可销毁且不存在未决执行，才能释放 slot。若要显式跨节点恢复新实例，需要前面 [快照](../04-agent-sandbox/snapshots.md) 的恢复资格、确证原执行边界以及新的资源代际，而不是修改历史路由把未知状态隐藏起来。

## 5. 在本机实际断开一个 Provider

本节运行固定测试（Darwin arm64、Python 3.12.15）：

```bash
python3 -m unittest discover -s reference -p 'test_cluster_nodes.py' -v
```

4 项通过。关键测试 `test_pinned_route_no_fallback_during_outage` 创建两个真实 loopback HTTP Server 和各自 SQLite/文件 registry；实例分别监听不同本地端口、使用不同合成角色 token。实际步骤如下：

| 操作 | 断言 |
|---|---|
| A 分配 S1 并 submit O1 | 获得原 execution_id |
| 关闭 A 的 HTTP listener | probe=unavailable，lookup 原 O1 抛 TransportUnavailable；B 无 S1 行 |
| 对 B 创建另一资源 | 成功，且实际身份不同 |
| 使用原目录、原端口启动 A | probe=healthy，pump 固定测试，lookup 同一 execution_id，status=passed |
| 同端口换另一 registry 的独立测试 | probe=quarantined，甚至 stale health 为 healthy 时认证 identity 仍拒绝 |

另两项分别验证容量选择与 inventory/凭据校验，及多个 endpoint 指向同一 registry 被发现并拒绝。这不是模拟调用结果；HTTP、目录和实际子进程均真实。但两个节点在同一物理主机，route 来自测试 fixture，未运行真实 PostgreSQL 并发锁、分布式时钟/HA、真实第三方 Sandbox 或跨区域网络。真实 SQL 的对应断言位于 `test_cluster_control.py`，以及 [Multi-node Scheduler](../12-hands-on/multi-node-scheduler.md) 中独立 Compose/CI 路径；本机未具备 Docker。

## 6. 多租户的另一个选择：先按 Cell 分配物理/逻辑资源

如果每个租户都能持有上述一个共享控制面的管理凭据，一个 RBAC 失误就可能将另一租户的执行暴露出去。Reference 采用静态 Cell 模型作为清晰的边界：每个 tenant 对应独立 schema/cluster identity 与授权节点 inventory，而不是把所有 Run 无条件放入同一个 provider namespace。

固定 [tenant_directory.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/tenant_directory.py) 在 advisory xact lock 下持久建立 tenant_cells 和 tenant_nodes；禁止相同 provider_id 或 URL 分配给多个 tenant。初始化失败的 reservation 保留 ready=false，不允许路由到部分初始化的 Cell；之后 `mark_ready` 校验配置再置 true。它是静态配置与发现，不是动态扩缩容或强安全边界的充分证明。

Cell 独立能减少共享资源与误路由范围，代价是容量分割可能造成一个租户拥挤、另一个闲置，并且共用数据库/宿主仍有潜在共同故障域。生产应按威胁等级选择物理隔离、专属 pool、共享 worker+权限边界组合；关于共享池中流量公平与可执行资格，见[多 Agent 调度](../09-orchestration/scheduling.md)，安全篇将进一步处理真正的最小权限。

标准库 `test_tenant_contract.py` 的 3 项 Cell、Grant、scope 结构测试本轮通过，**不是**实际跨租户数据库/网络测试；后续 CI 验证 [Multi-tenant command agent](../12-hands-on/multi-tenant-command-agent.md)。

## 7. 练习

1. 全局 slot=3，节点 A/B 各 2 个。A 有一个 draining、一个 provisioning；B 有一个 ready。哪怕 A 的 HTTP 健康，新任务能分配吗？何种证据才能释放 slot？
2. 健康 Monitor M1 领取 epoch=7 后卡住，M2 领取 8 并确认 unavailable，M1 此时发送 healthy。按源码中的哪些谓词必须拒绝？
3. 设计 Cell 动态扩容：如何新增受信节点、使旧资源继续固定路由，并保证两个租户不能同时领取同一 provider identity？不要仅靠 DNS 名称作为身份。

本章负责分布式控制面与多租户边界的根基。下一步是 [Always-on Agent](./always-on.md)、[按需激活](./activation.md)，以及[多 Agent 调度](../09-orchestration/scheduling.md) 中的异步等待和资源公平。全部外部效果、权限和生产规模的证据仍须分别验收。
