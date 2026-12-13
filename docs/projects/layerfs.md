# LayerFS 2.0：可分支工作区与持久共享历史

> 2026-12-13 · L3（仅 Workspace commit 主路径）；2.0 设计与限制为 L2。固定 [ccdf52584ed8](https://github.com/Ephemeral-AI-Lab/layerfs/commit/ccdf52584ed8f3e73a9d65fdee910a068a78d007)。未安装或运行上游测试。

## 1. Agent 的文件历史为什么应独立于计算

长任务不一定需要始终运行一个 VM。若 Agent 工作主要体现为文件变化，可以持久化共享文件历史，按需挂载写入工作区，在计算结束后提交变化并卸载。下一次任务可在另一计算激活中读取已提交版本。这样可以保留代码和依赖，但不能自动保留进程、PTY、网络连接、Agent transcript 或外部操作的完成状态。

![LayerFS 提交边界](/diagrams/layerfs-commit.svg)

## 2. 2.0 的四层结构

[架构文档](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/docs/architecture/README.md) 描述自底向上的 Core → Engine → Control → API，依赖仅指向更底层。

| 层 | 职责 |
|---|---|
| Core | 不可变内容对象、文件块、树、比较合并、物理存储与历史 |
| Engine | Store、Overlay、VFS、Workspace、提交、FUSE / NFS 路由 |
| Control | Machine、Store、Project、Sandbox 与备份等资源管理 |
| API | CLI、SDK、调用分派与 MCP 前端 |

2.0 的 Store 可采用 SQLite 或 PostgreSQL，不能再仅概括为 SQLite 文件系统。每个挂载 Workspace 有独立可写 overlay；Store 保存可共享的提交历史。Branch 不是 VM 副本，Commit 不是内存快照。

## 3. 从 Workspace 到 Commit：源码阅读

主路径：[engine/crates/layerfs-store-service/src/workspace/commit/run.rs](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/engine/crates/layerfs-store-service/src/workspace/commit/run.rs)。

### 3.1 Admission：一次 Workspace 提交一个所有者

[run.rs L99–158](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/engine/crates/layerfs-store-service/src/workspace/commit/run.rs#L99-L158) 的 commit_once 先 admit_commit；原子 compare_exchange 获取 committing 标记。调用成功或错误已 locally_settled 时释放标志，否则保留未解决的 custody。它是 Workspace 内提交协调，不是整个分布式 Store 的全局互斥证明。

### 3.2 Capture：固定提交边界

[run.rs L198–275](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/engine/crates/layerfs-store-service/src/workspace/commit/run.rs#L198-L275) 检查是否无需提交，调用 capture，并确认 capture 的 base 与绑定的历史根一致，然后根据 capture 构建候选根。根据[提交时序文档](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/docs/architecture/flows/commit.md)，capture 封存当前 generation 并打开后续 generation，新的文件写入可以发生在被捕获的边界之后。

这一机制能避免把“扫描整个实时目录并复制所有文件”作为唯一提交策略。提交对象与后续实时变更必须明确区分。

### 3.3 Publish：候选构建与共享历史提交分离

源码中存在 publish_lane / publish_lane_unmoved 选择与候选校验。提交文档说明大部分随提交规模增长的构建工作在 lane 之前完成，随后重新检查 Branch head。若 head 变化，需要按合并逻辑处理。源码 [L710–799](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/engine/crates/layerfs-store-service/src/workspace/commit/run.rs#L710-L799) 显示：当合并候选不同于自己的根时，检查 capture 后的实时变更是否覆盖合并修改；重叠则拒绝继续。非冲突路径调用 history.commit_branch，或使用已经得到的 fused_outcome，记录实际发布结果。

**不要将“已生成对象”当成“Branch 已推进”。** 内容对象的准备、历史 head 更新、Workspace 新基线安装是不同阶段。

### 3.4 Install：历史提交后本地安装可能失败

[L799–843](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/engine/crates/layerfs-store-service/src/workspace/commit/run.rs#L799-L843) 在 Publish 后调用 install_prepared，并更新本地 snapshot/pending 状态；失败由 settle_failure 处理。源码还显式释放 mutation hold 后再进行需要内核配合的后续处理，以避免 FUSE 锁等待形成死锁。

普通合并冲突分支没有发布历史，而可能在本地留下带冲突的候选视图；LiveConflict 的路径则提前拒绝。不要简单地把所有冲突都解释为没有任何本地变化。完整 custody 解决和崩溃一致性需继续深入相关模块。

## 4. 关键适用场景

多 Agent 代码探索可以从同一个 Branch head 派生独立分支，分别挂载并运行任务；只将验收通过的变更合并到目标分支。与 Git worktree 相比，LayerFS 关注整个工作文件树及依赖数据，不只是 Git 跟踪文件；与 VM snapshot 相比，其持久对象是文件历史，而不是完整 VM 状态。

跨机器共享需要匹配 Store 与平台支持，SQLite Store 受所在机器约束，PostgreSQL 是共享数据库路径。文件历史可移植不意味着任意 Sandbox 环境或进程可迁移。

## 5. 2.0 的限制必须一起阅读

[2.0.0 README](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/README.md) 与[限制文档](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/docs/versioned/2.0.0/limitations.md) 明确记录：

- 2.0.0 为 source-only 发布，发布门禁有未运行而获豁免的项目；与 1.1.0 的数据及接口存在不兼容。
- 2.0 移除了 Firecracker、Microsandbox 与 SSH machine 后端，不应继续将旧版本支持列表用于 2.0。
- SQLite 使用 WAL + synchronous=NORMAL；项目未宣称断电持久性，Durable execution 相关验证未运行。
- workspace exec 的输出目前并非真正实时输出；本地 MCP 是 stdio 形式，不是已具备鉴权的远程 HTTP 服务。
- 多种真实平台组合尚未完成验证，需按限制文档核对目标环境。

因此不建议未验证就将其作为生产唯一工作区持久层。先做可重建数据的实验，并配置外部备份。项目 README 的性能报告属于上游自测，不是本文实测。

## 6. 下一轮研究与验证

源码：内容分块与对象编码、Overlay generation、Store 持久事务、live merge 检查、未知发布结果的 settle_failure 路径。实验：两个 Agent 同时修改不同文件/同一文件、commit 期间继续写入、提交后安装失败、跨机器 PostgreSQL Store、强制掉电模型及备份恢复。

关联：[Workspace 与分层文件系统](../handbook/05-execution-environment/workspace.md)、[跨后端状态与检查点模式](../architecture/state-and-checkpoints.md)。
