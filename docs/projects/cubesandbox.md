# CubeSandbox：MicroVM 管理与 Cubestor 跨节点存储

> 2026-12-13 · L3（仅 remote_status 协调与存储接口）；架构与 v0.9.0 功能为 L2。固定 [80159effc33e](https://github.com/TencentCloud/CubeSandbox/commit/80159effc33e324dc3aa73ec0c33d7208331d1b3)。未运行真实集群或性能测试。

## 1. 分层架构

[架构总览](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/docs/architecture/overview.md) 将系统分为 API、集群控制面和节点本地执行面。

| 组件 | 主要职责（文档级） |
|---|---|
| CubeAPI | E2B 兼容 REST 与内部 RPC 转换 |
| CubeMaster | 节点选择、生命周期协调 |
| Cubelet | 节点侧 VM、镜像及存储操作 |
| CubeShim | containerd Shim v2 到 MicroVM 的衔接 |
| CubeHypervisor | RustVMM / KVM 虚拟机执行 |
| CubeProxy、CubeVS、CubeEgress | 入站路由、网络转发及出站访问控制 |
| CubeCoW / Cubestor | 模板、快照及工作卷的存储实现 |

上述链路是固定版本文档的系统设计，并非逐个函数验证。尤其不能将总览中的 Redis 单一状态源叙述扩展到所有新版持久化目录：本次阅读的 remote_status reconciler 明确使用 GORM 数据库表更新快照状态。需要按具体资源区分数据所有权。

## 2. v0.9.0 的变化

[2026-12-11 v0.9.0 发布记录](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/docs/changelog/v0.9.0.md) 介绍 Cubestor、本地自动恢复和跨节点故障恢复、创建时资源扩展、计算节点灰度升级、生命周期 Webhook 与 Rust cube-envd 等能力。旧 S3lvol 后端和腾讯云 Terraform deployer 被标记弃用，计划在 v1.0.0 移除，并非在 v0.9.0 已移除。

这次优先研究 Cubestor，因为跨节点运行不仅需要调度器选出另一台主机，还要求目标节点能读到一致、完整、兼容的快照。

## 3. 存储热路径与共享基线分离

![Cubestor 本地与远端就绪](/diagrams/cubestor-readiness.svg)

[Cubestor 存储架构](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/docs/architecture/cubestor-storage.md) 解释三类设计：

- 本地 XFS reflink：低成本派生文件，依赖本地磁盘，不能直接提供跨节点共享。
- JuiceFS 共享文件系统：节点间直接访问共同文件，但执行期 I/O 可能经过 FUSE 和共享元数据路径。
- Cubestor：本地 XFS 工作层叠加共享基线，由 cubestord 经本地块设备暴露 memory/rootfs。读取未命中时按需取共享块，新写入留在本地；在需要共享快照时再同步增量。

关键不是 CoW 本身，而是将**在线 I/O、同节点快照、跨节点发布**分成不同的成本与完成边界。文档还描述 FOLLOW 模式从不可变父卷读取未修改块以利用父 inode 页缓存；父卷可变时不能无条件采用该优化。上述数据路径尚未审计 cubestord 的代码。

## 4. remote_status：源码中的异步发布协议

源码：[CubeMaster/pkg/remotestatus/reconciler.go](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/CubeMaster/pkg/remotestatus/reconciler.go)、[Cubelet/storage/cow/remote.go](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/Cubelet/storage/cow/remote.go)。

后者定义 RemoteUUIDs（rootfs、memory、metadata）、RemoteStatus、Uploader.Upload / UploadStatus 和 Activator 接口。本地 XFS 不实现上传接口。这明确了本地卷生命周期与远端发布能力的区别。

Master 侧的 Start 启动周期 reconcile，当前代码间隔为 5 秒。WatchPause / WatchSnapshot 则在单次操作留下 inprogress 后启动有限时间的观察，查询 Cubelet 的 Snapshot.Status；单个 watch 最长 5 分钟，之后由周期扫描继续处理。watch 使用 context.WithoutCancel，说明观察工作可脱离原请求取消；这不意味着原上传任务一定成功。

settleItem 根据节点标识与地址定位 Cubelet，调用 Status。暂未完成或者查询错误不会直接变成 failed；明确终态才更新数据库。如果导出列表可用，remotePackageDefect 还核对 metadata、memory 与快照模式：完整快照必须包含内存，filesystem-only 不应包含内存。旧记录或未记录导出列表的 pause 包不走这一检查。

数据库更新以 snapshot_id 且 remote_status=inprogress 为条件。多个 Master 竞争完成更新时，后写者不会覆盖已经提交的终态。此 CAS 是局部状态转换保护，不等于所有数据写入、删除和跨节点恢复事务已经审计。

## 5. 本地完成不等于远端可用

文档说明本地 capture 完成后就可能返回快照 ID，远端仍为 inprogress；增量数据与元数据发布完成后才标 ready。跨节点放置还需要目标 CPU / kernel 等兼容条件。

这直接影响故障恢复目标。如果节点在本地快照成功、共享发布结束前丢失，不能承诺这次快照在其他节点恢复。RPO 必须以最后确认可恢复的远端 checkpoint 计算，而非最后一次本地 API 成功时间。

进一步区分主动暂停、故障重启、从模板重建与恢复同一个运行中的进程。网络连接和已发生的外部动作不能仅依靠 VM 内存恢复而自动保持一致。

## 6. 验证计划（未执行）

| 场景 | 关键指标与判定 |
|---|---|
| XFS / JuiceFS / Cubestor 相同负载 | 本地随机 I/O、p99、首次缺页和热缓存 |
| 本地 snapshot 与远端 ready | 两种延迟分别统计，监测上传积压 |
| 上传中断、Master 重启 | inprogress 不被错误标为 ready；观察是否可收敛 |
| 源节点永久失联 | 以最后远端 ready 快照计算 RPO；核对文件内容和进程状态 |
| 跨节点 CPU / kernel 不兼容 | 应在恢复前拒绝而非错误启动 |
| Linux 5.15 | 逐项核对 KVM、XFS reflink、NBD/NVMe、eBPF 和其他功能的实际要求 |

官方性能数字没有在本研究中复现；不能与其他厂商在不同环境中报告的冷启动数字直接排名。下一次源码研究应深入 Cubelet create/restore、CubeShim 与实际 Cubestor sync 和块设备实现。

关联：[E2B Runtime](./e2b.md)、[跨后端状态与检查点模式](../architecture/state-and-checkpoints.md)。
