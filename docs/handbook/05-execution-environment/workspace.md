# Workspace 与分层文件系统

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

为每个 Agent 复制一份完整工程目录会导致启动慢、磁盘占用大、并行分支难以管理。Copy-on-Write 将不变的 base 与可写差异层分离，在首次修改时产生私有内容。它不是进程或网络安全隔离的替代品。

## 数据模型

Base 是只读镜像或版本；Workspace 是一个可写视图；Checkpoint 是某一时刻可重用的状态；Artifact 是明确发布给用户的成果。把这些对象用稳定 ID 和权限关联。清理时要从根引用计算可达集合，避免删除仍被某个 Workspace 使用的共享块。

LayerFS 2.0 的架构文档描述了内容寻址、SQLite/PostgreSQL Store 和独立可写 overlay 的可分支 Workspace。这适合研究多个 Agent 从共享历史启动、分叉和回滚的问题。文件系统快照不等同于进程内存、网络连接或 Agent Session 的快照，完整恢复仍要协调各层。

## 验证方法

比较普通目录复制、Git worktree 与分层文件系统。使用大量小文件、依赖目录、稀疏文件和并发写入，记录创建时间、磁盘占用、写放大、checkpoint 时间与恢复正确性；测试跨 Workspace 写入不可见性、异常退出和 GC。Git worktree 主要管理 Git 工作树，不直接解决整个运行环境的快照问题。

源码案例：[LayerFS 2.0](../../projects/layerfs.md) 已核实 Workspace commit 的捕获、发布和安装边界，并列出 2.0 的平台与持久性限制。底层对象编码及崩溃一致性仍待审计。
