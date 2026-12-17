# 12.17 Sandbox 生命周期：资源租约、内容寻址与提交协议

上一节的 Workspace Manifest 将一次执行所见的代码固定在一个版本，并以独立 Journal 记住 Provider 对执行的受理。但当多个 Run 共用基础设施时，预先准备一个 Sandbox ID 仍然不够：谁有权分配它、何时回收、清理不确定时是否可以再次分配？这些是控制面的问题，不应交给模型通过工具调用随意决定。

本节用一个独立的单机实验实现资源池、租约、内容寻址对象和报告提交。它复用 12.16 的固定两文件测试执行器，不替换已经通过 CI 的 PostgreSQL/Compose Agent Server。实验中的 Sandbox 是拥有独立目录和 SQLite Journal 的逻辑资源；执行实际发生在固定算术测试子进程中，**不是新的安全隔离容器或真实远端云 Sandbox**。这一点很重要：我们验证的是控制面协议与恢复语义，而非租户级内核隔离或云供应商行为。

## 资源生命周期不等同于 Run 生命周期

Run 可以停放、重试模型请求或等待外部执行；资源可能在这些动作之外过期或发生故障。因此独立维护三种 ID：`resource_id`（一次逻辑资源生命周期），Provider 返回的 `identity`（本机 Journal ID），`tenant/request_id/epoch`（一次分配的租约身份）。资源键由控制面在调用驱动器前写入持久账本，而非由第一次 API 响应临时决定。

```mermaid
stateDiagram-v2
  [*] --> provisioning: persist resource ID
  provisioning --> ready: ensure + inspect
  ready --> leased: acquire transaction
  leased --> leased: renew / duplicate acquire
  leased --> draining: release / TTL
  ready --> draining: identity mismatch
  draining --> destroyed: destroy + absence confirmed
  destroyed --> [*]
```

状态机有两个容易忽略的规则。第一，创建或销毁的回执丢失不是失败，更不是成功；控制面仍保留 `provisioning` 或 `draining`，下一次 reconcile 根据同一资源键重试。第二，`destroyed` 保留墓碑，不能将旧的请求 ID 悄悄映射到新的 Journal。一旦此前的执行结果未知，对同一 Run 自动创建新资源并重放可能造成副作用重复。调用者明确选择新任务身份后才能获得另一资源。

本实验的 `SandboxPool` 通过 SQLite `BEGIN IMMEDIATE` 串行化领取、续租、提交以及驱动器动作；`UNIQUE(tenant,request_id)` 保证幂等请求只有一个分配。空闲池容量计算包括尚未确认销毁的资源，不会因为超时就释放额度。一次 reconcile 先补充缺少的资源、再处理所有待创建或待回收资源；刚完成销毁的空位由下一次 reconcile 补足。已分配资源采用 destroy/replenish，不做跨 Run 原地重置，这以更高的启动成本换取简单、可验证的清理边界。

## 驱动器及失败窗口

`LifecycleDriver` 的 `ensure(resource_id)` 应幂等地获得一个资源，`inspect(resource_id)` 返回身份或确定的不存在，`destroy(resource_id, identity)` 必须拒绝销毁身份不匹配的对象。`invoke` 通过受控接口执行 Project Journal 操作。驱动器 ID、CAS 路径、池容量与控制面数据库绑定，防止用错误的根目录恢复同一个账本。

| 故障点 | 持久状态 | 恢复动作 | 禁止动作 |
| --- | --- | --- | --- |
| 创建成功，控制面未记录回执 | provisioning | 同键 ensure 并 inspect | 创建第二个逻辑资源 |
| 销毁成功，控制面未记录回执 | draining | 重试 destroy，确认不存在 | 提前宣布 ready |
| submit 成功，调用者未收到回执 | leased + pending | 同一资源/操作 ID lookup | 更换 Journal 再提交 |
| 执行已 claim，工作进程丢失 | running | Journal 标记 unknown | 自动重放未知执行 |
| 资源身份被替换 | leased/draining | 拒绝继续操作，等待人工处理 | 删除新身份或复用旧租约 |
| 同一时刻两个 Worker 领取 | ready | 一个事务获胜 | 同一资源租给两个 Run |

本机驱动器使用确定的目录名称及 Journal，销毁时先将资源目录原子重命名为 `.retired`，再删除；如果清理中途崩溃，下一次用相同键清理 retired 目录。SQLite 写锁跨越本机驱动器调用，因此这只是安全性优先的低并发实验。真实云 API 不能在数据库事务内长期等待；应通过持久 Provision/Destroy Intent、独立 reconciler、外部幂等 token、可验证标签和 per-resource fencing 实现异步状态收敛。供应商若不支持按请求键发现资源，不应把网络超时解释成资源不存在，应进入人工核对/隔离队列。这里没有调用 E2B 创建或销毁接口，也没有宣称这类 API 支持某种特定幂等语义。

