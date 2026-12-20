# 12.26 生产生命周期：可恢复发布、保留窗口与安全回收

上一节解决了谁可以读取制品，本节解决制品在什么时候仍可读取、在哪些条件下可以删除，以及外部写入和数据库提交之间发生故障时如何恢复。实现为独立的第三层 Compose override；已有 Secure Artifact Cell 不改变 API 或对象地址。

**证据边界：实现源码可审查；L4 可复现实验的真实 PostgreSQL、MinIO、Docker 和本地 HTTP fixture 集成结果以 CI 为准。** 不是生产部署，不证明跨物理节点或真实云 Sandbox 暂停、迁移。

> **证据先读：**本节恢复的是已交付的工作区版本，并创建新 Run；不恢复旧进程或虚拟机内存。

## 1. 生命周期与两个时间边界

每份制品对应一个成功 Run 和一个不可变交付摘要。PG 是业务真相，S3 是可过期的制品副本。新 namespace 为 `deliveries/tenant/lifecycle/run_id/digest.json`，与上一节无生命周期的对象分开。不能把对本实验的删除操作用于已有 bucket 的任意对象。

| 状态 | 可读/授权 | 故障后的动作 |
| --- | --- | --- |
| publishing | 否 | 原 owner 重新 grant，条件 PUT、摘要回读 |
| ready | 已签发且未过期票据可以读取；保留窗口结束后不再签发 | 核对完整性，必要时报告存储故障 |
| retiring | 否 | 重新提交精确 key 的幂等 DELETE |
| deleted | 否；不允许重新发布 | 永久保留小型 tombstone |

`retain_until` 为首次确认发布后的固定保留截止；默认一天。`protected_until` 为已授权票据过期时间的最大值。只有二者均已到期才有资格删除。以 PG 时钟为准，在行锁保护下签发票据和更新保护时间，提交事务后才返回票据。读取也在同一行锁下再次验证票据、scope 和摘要，防止读到一半被合作式 GC 删除。

```text
Broker           PostgreSQL ledger              MinIO
  | -- intent --> publishing (commit)              |
  | -- lock ----> publishing                       |
  | -------------------- conditional PUT -------->|
  | <------------------------ digest readback -----|
  | -- ready + protect (commit)                    |
  | <- scope-bound ticket                          |
Collector
  | -- eligible lock -> retiring (commit)          |
  | -- lock --------> retiring                     |
  | -------------------- exact DELETE ------------>|
  | -- acknowledged -> deleted (commit)            |
```

PG 与 S3 不提供共同事务。PUT 已成功、DB 尚未提交时，行仍为 publishing，重试条件写入并回读；若 DELETE 已成功但 DB 提交前崩溃，行仍为 retiring，下一次 DELETE 幂等重试。网络不确定时不谎报完成。未解决的 publishing 永不自动回收，宁可留下暂时冗余。没有对象列表扫描，没有按前缀的批量删除。超时很晚才在服务端执行的 PUT、外部管理者改写、版本化 bucket 或对象锁等情况，需要生产环境额外的条件/代际 fencing 与存储盘点；墓碑防止 broker 再授权，但不是物理擦除保证。

## 2. 权限与并发设计

Broker 保留独立 artifact DB 身份与 S3 Get/Put；生命周期票据的签名域与上一节隔离。GC 使用新的非所有者 `agent_gc_<tenant>`，RLS 仅能看到自己的生命周期行，仅有状态和删除时间更新权限；S3 ACL 只允许自己的生命周期 namespace DeleteObject，没有 List、Get、Put 或其他租户前缀权限，也没有运行数据和模型密钥。GC 只能处理账本中的确定对象。信任 Broker、GC 应用按协议运行，不宣称能抵抗被攻破的自身权限身份或数据库管理员。

