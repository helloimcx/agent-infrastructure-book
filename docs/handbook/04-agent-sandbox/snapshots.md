# 4.3 Snapshot：从本地保存到跨节点恢复

> V3 正文 · L1 快照依赖、发布和恢复推导；L2 Firecracker 官方快照文档（2026-12-29 查阅）；L3 固定 E2B/CubeSandbox 与本书 ManifestCAS 源码；L4 两个本地独立对象目录的部分传输和损坏恢复测试。未运行 VM 或真实跨节点对象存储。

R1 的修复写入了 Workspace W@v3，随后仍在后台运行一次测试。用户关闭设备，平台想节约算力并删除当前 Sandbox。应当保留什么？

如果仅保存文件，正在运行的进程消失。如果保存 VM 内存，尚未上传的磁盘 overlay 可能缺失。如果快照已经发布，但在 capture 前发出的 PR 创建请求尚未有回执，恢复到旧 VM 也不会撤销远端动作。必须先定义所要恢复的对象与证据，而不是直接选择完整 VM。

## 1. 三种恢复对象，不同的保证

| 粒度 | 最小状态 | 能恢复 | 不能由此推断 |
|---|---|---|---|
| Workspace 历史版本 | 文件路径、内容、版本、引用 | 重建指定代码树 | 进程、后台测试结果、依赖环境都存活 |
| 文件系统/块设备快照 | 磁盘状态、底层基线或分块索引 | 恢复保存时的磁盘视图 | 内存、应用已提交事务或外部操作一致 |
| VM snapshot | guest 内存、设备状态及相匹配磁盘/设备配置 | 在兼容条件下恢复 guest 运行态 | 外部连接、身份、撤销权限或业务事务回滚 |

对只需要 R1 的代码和日志的 Coding Agent，文件级版本与可重复启动的工具环境通常足够；对长时间训练、复杂浏览器或有大量内存态的桌面会话，完整机器状态可能有价值。选择需比较复现成本、驻留资源成本、恢复时延、兼容性与秘密保留范围。

Firecracker 的[公开快照技术说明](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/snapshot-support.md)和[版本兼容说明](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/versioning.md)区分 VM 状态、内存文件、磁盘及恢复的宿主资源配置。实际部署必须固定版本和兼容矩阵，不把任意版本的快照格式视为永远可读。

## 2. 先冻结一致性边界，再发布引用

一个可恢复 checkpoint 不只是一个大文件。假设某次文件修复前后为 W@v2 和 W@v3，而新 VM 内存指向写入 W@v3 的后台进程。如果保存的是 v2 磁盘加 v3 内存，将两份分别有效的快照组合，也未必产生一致的对象。先停止新执行或在应用/文件系统定义的边界 capture，再明确快照语义是 crash-consistent 还是 application-consistent。后者需要应用配合，不能由暂停 VM 自动推出。

教学设计的发布步骤：

1. 固定 snapshot_id、基线与输入版本，登记 capture intent。
2. 得到本地完整对象集合和 manifest，校验引用完整性。
3. 将对象传至授权目标存储，保存大小、内容摘要、目标位置及兼容元数据。
4. 核对每个必要依赖在恢复端确实持久可读，发布 remote-ready 指针。
5. 恢复时根据指针校验目标环境、对象和授权，再重建，不能仅凭本地 ready。

![快照发布与恢复](/diagrams/snapshot-publication.svg)

图 4-4：capture、本地完成、远端发布与可实际恢复都是不同的事实。对象存储的条件写入、持久性和读一致性需按实际协议确认。

对一个存在基线依赖的快照 S，可定义目标 D 上的恢复资格：

```text
Ready(S, D) =
    published(S, D)
    AND all_required_dependencies_verified(S, D)
    AND compatible(S, destination_environment)
    AND authorized(S, current_principal)
```

发布前核对目标依赖，恢复时重新校验；即使已发布，存储损坏或权限撤销仍可能令 Ready 不成立。摘要只能验证内容，不能证明发起者合法。删除源节点前不要只看上传任务的进度条；要先验证需要保留的 checkpoint 的所有恢复对象。

## 3. 内容寻址到底保存了什么？

固定版本 [reference/manifest_cas.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/manifest_cas.py) 使用两个命名空间：

```text
tenant/blobs/<sha256 of UTF-8 bytes>
tenant/manifests/<sha256 of canonical compact JSON>
```

compact manifest 的 files 列表保存 path、version、sha256，不内联正文。写入时先发布每个 blob，再发布 manifest；读取时逐个检查摘要、大小和路径，再重新生成完整 payload、核验 manifest_id。

本地 `_put` 先将对象写入临时文件并 fsync，通过硬链接发布到内容地址，不覆盖已有地址；随后重新读取校验，并同步目录。这个 bounded 实验说明本地不变对象的发布边界，不是远端事务协议、全集群断电持久性或授权网关证明。

注意 CAS 可能指 content-addressed storage（本节）或 compare-and-swap（下节 Workspace head）。前者保存不可变对象，后者条件推进可变权威指针。两者缺一不可，也不能因 sha256 可计算就把它当作授权令牌。

### 3.1 实验：manifest 到了，不代表依赖到齐

本书新增 `reference/v3_snapshot_publication.py` 使用已有 ManifestCAS 实际写入两个独立临时存储目录。先保存 R1 的两个源文件，分别包含正确和错误加法，共两个不同内容对象；再修复 calculator.py，令其内容和 adjustment.py 相同，文件版本变为 2。源存储仍只有两个 blob，但两个 manifest ref 不同。

随后有意将旧版 manifest 和一个 blob 先复制到另一个目录。此时目录中 manifest 文件真实存在，但恢复 get() 抛 FileNotFoundError。补齐缺失 blob 后实际物化，逐文件比较字节；然后只破坏目标的合成 blob，get() 必须拒绝。源存储不受影响。

