# E2B Runtime：节点调度与 MicroVM 生命周期

> 研究日期 2026-12-13 · L3（限定于 placement 与 sandbox factory）· commit [a92d93a684fa](https://github.com/e2b-dev/runtime/commit/a92d93a684fa725609ec3b01addbbf3f69603796)。未部署 Firecracker 集群，未进行性能或安全审计。

## 1. 控制面与节点执行面

![E2B Runtime 分层](/diagrams/e2b-runtime.svg)

固定版本的 [ARCHITECTURE.md](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/docs/ARCHITECTURE.md) 将 API、节点 Orchestrator、client-proxy、VM 内 envd 和模板构建拆分。API 负责租户、生命周期和节点选择；节点 Orchestrator 创建并管理 Firecracker 进程；client-proxy 根据路由记录转发；envd 提供 VM 内命令与文件服务。文档描述 Redis 保存运行态，PostgreSQL 保存持久实体，模板与快照文件由对象存储承载。

这部分属于官方文档证据（L2）。本文没有追踪 API handler 到 Redis 写入与路由更新的完整调用链，不能声称其跨服务事务已经验证。

## 2. Placement：调度分数之外的失败治理

[placement.go L175–244](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/api/internal/orchestrator/placement/placement.go#L175-L244) 的 placeSandbox 接收候选节点、调度算法、资源需求、标签约束以及可选的 preferred node。恢复场景中的亲和节点也必须满足 CPU 和特性要求；不能让亲和性覆盖兼容性。

L260–345 将容量耗尽、超时与已发生的创建错误区分；节点选择通过 algorithm.chooseNode 进入。L379 调用 node.SandboxCreate 触发节点执行。官方架构文档描述其中一种 best-of-K 策略，按 CPU 和 hugepage 压力采样选节点；本文未阅读全部算法实现，不能将该策略的具体权重视为源码已核实。

[placement.go L395–480](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/api/internal/orchestrator/placement/placement.go#L395-L480) 可看到重要的失败分类：

| 节点返回 | 调度处理 |
|---|---|
| 创建前 hugepage admission 拒绝 | 排除当前节点，本次不消耗正式创建尝试 |
| ResourceExhausted | 记录拒绝，计算退避，容量拒绝不永久排除该节点 |
| 节点状态拒绝 | 暂时跳过该节点，必要时再考虑 |
| 不可重试的请求错误 | 返回失败，而不是盲目遍历节点 |
| 其他创建失败 | 排除节点并计入尝试次数 |

这比简单的“选最空节点然后重试三次”更接近生产实现。关键是**把调度拒绝与实际启动失败分开计数**，否则并发突发会在没有真正启动 VM 的情况下耗尽重试次数。

## 3. Cold boot 与 snapshot resume 是两条路径

[CreateSandbox L1413–1600](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/sandbox.go#L1413-L1600) 明确采用 cold boot 的 Firecracker 配置，处理 CPU 和内存限制，建立 cleanup 链，初始化 rootfs、网络资源，再创建 fc.NewProcess。冷启动创建自身设备，不直接套用已有内存镜像的设备标识。

[ResumeSandbox L2029–2090](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/sandbox.go#L2029-L2090) 先加载模板 metadata，并在昂贵的内存、网络和文件系统初始化之前核对 vCPU、envd token 等恢复约束。恢复需要匹配快照元数据，不是把任意 rootfs 和 memfile 拼在一起。

| 资源 | 冷启动 | 快照恢复 |
|---|---|---|
| guest 状态 | 初始化新 guest | 恢复既有 VM 状态 |
| 内存 | 新启动过程 | 快照内存后端、缺页加载 |
| 文件 | template rootfs | snapshot 对应的 overlay |
| CPU/设备 | cold boot 配置 | 快照兼容条件 |
| cleanup | 失败释放已分配资源 | 同样必须回收部分初始化资源 |

注意：用户看到的 create API 不等同于 Go 函数 CreateSandbox。文档明确指出内存快照模板通常走恢复路径，filesystem-only 模板才需要 cold boot。本文未审计 API 到 factory 的所有分支。

## 4. 快照恢复、延迟内存加载与 readiness

[ResumeSandbox L2500–2660](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/sandbox.go#L2500-L2660) 创建 Firecracker handle，获取 snapfile 与 UFFD handler，将 rootfs overlay 和内存后端绑定为 Sandbox Resources。memfd 与同步 write-protect 模式受版本和 feature flags 控制，不能假定每个部署使用同一后端。

[ResumeSandbox L2740–2820](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/sandbox.go#L2740-L2820) 可定位 fcHandle.Resume 和 WaitForEnvd；VM 已运行与 SDK 能正常执行命令属于不同阶段。快速恢复将成本从预先读取全部数据移动到实际访问路径。启动延迟下降不代表所有工作负载 I/O 延迟下降；大量缺页、对象存储吞吐与预取效果仍可能影响首次任务。

快照是 VM 状态机制，不自动等于 Agent Session、模型上下文或外部任务的事务检查点。Agent 在 VM 内产生网络副作用后恢复旧快照，仍需处理外部系统当前状态。

## 5. 生命周期资源与故障收敛

两个 factory 都创建 Cleanup，并在函数错误返回时运行已登记释放逻辑。这说明初始化过程显式处理部分成功；不能据此证明跨节点失联后的孤儿资源完全消除。Resume 路径先登记 IP 与清理逻辑，再恢复 VM，以供节点网络处理查询。

对自研 Sandbox 平台的建议（L1）：API 对外只暴露稳定 sandbox_id，节点内记录 execution/lifecycle identity；所有异步清理需检查当前 generation，避免旧实例删除新实例路由。把 HTTP 请求期限与后端操作期限明确分开，不盲目将超时解释为创建失败。

## 6. 如何验证目标环境（待执行）

| 实验 | 观察项 |
|---|---|
| 同模板 cold boot / resume | create 至 envd ready、首次命令、首次文件读取 |
| 并发创建与 hugepage 压力 | 容量拒绝、实际启动失败、退避、p95/p99 |
| 模板缓存冷与热 | 对象存储读取、缺页等待、首次执行 I/O |
| 节点失联及重复请求 | 路由正确性、孤儿 VM、配额释放 |
| 快照跨节点恢复 | CPU/内核/Firecracker 兼容、存储及网络约束 |

尤其要在目标 Linux 5.15 主机实际核查 KVM、hugetlb、userfaultfd、运行时所需内核能力与版本门槛。本次没有验证 Linux 5.15 能完整运行当前 commit，不能仅根据 Firecracker 的最低要求判定 E2B 整套兼容。

## 7. 源码证据及待研究路径

- [架构文档](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/docs/ARCHITECTURE.md)
- [placement.go](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/api/internal/orchestrator/placement/placement.go)
- [sandbox.go](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/sandbox.go)

已核实节点选择调用、拒绝分类、冷启动、恢复工厂和 readiness 调用。未核实：REST handler 完整入口、最佳节点评分实现、pause 快照生成、UFFD 内部缺页处理、envd 协议、迁移管理和 Redis 一致性。下一轮应选其中一个端到端调用链继续，不能将 L3 扩展为全项目审计。

## 二期源码研究

[UFFD、内存后端与增量快照](./e2b-memory.md) 已核实握手、dirty metadata 和 CoW export 的接口与前置条件；Serve 内部 fault 路径、envd 仍待研究。
