# 4.2 Sandbox 生命周期：控制面如何证明环境已就绪、已回收？

> V3 正文 · L1 资源身份、reconcile 与容量推导；L3 固定本书 SandboxPool、E2B 和 Kubernetes 上游研究；L4 本机 SQLite + 实际目录/Journal + 子进程故障实验。没有实测 KVM、容器或集群调度。

R1 的 Worker 请求一个执行环境，控制面调用 Provider 创建。网络在返回 sandbox_id 前断开。此时可能没有真正创建，也可能节点已经启动 VM，只是回执丢失。如果控制面重发一个全新 create 请求，两个实例可能同时存在。类似地，删除请求失败不能证明实例仍在；API 说「成功」也不能证明路由、执行进程和可回收的数据已经全部释放。

这与 Run 的 [持久接受](../03-agent-runtime/agent-server.md) 和 [远程执行](../03-agent-runtime/separation.md) 有相同的不可区分故障窗口，但权威资源和回收条件不同。

## 1. 不能把 Pod、VM 或容器 ID 当业务身份

设平台创建逻辑资源 B1。它需要显式绑定：

| 对象 | 示例 | 权威和作用域 |
|---|---|---|
| Resource | B1 | 控制面先持久生成，创建意图稳定 |
| Actual identity | I1 | Provider 确认的具体实例、进程或 Journal |
| Assignment | (tenant_A, R1, epoch=1) | 当前有效租约；业务调用的资格 |
| Workspace ref | W@v3 | 固定代码版本，保留可独立于实例 |

生产中可用 stable sandbox_id + generation 映射多个物理实例；本书本机实验更保守，每个 resource_id 只进行一次分配，释放后销毁、保留 tombstone，再创建新 resource_id，不重用旧身份。这里的 Sandbox epoch 与 Runtime 的 Run epoch 不共享同一个计数器。Runtime 新 Attempt 并不自动获得对新资源的权利。

不变量可以写成：

1. 同一有效 assignment 至多绑定一个当前资源；幂等重试不得默默创建新的 Journal。
2. 只向 identity 已确认且处于 ready 的资源发放 lease；租户、业务请求、epoch 与当前存在的 identity 都必须匹配。
3. draining 或未确认的资源仍占池容量；只有实际资源清理得到可信证明后才释放。
4. 曾分配过的资源不得简单变回跨租户 ready；替换身份未经核对时拒绝继续和盲删。

图 4-3 使用单次分配模型解释这些约束：

![图 4-3：未确认资源不会直接变成 ready 或释放容量](/diagrams/v3-sandbox-lifecycle.svg)

图 4-3：控制面记录与实际资源观察分开；create 回执丢失保持 provisioning，destroy 回执丢失保持 draining，直到同一资源键被确认。[查看原图](/diagrams/v3-sandbox-lifecycle.svg)。

## 2. Reconcile 是一个反复验证的状态机

控制面保存期望与最近经过检查的 observed state。生产模式可以将 desired 和 observed 两列独立保存；本书局部实现用 slot state 表达阶段与确认边界。状态的名称必须与可验证事实匹配：

| 状态 | 控制面记录的事实 | 何时允许下一步 |
|---|---|---|
| provisioning | 已接受创建意图和稳定 resource_id | ensure + inspect 证实相同 identity |
| ready | 创建身份已确认且符合本驱动契约 | 原子 acquire 并检查 identity |
| leased | 已被一个 tenant/request 有效持有 | 释放或期限到达后进入 draining |
| draining | 拒绝新的执行资格，清理尚未受证实 | destroy 同一资源 + inspect 确认不存在 |
| destroyed | 资源已核实清理，不可再次分配 | 保留墓碑；按策略补新资源 |

在真实集群中，ready 还须对应实际业务能力，例如 envd/执行服务可达、网络路由已绑定、挂载正确、首次命令可接受。Pod Running 或 VM 进程存在不自动是 ready。权限、路由和设备的清理必须由适当的每个控制器负责，而非让单个 state 布尔值代表全部事实。

调用失败与明确拒绝也不是一回事。只有明确的请求拒绝或查询结果可以作为进一步结论，网络超时表示未知。Provider API 对相同资源键的 ensure/destroy/inspect 契约必须明确定义；若没有幂等创建或可发现标签，就需人工或程序化对账，而不是新生成键重试。

## 3. 读真实的 SandboxPool 代码

固定版本 [reference/sandbox_pool.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/sandbox_pool.py) 使用 SQLite 管理 slots：