![图 4-5：对象到齐和校验是恢复前置条件](/diagrams/v3-snapshot-dependencies.svg)

图 4-5：目标 manifest 可见但缺少 blob 时不具备恢复资格；补齐后物化，内容损坏时再次拒绝。[查看原图](/diagrams/v3-snapshot-dependencies.svg)。

运行：

```bash
python reference/v3_snapshot_publication.py
python -m unittest discover -s reference -p test_v3_snapshot_publication.py -v
```

Darwin arm64、Python 3.12.15 实际输出：

```json
{
  "manifest_visible_before_blobs": true,
  "partial_restore_rejected": true,
  "restored_manifest_matches": true,
  "materialized_bytes_match": true,
  "corrupt_restore_rejected": true,
  "source_unaffected": true,
  "source_blob_counts": [2, 2],
  "version_refs_different": true
}
```

复制是同一宿主的实际文件操作，不模拟某个远端对象存储的复制一致性，不建立真正的 remote-ready 指针，也未捕获内存或进程。实验验证内容地址对象的恢复依赖和损坏拒绝，生产实现还需正确发布指针、原子安装、持久跨节点传输与保留策略。仓库另有 S3 参考实验，后续生产章将单独验证。

## 4. 增量、CoW 和按需加载为何减少延迟？

完整内存快照有一个简单的带宽下界。假设 8 GiB 内存需要全部上传，有效吞吐 100 MiB/s，仅传输就需要 8192/100≈81.92 秒。若当次只改变 500 MiB 且增量表示没有额外成本，则增量部分约 5 秒。这是假设算术，不是任何项目的性能测量；实际还包括 dirty tracking、压缩、加密、磁盘同步、元数据和依赖验证。

CoW 通过共享不可变基线，仅记录新版本的改变。当两个克隆写入同一逻辑页时，后续读取需要明确该实例自己的 overlay，而不是直接修改基线。增量链降低写入与传输成本，却增加了恢复读取依赖、元数据复杂度与 GC 成本。删除一个基线前必须确认没有尚在使用的后代或正处于恢复/发布中的引用，必要时先将链重组为完整基线。

按需内存加载将部分恢复成本从启动阶段移到首次访问。E2B 固定版本的 [UFFD 相关源码研究](../../projects/e2b-memory.md) 已核实部分握手、dirty metadata 和 CoW export 路径：在页缺失时需从对应内存后端获取内容；恢复快并不意味着第一次访问大量工作集也快。因而应区别 VMM restore、envd/执行服务 ready、首条命令、首次工作集触达和稳态 I/O，不能只比较 SDK 的创建 API 延迟。

[CubeSandbox 源码研究](../../projects/cubesandbox.md) 中本地快照与远端发布采用不同状态，亦说明源节点丢失时 local-ready 不能作为跨节点恢复证据。本书未运行这两个实际 VM 集群。

## 5. RPO 与 RTO：快照频率不等于可恢复时刻

假设每分钟产生本地快照，t=0 的状态已在目标存储完整发布，t=1、2、3 的版本仍在上传。t=3.5 时源节点永久丢失；如果没有其他可信复制，则最新已确认的远端恢复点仍是 t=0，潜在状态损失窗约 3.5 分钟，而非每分钟一份就保证 RPO=1min。

RTO 则至少包括调度、获得兼容目标节点、校验和读取必要对象、实例启动、执行服务 ready、恢复应用与核对外部操作。具体哪些阶段可并行取决于依赖图，不宜直接将所有平均时间相加当作尾延迟。应分别记录每一项耗时，并以真正可继续执行 R1 的时间验收。

## 6. 与 Run、授权和外部副作用衔接

推荐 checkpoint manifest 包含 Run ID 与事件游标、Session leaf/revision、Workspace ref、可选 VM 快照 ID、未确认 operation IDs、目标存储 publication state 和兼容性约束。运行时恢复顺序：取当前有效 lease，校验 checkpoint 所有引用，根据需要恢复环境，重查外部动作和当前授权，再重建模型上下文。

内存和磁盘中可能包含旧 token、用户文件、进程权限或后台连接。恢复时必须重新检查当前权限，而不是使用快照内的历史凭证当作授权。跨租户模板需要明确的共享授权和去敏感化；内容摘要不替代租户隔离、加密、保留期与访问审计。来源不可信的 VM snapshot 是高权限输入，不应直接加载到生产环境。

例如 PR 创建已在外部成功，VM 恢复到尚未收到回执的旧状态，不能用该状态证明 PR 不存在。只有外部查询、稳定幂等合同或明确的对账决策可以处理这一事实；这与 [Durable Execution](../03-agent-runtime/durable-execution.md) 是同一个机制，不因快照粒度改变。

## 7. 练习

1. 在实验中仅复制 manifest，或替换一个目标 blob 内容，再执行 get。解释为何对象存在和完整性验证必须分开。
2. 给定基线 8 GiB、每日 24 个增量各 500 MiB 且存在页重叠，列出最坏依赖大小和重组基线的时机。区别逻辑变化量和实际物理存储量。
3. 为一个保存着浏览器会话的 Run 定义 checkpoint，明确哪些持久状态可以恢复、哪些 TCP/权限状态必须重新建立。
4. 设计上传中断、源节点丢失后远端恢复、目标不兼容与 GC 竞争的测试。说明如何证明 RPO 与恢复正确性，而非只证明 create API 返回 200。

[上一章：Sandbox 生命周期](./lifecycle.md) · [下一章：Workspace 版本](../05-execution-environment/workspace-versions.md) · [恢复语义对比](../../architecture/recovery-semantics.md)
