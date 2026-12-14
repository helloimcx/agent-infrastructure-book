# 第四篇：Agent Sandbox

Agent 可以生成任意命令与程序。Sandbox 的目的是在允许有用操作的同时限制其对宿主、其他租户、平台凭证和外部系统的影响。它不是一种固定产品，也不等于 Docker。本篇讨论隔离、调度、快照、网络与执行协议。

## 第二版深化章节

- [4.1 从系统调用到虚拟机边界](./isolation.md)
- [4.4 Snapshot：从本地保存到跨节点恢复](./snapshots.md)

## 4.1 底层隔离机制

Linux namespace 改变进程可见的资源视图；cgroup 控制资源分配；capabilities 拆分特权；seccomp 限制系统调用；LSM 和挂载策略进一步约束访问。普通容器共享宿主内核，配置错误或内核漏洞会影响安全边界。gVisor 将大量系统调用处理移到用户态内核；Kata、Firecracker 等以虚拟机机制引入独立 guest kernel。不同机制的兼容性、性能、设备支持与运维复杂度各异。

| 方式 | 主要隔离边界 | 典型取舍 |
|---|---|---|
| 受限进程 | OS 进程权限 | 简单，但同宿主安全边界有限 |
| 容器 | namespace / cgroup / 策略 | 启动及生态便利，共享内核 |
| 用户态内核 | 系统调用中介 | 较强隔离设计，兼容性需验证 |
| MicroVM | 硬件虚拟化 + guest kernel | 独立内核，要求虚拟化及生命周期管理 |

没有一种机制在任何配置下都绝对安全。即使使用 VM，也要限制宿主设备、管理 API、网络、镜像来源和元数据服务。详见[底层隔离技术](./isolation.md)。

## 4.2 生命周期与稳定资源身份

Sandbox Manager 接受 create 请求后分配稳定 ID，保存模板版本、租户、资源配额、运行时类别和当前 generation。节点启动真实容器或 VM，报告 observed state。控制面只在实际执行服务就绪后标记 ready。创建 API 成功、Pod Running、远端首条命令可执行是不同事实。

销毁需要先拒绝新请求，再取消或等待执行、清理路由与凭证、按策略处理持久卷并释放资源。节点失联时 desired state 和 observed state 可能长时间不一致，因此控制面需要对账孤儿环境、过期租约和资源预留，而不是依赖一次 RPC 成功。

## 4.3 预热池与集群放置

预热模板应按镜像 digest、CPU/内存规格、隔离类别、区域、网络策略及兼容性划分。不可把一个已处理真实用户数据的环境简单交回公共池。预热命中降低冷启动成本，但库存需要占用资源，补池也消耗控制面 QPS。

例如峰值消耗 10 个/秒，补池平均耗时 3 秒，稳定需求下约有 30 个实例在补充过程中被消耗。这不是充分的库存公式，还需考虑突发、创建失败、资源上限、缓存命中和成本。库存测量应区分 ready、provisioning、claimed、terminating，而不是只统计 Pod 数量。

[Kubernetes Agent Sandbox](../../projects/kubernetes-agent-sandbox.md) 的认领意图、所有权转移、expectations 和限速补池提供了真实控制面案例。[E2B](../../projects/e2b.md) 体现容量拒绝与启动失败分类；[Substrate](../../projects/substrate.md) 则将高频 Actor 激活从低频 Pod 供给中拆开。详见[生命周期与集群调度](./lifecycle.md)。

## 4.4 快照与克隆：究竟保存了什么

文件系统快照保存文件或块设备状态；完整 VM 快照还包括 guest memory 和恢复所需设备元数据。前者适合重建代码工作区，后者适合保留复杂进程状态，但要求更严格的兼容性。二者都不能撤销已经发送给外部服务的请求。

快照可以基于 CoW、增量 dirty pages 和共享不可变基线降低复制成本。E2B 的 UFFD 后端使内存页可按需加载；首次访问仍可能受缺页与远端存储延迟影响。CubeSandbox 的 Cubestor 将本地快照与远端发布分开，因此本地成功不代表跨节点可恢复。详见 [UFFD](../../projects/e2b-memory.md)、[CubeSandbox](../../projects/cubesandbox.md)。

恢复前至少校验模板、CPU 特性、运行时版本、内核及设备配置、文件与内存快照的匹配关系和对象校验。若只能恢复文件，应明确降级为环境重建，而非宣称原进程恢复。

## 4.5 网络、存储与远端命令

控制面处理身份、生命周期和路由解析；执行数据面传输命令、文件与输出；出站面处理网络策略。三者不一定使用同一网关。[OpenSandbox](../../projects/opensandbox.md) 的统一接口与异构后端研究说明应将公共契约与后端能力矩阵分开。

网络默认拒绝不需要的目标，按任务允许特定域、端口和协议；代理校验重定向、解析后的地址及凭证适用范围，避免通过 DNS、私网和元数据服务绕过。存储应隔离租户目录、挂载权限、文件大小和磁盘配额。任何从执行环境上传的产物都是不可信输入。

远程执行的接口建议分为 start、get、subscribe、cancel。start 返回 execution_id，输出按独立流及 offset 或 seq 读取；get 返回退出状态。取消发出后需等待确认。SDK 断线不等于命令停止。远端服务若不提供状态查询或可恢复日志，就不能无条件承诺断线续接。

## 4.6 如何进行选型验证

针对相同镜像、资源规格、节点、网络和并发，分别测量 cold create、warm claim、ready、first exec、持续 I/O、快照创建、远端 ready、恢复与删除。安全测试检查租户隔离、宿主文件、元数据服务、网络与凭证可见性。异常测试覆盖节点失联、配额耗尽、重复创建和上传中断。

Linux 5.15 目标环境尤其需要逐项检查 KVM、cgroup、内核配置、文件系统、网络、userfaultfd 特性、运行时二进制与 Kubernetes 版本。不能仅凭某 VMM 的最低内核版本推断整套平台兼容。本书尚无此环境的实测结果。

- [Sandbox 方案比较](./comparison.md)
- [控制面三类模型](../../architecture/control-plane-models.md)
- [状态所有权与检查点](../../architecture/state-and-checkpoints.md)

[上一篇：Agent Runtime](../03-agent-runtime/) · [下一篇：执行环境](../05-execution-environment/)
