# OpenKruise Agents：Sandbox 生命周期、Checkpoint 与 Hook

> 2026-12-13 · L3（暂停准备、外部 checkpoint 协调和超时更新），固定 [b37a26f9c7cc](https://github.com/openkruise/agents/commit/b37a26f9c7cc602ef75dae1ad4b6b1d93beae641)。未部署验证。

## 1. 与 SIG Agent Sandbox 的关系

[项目 README](https://github.com/openkruise/agents/blob/b37a26f9c7cc602ef75dae1ad4b6b1d93beae641/README.md) 将 OpenKruise Agents 定位为 Kubernetes 上的 Agent 工作负载管理方案，提供内置 Sandbox API、资源池、会话及流量路由，支持 CRD 和 E2B API，并在可用时保持与 SIG Agent Sandbox 的兼容。两者并非同一个 CRD 的不同名称。README 描述内存、读写层、GPU 内存 checkpoint 等能力；实际可用范围依赖底层实现与配置，本次不宣称这些能力已全部实测。

![暂停协调流程](/diagrams/kruise-pause.svg)

## 2. Pause 是一个状态协调流程

[preparePausedPhase L517–586](https://github.com/openkruise/agents/blob/b37a26f9c7cc602ef75dae1ad4b6b1d93beae641/pkg/controller/sandbox/sandbox_controller.go#L517-L586) 首次进入暂停阶段时添加 Sandbox finalizer，并建立 Paused=False / Pending 条件；将 Ready 置为 False，初始化 PrePause hook 状态。

随后 waitForExistingCheckpoint 检查其他正在进行的 checkpoint。若有需要等待的记录，返回 requeue；已完成暂停的条件不会重复执行 PrePause；未完成的 hook 根据返回的等待时间重试。暂停的准备与底层 checkpoint、Pod 删除由不同阶段负责，不能把 Spec.Paused=true 等同于内存已保存。

## 3. 外部 Checkpoint 竞争

[waitForExistingCheckpoint L587–666](https://github.com/openkruise/agents/blob/b37a26f9c7cc602ef75dae1ad4b6b1d93beae641/pkg/controller/sandbox/sandbox_controller.go#L587-L666) 按 Sandbox 名称索引查询同 namespace 的 Checkpoint，过滤删除中的、非 Pending/Creating 的，以及超过等待期限的记录。若仍有 active checkpoints，选择最近创建者作为阻塞对象，设置 WaitingForExistingCheckpoint condition 与可观察事件，待阻塞消失后回到 Pending。

超时过滤的意义是防止旧的异常操作永远阻止暂停；它不代表旧 checkpoint 在底层已确认取消。需要继续核查 CheckpointControl 与节点执行层如何协调同时写入。仅从这个等待函数不能证明数据面不存在竞争。

## 4. 生命周期 Hook 的副作用

源码注释明确采用 at-least-once 合约：PrePause 命令终态与条件通过同一次 status 写入保存，若命令已执行但状态写入前 controller 崩溃，重启可能重放命令。Pod 删除路径与 status 写入也不是一个跨系统事务。

自研 hook 应有稳定 operation ID、明确 deadline、可重复的业务语义和外部副作用查询。不要在 pre-pause hook 中放入无去重的外部付款、消息发送等不可安全重复操作。

## 5. 绝对时间与暂停保留

[handlePauseTimeout L1275–1315](https://github.com/openkruise/agents/blob/b37a26f9c7cc602ef75dae1ad4b6b1d93beae641/pkg/controller/sandbox/sandbox_controller.go#L1275-L1315) 检查 PauseTime 与当前 Spec.Paused。到期则用 MergeFromWithOptimisticLock patch Spec.Paused=true；若已有暂停保留策略和 ShutdownTime，调整 ShutdownTime，并对齐 PauseTime。409 conflict 返回 requeue，而不是默默覆盖其他写入。

这使定时生命周期变更成为声明式期望状态，不依赖 controller 内单个计时器。仍需实际验证并发 resume、shutdown、retention 修改的全部路径。

## 6. 适用场景与风险

适合已经有 Kubernetes 基础设施、希望提供 E2B 风格的应用 API，同时管理用户环境与会话流量的团队。选型时首先验证镜像与 RuntimeClass，再验证实际 checkpoint driver、数据保留、唤醒和路由契约。若只需短任务执行，不一定值得引入完整的 pause/resume 体系。

本次已核实 controller 的暂停准备和时间更新；未完整追踪 E2B adapter、资源池、sessionservice、checkpoint driver 或 GPU 状态恢复。目标 Linux 5.15 未验证。

关联：[Kubernetes Agent Sandbox](./kubernetes-agent-sandbox.md)、[控制面选型](../architecture/control-plane-models.md)。