```sql
CREATE TABLE slots(
  resource_id TEXT PRIMARY KEY,
  identity TEXT UNIQUE,
  state TEXT NOT NULL,
  tenant TEXT, request_id TEXT, epoch INTEGER NOT NULL DEFAULT 0,
  deadline REAL, head_ref TEXT,
  UNIQUE(tenant,request_id)
);
```

上面是原结构简化，省略真实 CHECK 约束。reconcile 先用事务将过期 lease 置 draining，统计尚未 destroyed 的资源数，并预留不足的 provisioning 记录。然后逐条用同一 resource_id 调用驱动器。源码核心两条路径：

```python
if row["state"] == "provisioning":
    identity = self.driver.ensure(rid)
    if not identity or self.driver.inspect(rid) != identity:
        raise ValueError("unconfirmed provision")
    self.db.execute("UPDATE slots SET identity=?,state='ready' WHERE resource_id=?",
                    (identity, rid))
elif row["state"] == "draining":
    self.driver.destroy(rid, row["identity"])
    if self.driver.inspect(rid) is not None:
        raise ValueError("unconfirmed destruction")
    self.db.execute("UPDATE slots SET state='destroyed' WHERE resource_id=?", (rid,))
```

故障处理保留不确定状态而不是伪造 ready/destroyed。acquire 在事务内先核对是否存在同 tenant/request 的分配；若已经退役即拒绝。然后只认领 ready 且 identity 匹配的对象；两个进程竞争容量 1 时只有一个事务获胜。临时目录型 LocalProjectDriver 使用独立 Journal identity，通过固定资源目录和受控操作提供 inspect、destroy 和 invoke。它不是 OS 安全沙箱。

### 3.1 一次创建中断后的实际目录状态

在 local driver 中，ensure 创建目录和 Journal；如果 manager 在此后 os._exit(71)，SQLite manager 事务回滚，slot 仍是 provisioning；但另一个本地 Journal 已持久化。新的 reconcile 用相同资源键查询、复用该身份，不能创建第二份资源。

删除时先将目录原子 rename 为 .retired，再删除目录内容。若删除之后、控制面更新之前崩溃，状态保持 draining；重新对同一资源调用 destroy 并 inspect，确认不存在后才标记 destroyed。若目录被管理员替换成不同 Journal identity，该驱动器拒绝删除，保留 draining 并要求对账，不会把未知文件当作旧资源清理。

这两步是实际的文件和事务故障实验，但不声称任意断电后 rename 与目录元数据皆持久，也不代表第三方 Provider 自动提供同样的幂等语义。

### 3.2 为什么不能把该事务实现直接变成云调度器？

现有 SQLite manager 在 driver.ensure/inspect/destroy/invoke 过程中持有全局写事务，以简化单机互斥。如果真实云创建要等待几十秒，持锁会让其他资源的认领、续租或取消阻塞；甚至不同租户的资源都无法推进。

生产应拆分为：

- 短事务记录稳定 ProvisionIntent/DestroyIntent、容量预留和 generation。
- 专用协调器按可恢复的键调用 Provider，控制并发与重试。
- 独立观察者核对节点身份、操作实际结果、路由及 readiness，并条件提交新状态。
- 未知状态必须保留预算、隔离旧路由和权限；有可靠证据再释放或新建。epoch 可以限制控制面提交，它不是远端已经停止的证明。

这正是 Runtime 中「慢操作放到事务外」的 principles 在资源生命周期中的另一处应用。

## 4. 实验：真实本机进程、池容量与回收边界

在仓库根目录运行（使用 POSIX Python 3.12）：

```bash
PYTHONPATH=reference:examples python -m unittest discover -s reference -p 'test_sandbox_pool.py' -v
```

2026-12-29 本机 Darwin arm64、Python 3.12.15，15 项通过。关键用例具有下列真实断言：

| 用例 | 行为 / 实际断言 |
|---|---|
| test_process_death_after_create_before_ack | 实际子进程 exit code 71；provisioning；恢复后相同 resource_id、相同 Journal identity、ready |
| test_process_death_after_destroy_before_ack | exit code 72；draining；独立 inspect 为 None；重跑后 destroyed |
| test_two_processes_compete_for_one_slot | 两个实际进程同时请求，恰好一个取得 lease；leased 行数为 1 |
| test_lease_renew_expiry_tombstone_and_new_identity | 注入时钟 100，续租至 115；115 时拒绝旧请求，回收旧身份，新请求取得不同资源和 Journal |
| test_identity_replacement_never_released_to_pool | 外部替换目录 Journal 后拒绝访问和删除；状态 draining，另一个申请不能获得错误资源 |
| test_expiry_during_action_does_not_return_authorized_receipt | 操作已进入独立 Journal pending，但 lease 过期后控制面拒绝把它返回为有权回执 |
| test_real_execution_and_diff_import | 真实固定算术子进程从失败到 4/4 passed，报告与当前 Workspace head 绑定 |

