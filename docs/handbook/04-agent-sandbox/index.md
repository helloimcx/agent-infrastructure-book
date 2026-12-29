# 第四篇：Agent Sandbox

Agent 可以生成任意命令与程序。Sandbox 的目的是在允许有用操作的同时限制其对宿主、其他租户、平台凭证和外部系统的影响。它不是一种固定产品，也不等于 Docker。本篇讨论隔离、调度、快照、网络与执行协议。

## V3 阅读顺序

1. [隔离原理](./isolation.md)：为何工作目录、环境变量和资源限制分别不足以构成 Sandbox。
2. [生命周期与集群放置](./lifecycle.md)：稳定资源身份、原子领取、未确认创建/删除和真实本地故障实验。
3. [Snapshot](./snapshots.md)：保存什么、如何核验恢复；再进入 Workspace 与远端执行。
4. [方案比较](./comparison.md)：将原理用于真实选择。不同供应商的能力仍需按固定目标环境验证。

## 4.1 底层隔离机制

先运行真实本机 POSIX 反例，区分路径、秘密、资源约束，再读 Linux 容器、用户态内核、独立 guest kernel 的调用路径和固定 Docker 配置。[隔离原理](./isolation.md) 给出源码、失败边界和实际测试。本机 Darwin 不是 Linux 安全隔离的实测证据。

## 4.2 生命周期与稳定资源身份

资源 create 成功、确认 ready、租户领取以及实际回收都是不同事实。只在证实 Provider identity 后认领或清理；不因控制面超时就回收预算。[生命周期](./lifecycle.md) 有真实子进程退出及同键恢复实验。

## 4.3 预热池与集群放置

Warm Pool 在模板兼容范围内提供库存，未确认回收仍占容量。如何区分预热消耗与补池吞吐，并阅读 E2B/Kubernetes 真实控制面代码，见 [生命周期与集群调度](./lifecycle.md)。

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
