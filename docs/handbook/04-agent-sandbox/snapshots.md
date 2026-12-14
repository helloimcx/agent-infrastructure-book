# 4.4 Snapshot：从本地保存到跨节点恢复

长时间运行的 Agent 可能保留编译进程、浏览器会话与编辑器状态。保存一个文件树可以恢复代码，却不能恢复正在运行的进程；保存整个 VM 也不能让外部服务回到过去。因此首先要定义恢复对象，再选择快照技术。

## 1. 三种快照粒度

| 粒度 | 内容 | 恢复语义 |
|---|---|---|
| Workspace 版本 | 文件树、内容对象、分支 | 重建文件历史 |
| 文件系统快照 | 文件或块设备状态 | 恢复磁盘视图 |
| 完整 VM 快照 | guest 内存、设备状态及匹配磁盘 | 在兼容环境恢复运行态 |

Workspace commit 不保证磁盘之外的进程状态；完整 VM snapshot 也不保证外部 TCP 连接、业务事务与 Agent Run 状态一致。Firecracker 的[快照说明](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/snapshot-support.md)与[版本兼容说明](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/versioning.md)列出具体限制，实际使用必须固定版本核查。

## 2. 一次安全发布需要经过哪些边界

![快照发布与恢复](/diagrams/snapshot-publication.svg)

建议先停止新执行或建立明确的业务一致性点，随后协调 guest、磁盘和内存 capture，生成带内容校验及兼容性描述的 manifest。恢复需要的所有对象完成持久化后，才发布 remote-ready 状态。若平台仅支持 crash-consistent 快照，不能宣称数据库等应用已完成事务级一致保存。

本地完成与远端可恢复是两个时间点。源节点在异步上传期间丢失时，最新本地版本可能无法跨节点恢复。[CubeSandbox remote_status 研究](../../projects/cubesandbox.md)展示了局部状态协调的具体实现。

## 3. 增量、写时复制与按需加载

完整复制一块 8 GiB 内存需要读取与写入大量数据；若工作负载只修改 500 MiB，增量快照可能降低传输开销，但必须正确记录 dirty pages、基线与依赖链。这里的大小是假设，不是实测压缩比。CoW 可使父版本保持不变，子实例只记录自身变化；代价包括写放大、元数据与垃圾回收成本。

[E2B UFFD 源码研究](../../projects/e2b-memory.md)核实了 Firecracker 与用户态内存后端的握手、dirty metadata 和 CoW export 的部分前置条件。延迟加载将部分恢复成本移到首次访问，因而必须分别测量 VM 恢复、执行服务 ready、首条命令和首次工作集访问。

增量链的每个基线都要保持可达；删除父快照前需确认后代引用，或先生成新的完整基线。内容对象上传完成并不代表 manifest 已提交；失败重试应基于稳定版本 ID 与校验，而非再次创建未知数量的快照。

## 4. 兼容性、网络与安全

恢复请求至少检查目标 CPU 特性、架构、VMM/guest 版本、设备、存储布局、镜像 digest、网络身份和隔离策略。克隆多个实例时，地址、机器身份、会话秘密等可能需要重新生成或重新授权。不要将来源不可信的快照直接加载到生产环境。

内存与磁盘中可能保留 API token、用户文档及进程数据。快照需要租户范围授权、完整性验证、加密、短期下载能力和保留期限；删除应覆盖引用及相关对象。恢复旧快照后必须重新检查当前授权，不能复活已撤销的权限。

## 5. RPO 与故障演练

假设每分钟产生本地快照，t=0 的版本远端已完成，t=1、2、3 的版本仍在上传，t=3.5 源节点永久丢失。此时可确认的恢复点仍为 t=0，潜在文件状态损失窗口约 3.5 分钟，而非 1 分钟。实际 RPO 还受应用一致性点和依赖对象可用性影响。

测试应覆盖上传中断、部分对象丢失、manifest 提交失败、源节点故障、目标不兼容、克隆网络冲突及恢复后操作账本对账。不能仅因 SDK restore 返回成功就认定任务完整恢复。

## 6. 如何与 Agent Run 结合

建议 checkpoint manifest 关联 Run ID、event seq、Session leaf、Workspace 版本、可选 VM snapshot、operation ledger 水位和 publication state。恢复者先取得有效租约，再校验 manifest、恢复环境、核对外部动作、重建模型上下文。

对于本书的 Coding Agent，若依赖和测试能快速复现，文件级版本可能已经足够；对于复杂桌面会话，完整 VM 快照更有价值。设计选择应以恢复目标、工作集、实际成本和安全要求驱动。

本章为参考设计，未运行实际 Firecracker 或 CubeSandbox 集群。延伸：[恢复语义对比](../../architecture/recovery-semantics.md) · [状态所有权](../../architecture/state-and-checkpoints.md)。
