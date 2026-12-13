# 状态所有权与分阶段检查点发布

> 参考架构模式（L1）；案例见各项目页的 L2/L3 证据。不是特定项目的完整实现。

## 1. 先回答：什么东西要恢复？

| 状态 | 权威对象 | 恢复边界 |
|---|---|---|
| Agent 决策 | Run event log、模型输出、tool operation ledger | 已提交的动作或待核对副作用 |
| Workspace | 文件树 / Branch head / Artifact manifest | 文件历史版本 |
| Sandbox | rootfs、guest memory、VM metadata | 可恢复环境及兼容性 |
| Routing / placement | 当前节点、generation、租约 | 只允许当前执行实例接收操作 |

单一 snapshot_id 很容易掩盖不同的恢复语义。VM 还原不等于工具副作用回滚；文件提交不等于进程继续；恢复一个 Session 不代表原 Workspace 内容可用。

## 2. 三个项目的边界对照

| 项目 | 观察到的边界 | 主要设计价值 |
|---|---|---|
| [OpenSandbox](../projects/opensandbox.md) | ID 路由到原 runtime，执行数据流绕开 lifecycle API | 统一契约与资源权威分离 |
| [CubeSandbox](../projects/cubesandbox.md) | 本地 capture 与 remote_status 分开 | 热路径低延迟、跨节点恢复显式可用性 |
| [LayerFS](../projects/layerfs.md) | 捕获、历史发布、安装新 Workspace base 分开 | 多分支并发与共享历史 |
| [E2B](../projects/e2b.md) | 节点 placement、VM 工厂与 envd readiness 分开 | 区分资源调度、实例启动和工具可用 |

这些组件不处于完全相同层次。LayerFS 可以用于独立工作区历史，不能用来替换硬件隔离；统一 Sandbox API 不能替代任务状态与外部副作用账本。

## 3. 推荐的发布模型

对于需要跨节点恢复的自研系统，建议 Checkpoint manifest 至少记录 tenant、session、run、event_seq、workspace version、可选 VM snapshot、源 generation、artifact digest、兼容性约束和 publication state。

状态依次为 local_captured → uploading → remote_verified → published。允许明确失败和待核对状态。只有依赖对象及校验满足时才能对外发布可恢复 manifest；若仅需要本地恢复，可以单独暴露 local readiness，不阻塞其他操作。

写入元数据要使用条件更新，且校验 manifest 所有者与 generation，避免过期 Worker 覆盖新状态。条件更新只保护参与该约束的资源，无法撤销已经发生的工具动作。

## 4. 用故障场景验证设计

- 源节点永久丢失：只接受可在目标节点验证的 published checkpoint。
- 数据上传成功、响应丢失：先查对象与 manifest，再决定是否重试。
- Branch 已推进、工作区安装失败：以已发布历史为准重新核对，不能直接重复提交。
- Worker 接管时模型历史和文件版本不一致：先恢复相匹配的版本，未完成的工具进入核对流程。
- 迁移目标与 VM snapshot 不兼容：拒绝恢复或选择明确的文件级重建，不静默丢失进程状态。

指标：local capture latency、remote publish latency、checkpoint age、恢复成功率、恢复到首次工具可用的延迟。分别报告文件恢复、环境恢复和任务恢复，不用单一启动时间代表系统恢复能力。

## 5. 适用选择

如果工作主要是文件修改与测试，优先验证文件级历史 + 可重建 Sandbox；若运行的是长期浏览器、服务或依赖内存的任务，再考虑 VM 快照；高价值外部写操作无论哪类环境都需要独立的 durable operation ledger。见 [Durable Execution](../handbook/03-agent-runtime/durable-execution.md)。
