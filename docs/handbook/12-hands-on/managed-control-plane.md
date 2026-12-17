# 12.18 PostgreSQL Sandbox Control Plane：资源意图与跨进程接管

上一节用 SQLite 将资源分配、租约和 Workspace Head 组合成可复现实验，但它的数据库锁覆盖执行器调用，与现有 PostgreSQL Agent Server 仍然独立。本节解决更接近 Cloud Agent 的问题：Worker 只处理 Run，资源管理由独立控制面完成，外部创建和销毁不能占用 Run 事务；多个控制面副本可以争抢待处理意图，并在进程退出后接管。

本节实现新的 `agent_managed` 独立 schema 和 Compose 实验，复用 12.16 的 Project Harness、版本化 Workspace、Operation/Usage Ledger、报告回收，以及固定两模块算术执行器。不迁移此前的 schema。这里的 Provider 仍是可信本机共享卷上的目录/Journals，executor 是单独的无网络容器，**并非多节点 Sandbox 调度器或每个 Run 一个独立内核隔离容器**。真正的分布式数据库竞争得到了验证，但共享卷和 Provider 侧 SQLite 将本实验的部署范围限制在一台主机。

## 角色与数据边界

```mermaid
flowchart TD
    U[HTTP / SSE API] --> P[(PostgreSQL)]
    W[Agent Workers] --> P
    C[Control replicas: create / destroy] --> P
    C --> D[Provider registry / fenced lifecycle]
    W --> B[Manifest CAS]
    W --> D
    D --> J[Per-Run Project Journal]
    J --> E[Network-disabled fixed executor]
    E --> J
```

API 不挂载执行卷或对象卷。Agent Worker 读取 Run、调用模型替身、产生工具操作并经受控 Provider 访问已确认的 Journal。Control 副本只领取创建/销毁意图，不参与模型循环；Provisioner 与 Reconciler 在同一种 `control` 进程角色中运行，可水平扩展两个实例。Executor 看不到 PostgreSQL DSN、模型密钥或 CAS 卷，无网络，非 root、只读 rootfs、有限资源。可信控制进程和 Worker 共享本机 Provider 卷，因此仍不是恶意租户的安全边界。

### 从静态 Profile 到 Run 绑定资源

不可变 `ManagedProfile` 使用 Provider Registry ID，而不是具体 Sandbox Journal ID；`sandbox_resources` 表记录最终 Run 与资源及 Journal 的唯一绑定。一个 Run 最多分配一份资源，重复等待不会重新分配；容量计数包括 provisioning、ready、draining，直到销毁确认才释放。实例容量配置本身持久化，并绑定 Provider Registry 身份，防止误连空卷。此处按需分配，不实现跨 Run 预热 slot 复用。

实际流程：

1. Harness 产生合法测试调用后，先验证当前 Workspace Manifest。`reserve` 在 Run 行锁及短暂配置行锁内提交稳定 resource ID；若无容量或资源尚未确认，则释放 Worker 租约，Run 进入定时等待，测试 Operation 仍为 `planned`。
2. 独立 Control 领取意图，提交领取事务后才调用 Provider。Provider 成功并通过身份验证后，Control 再以领取 epoch 确认 PG 状态为 `ready`。
3. 新 Worker 领取 Run，沿用原资源，原 Harness 事务记录完整执行输入、Operation ID、摘要，然后提交给该 Run Journal。跨 Worker 接管仍在同一 Journal 上查找结果。
4. 测试报告在原 PostgreSQL Workspace 版本和 Operation 完成事务中提交（12.16 的协议）；没有把外部对象存储当成权威的 Workspace Head。
5. Run 成功、失败或取消且没有 dispatching/running/unknown 操作时，Control 将资源标记 draining；销毁确认后保留墓碑。`needs_reconciliation` 永远不自动回收。若 Run 在创建过程中取消，先确认创建再销毁，不与在途 create 竞争。

## 资源操作 Intent 与 Fencing Token

资源行就是持久化意图。`state=provisioning/draining` 分别对应创建与销毁动作，`claim_worker/claim_epoch/claim_expiry` 记录当前领取者。领取使用 `SELECT ... FOR UPDATE SKIP LOCKED`，随后在相同事务里增加 claim epoch，数据库时间用于租约判定。`confirm` 和 `retry` 在获取行锁后再次验证所有绑定字段及期限，旧领取者不能推进状态。外部调用发生在领取和确认之间，**不持有 PG 行锁**。

申请创建的稳定键在发起外部动作前已持久化。这里不是只依赖 DB fencing：如果 A 的租约过期，A 的网络包或本地动作仍可能迟到。因此 Provider 侧另有一个 SQLite registry，记录 resource ID、Run ID、Journal ID、lifecycle epoch、高水位 Run epoch，以及已销毁墓碑。资源生命周期操作和 Journal 操作在 Provider 的可信短事务中串行化；收到更老 epoch 的请求拒绝，销毁后的资源键不能再次创建。创建动作成功而 registry 事务丢失时，重复 ensure 同一目录；销毁动作成功而 registry 事务丢失时，重复检查原目录的确定不存在状态；不会重新分配到另一个 Journal。

```mermaid
sequenceDiagram
    participant A as Control A
    participant DB as PostgreSQL
    participant P as Provider registry
    participant B as Control B
    A->>DB: claim(create, epoch=1), commit
    A->>P: ensure(resource_id, epoch=1)
    P-->>A: journal_id
    Note over A: process exits before PG confirm
    B->>DB: claim same intent, epoch=2
    B->>P: ensure(same resource_id, epoch=2)
    P-->>B: same journal_id
    B->>DB: confirm(epoch=2)
    Note over DB: epoch=1 confirm cannot commit
```

