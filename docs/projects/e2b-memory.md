# E2B：UFFD、内存后端与增量快照

> 2026-12-13 · L3（UFFD 握手、dirty metadata、CoW export 接口），固定 [a92d93a684fa](https://github.com/e2b-dev/runtime/commit/a92d93a684fa725609ec3b01addbbf3f69603796)。与 [E2B 生命周期研究](./e2b.md) 使用同一源码快照。

## 1. 为什么延迟加载 guest memory

预启动的 MicroVM 快照包含设备状态、内存及文件系统版本。直接读取完整内存文件再启动会使恢复时间随镜像大小增长。按需加载将这部分成本移到实际缺页访问路径；工作集远小于配置内存时可减少初始读取，但会增加首次触碰页面的延迟，不能保证所有负载更快。

![UFFD memory backend](/diagrams/e2b-uffd.svg)

## 2. MemoryBackend 接口与生命周期

[memory_backend.go](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/uffd/memory_backend.go) 定义 Start、Stop、Ready、Exit、DiffMetadata、Prefault、PrefetchData、Memfd / PeekMemfd 和 ServeStats 等契约。Handler 进一步提供 memfd 尺寸、同步写保护模式和安装去重开关。

特别是 Start 不应阻塞等待一个只有运行中的 VM 才会发起的外部握手，否则失败清理可能与启动相互等待。这是异步资源初始化需要显式定义的活性约束。

## 3. UFFD 的进程间握手

[uffd.go L207–345](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/uffd/uffd.go#L207-L345) 的 handle 通过 Unix socket 接收 Firecracker 的消息，解析内存 region mapping 与 Unix rights。接受一个 UFFD 文件描述符，或额外一个 memfd 描述符；拒绝被截断的数据和不符合数量约束的描述符。

随后构造 memory mapping，并将 memfile（只读块设备）交给 NewUserfaultfdFromFd。第二个 fd 存在时创建 memfd 映射；成功建立 handler 后关闭 readyCh，调用 Serve 处理缺页。失败和退出路径管理 fd 所有权，防止重复关闭或遗留描述符。

概念上，guest 首次访问缺失页面触发缺页，用户态 handler 从快照内存源读取所需内容并安装页面。本文核实的是握手到 Serve 的入口，尚未逐函数核查 Serve 内部的调度、UFFDIO_COPY 和对象存储读取链；因此不声称已验证每个 fault 的具体实现。

## 4. Dirty / Empty 集合与写保护模式

[DiffMetadata L400–492](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/uffd/uffd.go#L400-L492) 先从 handler 导出 page states。根据源码注释，这发生在 vCPU 暂停、已有 fault worker 收敛之后。

| 模式 | Dirty 来源 |
|---|---|
| useTrackerDirty 且 sync-WP | 用户态 tracker 的页面状态 |
| useTrackerDirty 且非 sync-WP | 返回错误，拒绝生成不可靠差异 |
| 常规分支 | Firecracker 的 DirtyMemory 结果，并在 sync-WP 时记录与 tracker 的差异 |

关键不变量：如果一页既出现在 empty 集合又出现在 dirty 集合，必须以 dirty 为准。源码通过 AndNot 去除重叠；否则被写过的零页可能在恢复时被错误恢复为零。

异步 WP 模式下，内核可以在用户态未收到同步 WP 事件的情况下解除写保护，因此不能用同一 tracker 假设覆盖所有写入。源码明确采用 fail-closed 处理，而不是在不兼容模式下默默生成可能损坏的快照。

## 5. CoW export 的暂停窗口

[memory_backend.go](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/uffd/memory_backend.go) 的 CoWExporter 是可选能力：BeginCoWExport 必须在 VM 暂停时为 dirty set 建立写保护和导出窗口，之后才能恢复 guest 并在后台 sweep；调用者还必须处理取消与 EndCoWExport。

[uffd.go L514–535](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/orchestrator/pkg/sandbox/uffd/uffd.go#L514-L535) 需要有效 handler 与 memfd，任一缺失返回 ErrCoWExportUnsupported；调用方可退回同步复制。PeekMemfd 与 Memfd 所表达的所有权语义不同：前者不转移 fd，供运行 VM 的原地快照使用。

这里仅核实能力接口和前置条件，未深入 CoWWindow 内部并发读写协议，也未证明所有配置都能采用该优化。

## 6. 工程意义与目标环境

如果设计可迁移的 Sandbox，至少区分 VM restored、envd ready、working set warmed 与 remote snapshot ready。测量启动时间时同时记录首次命令、首次大文件访问、缺页数量、p95/p99、网络读取和快照链深度。快照正确性优先于暂停耗时优化。

Linux 5.15 不应直接从 userfaultfd 概念推导可运行这一版本：需核查实际 Firecracker 版本、内核配置、设备权限、memfd/WP 能力、hugepage、feature flags 及 fallback。本文未实际部署或进行兼容性验证。

关联：[E2B Runtime](./e2b.md)、[CubeSandbox](./cubesandbox.md)、[恢复语义对比](../architecture/recovery-semantics.md)。