租约检查发生在每次操作开始及返回回执前。过期期间已经被接受的效果仍可能留在原 Journal；控制面拒绝将其作为有效租约的回执返回，并将资源交给回收流程，而不是在新资源重放。实验使用可注入的时钟，未测试分布式时钟偏差或墙钟回拨。租约字段是可信内部调度参数，并不是面向不可信租户的认证令牌。

## 从内联文件到内容寻址对象

12.16 的全量快照适合约束很小的项目；扩大到跨 Worker 或远端同步时，重复传输不变文件会浪费存储和网络。`ManifestCAS` 将 UTF-8 文件内容按 SHA-256 存储为 blob，将路径、版本、blob 摘要组成紧凑 manifest 对象。文件内容相同但版本不同，blob 相同、manifest 对象不同。Manifest 的 `manifest_id` 仍按上一节的文件元数据规则计算；用于存储寻址的 `manifest_ref` 则是完整紧凑对象的 SHA-256。二者用途不同，都不作为授权凭据。

```text
可信租户命名空间
  blobs/<sha256 of UTF-8 bytes>
  manifests/<sha256 of canonical compact JSON>
                 |
      path, version, blob SHA -> 校验 -> 重建旧版完整 payload
```

本地写入先写临时文件、fsync，再通过硬链接原子发布，不覆盖已存在的对象；同一租户并发相同写入收敛到同一地址，读出时重新验证摘要和大小。不同租户使用不同目录，即使摘要相同也不共享物理 blob。路径键严格校验，但根目录仍是可信本地存储，并非授权网关；此实现没有 S3、MinIO、远端上传、跨机器一致性、断电恢复保证或垃圾回收。实际物化仍通过上节验证过的完整 manifest，未改变固定测试子进程契约，也未节省当前 Journal 内的全量 payload。

## 文件差分不是“把整个 Sandbox 上传回去”

不可信执行环境可能包含临时文件、缓存、敏感材料和伪造路径。回收必须由授权的输出契约限定。`apply_diff` 只接受显式允许的新增/更新路径，每项包含预期文件版本、旧摘要、内容及新摘要；首先比较整个基础 Manifest，再完整验证变更集合并构造新快照。重复、越权、陈旧、内容篡改和文件/目录冲突全部拒绝，不原地修改输入。没有递归扫描和删除操作。

`SandboxPool.publish_head` 将对象引用写入资源的 SQLite head 指针，比较 expected ref，并限制新增文件版本为 1、更新版本只加 1、不允许删除或模型修改保留报告。`submit_head` 再次核对 head 与执行输入一致。真实执行仍只生成 `reports/test-results.json`：`import_execution_report` 查询原 Journal，确认操作、完成状态及输入摘要，验证报告后将新 manifest 引用和 import ledger 在同一个 SQLite 事务中提交。对同一执行重复回收，返回历史已经提交的引用，而不推进当前 head。外部 CAS 文件写入无法跟 SQLite 事务一起回滚，失败可留下尚未引用的不可变对象；绝不能让未提交的对象成为当前 head。

需要强调，独立的实验 `submit` 是低层 Journal 协议（用于故障注入），并不检查 head；正常的工作流使用 `submit_head`。真正的 Agent Server 还须将 Run、租约、操作账本和 head 的授权边界整合，并采用可线性化的元数据存储。

## 可复现实验（L4：本地协议与实际固定子进程）

环境：Linux，Python 3.10+，标准库，无 Docker、模型或云服务凭据需求。入口：

```bash
python reference/smoke_sandbox_pool.py
cd reference
python -m unittest test_sandbox_pool -v
```

预期关键输出（资源 UUID 每次不同）：

```text
ready -> leased <resource id>
1/4 passed
4/4 passed
head report version 2 status passed
old lease fenced; fresh journal verified
```

测试覆盖 15 个用例，包括两个真实独立进程争抢同一 slot、创建/销毁/submit 成功后使用 `os._exit` 强制终止进程、租约过期和身份不匹配、CAS 损坏、报告导入事务失败后重试、旧头冲突、取消与未知执行不重放。其中 TTL 使用注入时钟，测试进程使用 spawn；执行为受限算术 AST 测试而非 shell。GitHub Actions 独立 `lifecycle-local` job 运行 smoke 和这些测试，原有 PostgreSQL/Compose 工作流保持不变。

下一步应把生命周期驱动器放到独立控制面服务，引入持久分配意图与跨节点 fencing，再针对具备明确幂等/发现协议的真实供应商进行创建、网络中断与回收验证；将租约绑定到 Run/Operation Ledger，在独立隔离环境中增加受控项目命令及输出策略。只有完整验证后，才能把本实验提升为生产级远端 Sandbox 生命周期实现。