GC 通过 `FOR UPDATE SKIP LOCKED` 竞争候选项，先提交 retiring，再删除，避免授权和回收同时发生。每次扫描默认最多 100 项，失败保留待重试；操作者定时启动短命 GC 进程。持有 PG 行锁跨越有界网络调用的代价是延迟和连接占用；高吞吐生产设计应考虑队列、lease、代际 fencing 与异常对象对账，不能把网络失败简单当作成功。这里既不做全量 CAS GC，也不删除 PG 中 Run 历史、Workspace revision 和 verified_deliveries。

## 3. Portable Workspace checkpoint 与恢复

一个已验证成功 Run 的交付 bundle 是可移植的逻辑工作区检查点。不是进程内存镜像。恢复请求如下，沿用认证与幂等 header：

```json
{"goal":"validate restored multiplier","resume_from":"<source-run-id>"}
```

Gateway 在原 scope 内核对来源 Run 已成功、bundle 摘要正确，导入源文件和原始测试；不导入旧报告、旧命令回执、模型上下文、运行凭据或旧执行环境。所有导入文件重建为 version 1，配额准入、创建新 Run、owner 以及 `run_restore_lineage(source_run_id, source_digest)` 在同一事务中完成。重放同 scope、同请求得到相同 Run；换来源或把恢复 key 用于普通导入返回冲突；未知或无权访问的来源统一返回 400。

新 Run 重新申请 Sandbox resource，读取导入 manifest，执行新的 unittest，获得新的容器回执并通过交付门禁。父 Run 的证据和历史保持不变。即使父 Run 的 S3 副本已经回收，PG 中已验证的 bundle 仍可作为逻辑恢复源。这是 **fork from verified delivery**，不是恢复未完成 Run 的内存、进程或开放连接。原 Run 的 worker 接管和未知外部操作对账仍由前文协议负责。

## 4. 复现实验

按[上一节](./secure-artifact-infrastructure.md)准备两个 Providers、HTTP fixtures 和本地 MinIO 镜像，使用全新的 Compose project 和 volumes。补齐 `AGENT_GC_A/B_DB_PASSWORD`、`AGENT_GC_A/B_ACCESS`、`AGENT_GC_A/B_SECRET`（独立合成凭据），实验将模型请求额度提高到 20，设置 AGENT_ARTIFACT_RETENTION=3、AGENT_ARTIFACT_TTL=60。

```bash
dc() {
  docker compose -p agent-lifecycle \
    -f reference/compose.tenant-cluster.yaml \
    -f reference/compose.secure-tenant-cluster.yaml \
    -f reference/compose.lifecycle-cluster.yaml "$@"
}
dc up --build -d --scale worker-a=2 --scale worker-b=2
dc --profile maintenance build gc
python reference/smoke_lifecycle_cluster.py
dc exec -T broker python /app/reference/test_lifecycle_storage.py prepare
dc restart broker
dc run --rm --entrypoint python gc /app/reference/test_lifecycle_storage.py collect
dc exec -T broker python /app/reference/test_lifecycle_storage.py verify
# Regular bounded maintenance after lab verification:
dc run --rm gc
```

验收矩阵：

- 跨 tenant/user/project 恢复被拒绝；同 key 唯一 lineage；独立新 Run 使用新容器测试证据。
- 在 intent 提交后、PUT 后注入异常，保留 publishing；重试完成发布。未解决的 beta publishing 不被 alpha 回收。
- 保留时间到期但是票据有效时拒绝删除；票据到期后允许退休。
- 在 retiring 提交后、DELETE 确认后注入异常；重试收敛至 deleted，重复扫描无新删除。
- GC 无跨 tenant、对象读取、上传、列表、旧 namespace 删除权限；旧 namespace 与 PG 源交付仍保留。

## 5. 尚未实现

真实云 Sandbox pause/resume、增量磁盘/内存 checkpoint、跨物理主机调度验证、对象存储版本级保留和法律 hold、集群级盘点与对账、STS/KMS/轮换、生产环境故障注入仍待后续。不要将一个已验证交付的可移植源码恢复实验等同于完整的 Cloud Agent 生命周期平台。