有两个不同的 epoch：Control 的生命周期 claim epoch 和 Runtime 的 Run claim epoch，不能混用。Agent Worker 每次操作前通过 PostgreSQL 校验 Run 当前 owner、epoch、期限及 resource binding，Provider 记录所见的最高 Run epoch；操作后再验证 PG 授权，最终 Workspace 提交还要依靠 Run 行锁和租约。Provider 不读取 PostgreSQL，也不能仅凭 epoch 知道某个旧请求的墙钟期限；高水位尚未推进时，迟到请求可能抵达。固定、幂等且绑定 Operation ID/摘要的 Journal 只保证同一操作不会无意重放；不能据此宣称任意外部副作用恰好一次。运行中的未知结果保留原 Run 及资源供人工处理，不自动替换。

| 故障点 | 持久证据 | 恢复 |
| --- | --- | --- |
| Create 成功、PG confirm 尚未提交 | provisioning + 原资源键 | 租约过期后同键重试，原 Journal 不变 |
| Destroy 成功、PG confirm 尚未提交 | draining + Provider 墓碑 | 重试确认不存在，归还容量 |
| 旧 Control 收到迟到回执 | claim epoch 已变化 | 拒绝旧 confirm |
| 旧 Runtime Worker 继续访问 | Run epoch 或 Provider 高水位变化 | 拒绝访问/最终提交 |
| 资源被替换或丢失 | 原身份绑定仍存在 | 不隐式创建，保留故障 |
| Run 停放、外部结果未知 | needs_reconciliation | 保留占用，不自动销毁 |

## S3 兼容 Manifest CAS

在执行提交之前，Worker 将版本快照放入内容寻址存储并重读校验，用 Run ID 作为独立命名空间（不是已实现的租户鉴权）。默认使用上一节的本地 CAS。可选 `S3ManifestCAS` 接受 boto3 形状的客户端，按 `prefix/run-id/{blobs|manifests}/sha256` 存储同一格式对象；允许的对象大小、路径及摘要规则保持一致。

Amazon S3 的条件写入文档（2026-12-17 查阅）说明可用 `If-None-Match` 避免覆盖已存在对象：[AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)。本适配器发送 `IfNoneMatch="*"`，对于 HTTP 412 读取原对象验证字节，对于 409 有界重试，其他状态失败关闭；不降级为无条件覆盖。不同 S3 兼容实现不一定提供相同语义，需要实测。CLI 的 `AGENT_MANAGED_CAS_MODE=s3` 和 `--confirm-live` 是显式启用入口，需要操作者自行安装适当 boto3 版本、预建 bucket、设置 `AGENT_S3_BUCKET`，可选 `AGENT_S3_ENDPOINT` 并配置最小权限凭据；默认镜像未安装 boto3。代码没有调用真实云存储，CI 仅使用 SDK 形状 fixture 测试请求、幂等、冲突及损坏行为。调用者仍需在生产环境绑定存储配置、隔离角色并配置桶策略、加密、保留与 GC。现阶段 CAS 是附加验证的数据层，PG execution_inputs 和 Journal 仍保存完整 payload，未完成仅引用式远端传输。

## 可复现实验（L4：本地 Provider + 真实 PostgreSQL）

使用 Linux、Docker Compose、Python 3.12 和 PostgreSQL 16。独立 project 名称避免影响已有实验：

```bash
export AGENT_PG_PASSWORD='demo-only-password'
export AGENT_DEMO_TOKEN='demo-only-token'
docker compose -p agent-managed -f reference/compose.managed.yaml up --build -d --scale worker=2 --scale control=2
docker compose -p agent-managed -f reference/compose.managed.yaml exec -T api python /app/reference/smoke_managed.py
docker compose -p agent-managed -f reference/compose.managed.yaml exec -T api python -m unittest discover -s /app/reference -p 'test_managed*.py' -v
docker compose -p agent-managed -f reference/compose.managed.yaml exec -T api python -m unittest discover -s /app/reference -p 'test_s3_manifest_cas.py' -v
docker compose -p agent-managed -f reference/compose.managed.yaml down -v
```

Smoke 通过 HTTP 提交两个 Run，验证两个资源及 Journal 身份不同、每个 Run 的实际测试从 1/4 到 4/4、报告版本为 2、终态资源被回收以及幂等提交和 SSE 序列。7 项真实 PostgreSQL 集成测试覆盖并发 Control 竞争、两次真实进程退出（创建/销毁后、PG confirm 前）、过期 claim 回执、容量/停放保留、旧 Run epoch、取消前尚未就绪的资源回收。6 项独立 Provider 测试及 3 项 S3 fixture 测试覆盖本地高水位、Journal 恢复、条件写入和损坏拒绝。CI 同时检查执行器无网络及凭据的容器配置。

真实云 Provisioner 必须明确其幂等创建、资源标签及发现 API、超时与销毁确认协议；只有 Provider 支持服务端 fencing 或等效能力时，才可以安全释放本地锁。下一阶段需要把资源驱动器变成可独立部署并认证的远端服务，取消共享卷依赖，构建多节点执行/恢复实验，选择隔离级别、网络策略和受控项目命令并验证真实 Sandbox 与 LLM。当前没有 E2B 创建/销毁实测、真实 S3、跨主机网络分区或宿主机故障恢复，也没有任意 shell。