这不是只验证一个状态字符串：每个故障分支核对 Provider 目录/Journal identity、真实进程退出码、数据库状态及重领结果。进一步的 Workspace 版本、内容寻址与报告导入将在 [Workspace Versions](../05-execution-environment/workspace-versions.md) 深入；可直接读 [12.17 参考实验](../12-hands-on/sandbox-lifecycle.md)。

## 5. Warm Pool：让延迟降低，而不是把身份复用成漏洞

预热池提前创建兼容资源。模板应绑定不可变 image digest、资源规格、网络政策、runtime class、区域和必要的兼容约束。认领时资源从可供分配的库存中原子移出，然后绑定租户和请求。

设符合模板的创建消耗率为 4 个/s，平均补充时长为 8s。在近似稳定条件下，补充路径平均需要约 32 个在途 provisioning 需求。它不是充分的库存数量公式：冷启动延迟分布、突发、创建失败、节点限额和现有预热库存都影响服务水平。若补充最大创建率只有 3 个/s，需求连续 4 个/s，即便起始有 40 个 ready，理想化情况下库存也会以约 1 个/s 消耗，迟早耗尽。不能仅调大初始 WarmPool 回避吞吐瓶颈。

已使用过的资源能否回池，是一项独立安全决策。destroy/replenish 比原地 reset 更容易给出清理边界但消耗更多创建成本；若允许快照恢复回池，必须验证挂载、残余进程、租户数据、凭证、网络和长期后台连接是否确实清除。不能只把 state 从 leased 改为 ready。

集群调度先按硬约束过滤（区域、runtime 能力、CPU/memory、隔离、镜像与存储兼容等），再按软约束评分（缓存命中、压力、网络距离）。资源预留和实际分配失败需追踪和对账；未知节点不能仅从租约过期推导已经销毁。

## 6. 对照两种真实控制面

固定版本 [E2B Runtime](../../projects/e2b.md) 的 placement 源码研究（commit a92d93a684fa…）区分容量准入拒绝、真正创建失败和不可重试请求。cold boot 与 snapshot resume 有不同路径；fcHandle.Resume 与 WaitForEnvd 划分了实例启动和可执行能力两个边界。这不是实跑 E2B，也未审计全链路孤儿清理。

[Kubernetes Agent Sandbox](../../projects/kubernetes-agent-sandbox.md) 的固定版本 fc1fc8199862… 源码研究展示 Claim adoption、ownership transfer、缓存 404 直接核对、WarmPool expectations 与 token bucket。控制面缓存中尚未看到的对象不一定不存在，未计入正在终止的资源也会导致错误补池。这里的 Kubernetes CRD 负责资源管理，不意味着某个特定隔离 Runtime 已配置或安全验收通过。

两者都说明调度不只是挑选空闲机器：需要持久认领、身份核对、容量边界、明确 readiness 与清理协议。

## 7. 练习与生产验收

1. 将 capacity=1 的池通过两次独立进程并发 acquire，解释为什么不能在事务外先 SELECT ready 再无条件绑定。
2. 创建资源后删除本地回执，如何判断是否可以使用同 id 再次 ensure？如果 Provider 不支持按稳定键查询，列出不能自动执行的操作。
3. 假设销毁请求超时但资源仍可能运行。画出从拒绝新调度、撤回路由、确认执行停止、数据保留到容量释放的条件转换。
4. 设计对比 cold create、warm claim 和真实首条命令的测量，记录 p50/p95/p99、资源预留、orphan count、reconcile lag、回收耗时。仅使用合成任务，指定镜像、区域、并发，区别容量拒绝与实际创建失败。

Sandbox 资源必须能证明自己是谁、被哪个任务合法持有、是否真的可用或已销毁。下一章转向一个更难的问题：如果机器已回收，哪些状态能够独立保存和恢复？

[隔离原理](./isolation.md) · [快照与恢复](./snapshots.md)
