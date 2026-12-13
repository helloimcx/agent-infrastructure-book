# Agent Substrate：Actor 与 Worker 的分离调度

> 2026-12-13 · L3（WorkerPool Deployment、ResumeActor、路由层 singleflight），固定 [251fe2677cfb](https://github.com/agent-substrate/substrate/commit/251fe2677cfb11b9e04b310766555443a7c447b1)。架构概览为 L2，未执行性能或安全测试。

## 1. 核心抽象与设计动机

[架构文档](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/docs/concepts/architecture.md) 的核心是将大量持久 Actor 映射到较少的预启动 Worker。Actor 是可被暂停和重新激活的工作负载身份，不等于 Agent Harness 对象，也不必永远绑定同一个 Pod。Worker Pod 提供执行资源；Kubernetes 管理基础设施，而专门的 Substrate 控制面管理高频 Actor 激活。

![两级调度](/diagrams/substrate-actor.svg)

其 Worker 与前文共享 Runtime Pool 中的逻辑 Worker 不同：这里 Worker 是承载沙箱化 Actor 执行的基础设施资源，不能直接推断同一 Worker 内可并行运行多个不可信 Actor。官方密度与激活延迟数字属于项目自述或目标，本书未独立测量。

## 2. 低频容量控制：WorkerPool → Deployment

[workerpool_controller.go L167–222](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/atecontroller/internal/controllers/workerpool_controller.go#L167-L222) 获取同名 Deployment。已有 Deployment 会先 apply，避免 SandboxConfig 解析错误阻止扩缩容；随后读取并解析 SandboxConfig，保护配置引用并同步状态。新 WorkerPool 在各 sandbox class 取得配置后才创建 Deployment。

[applyDeployment L333–357](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/atecontroller/internal/controllers/workerpool_controller.go#L333-L357) 使用 Kubernetes server-side apply 及 field owner。这个 controller 管容量和配置，而非每次 Actor 唤醒都创建 Pod。Actor 仍需要独立的状态存储和资源分配协议。

## 3. 高频激活：ResumeActor 的分步状态机

[workflow_resume.go L57–148](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/ateapi/internal/controlapi/workflow_resume.go#L57-L148) 先读 Actor 并检查 precondition。如果已 Running，直接返回，避免路由热路径频繁写分布式 lease。其他状态需要 acquireActorLease，并在 lease 内重新读取确认。

然后依次确保 volume 已创建、Worker 已分配、volume 已挂接、atelet 已恢复，最后 finalizeRunning。Worker 分配遇到特定节点资源不足情形时可尝试 detach 后重新分配。

[ensureWorkerAssigned L272–337](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/ateapi/internal/controlapi/workflow_resume.go#L272-L337) 对 RESUMING 状态复用仍有效的分配；SUSPENDED 进入新分配；不满足前置条件则拒绝。版本冲突或 Worker 被其他 Actor 占满时进行退避并刷新信息。不能将所有 RPC 错误当作可重试错误。

[finalizeRunning L917–968](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/ateapi/internal/controlapi/workflow_resume.go#L917-L968) 再读取 Actor 和 Worker，比较恢复操作返回的 workerEpoch 与 registry 中 registeredEpoch。旧 epoch 说明恢复期间 Worker 进程已被替换，拒绝直接发布 Running；较新但未登记的 epoch 也拒绝。成功路径通过 store precondition 更新 Running、WorkerEpoch、ActorActivationUid 和 Pod IP。

这体现了可重入工作流、身份与资源世代校验。它不是对整个恢复链的事务原子性证明；lease 与数据库底层实现仍待深入。

## 4. 网络触发与请求合并

[resumer.go L179–261](https://github.com/agent-substrate/substrate/blob/251fe2677cfb11b9e04b310766555443a7c447b1/cmd/atenet/internal/router/ingress/resumer.go#L179-L261) 按 ActorRef 在进程内维护 flights，首个请求创建激活操作，后续请求等待同一结果。共享 flight 与单一调用方取消解耦，避免用户断线终止其他调用者正在等待的激活。

Aborted 可重试；ResourceExhausted / Unavailable 仅在配置 parking 时重试。parking lot 限制等待请求，满时可拒绝服务而不是无限缓存。需要注意：代码给 flight 设置 retry budget，但具体 attempt context 使用 WithoutCancel，不能据此宣称所有 RPC 都受相同的严格总时限约束；完整 transport deadline 尚待核实。

Router singleflight 只消除本进程的重复唤醒，跨 Router 实例需要 Actor lease、持久状态和分配约束。两层去重解决不同范围的问题。

## 5. State 与安全边界

官方文档说明节点本地 snapshot 加速同节点恢复，共享存储承担持久化；异步 suspend 在远端上传结束前存在节点失效的数据损失窗口。这个设计和 Cubestor 的 local/remote readiness 有共同的工程取舍。具体上传与回收实现本次未审计。

Substrate 官方架构还描述按 Atespace 授权及凭证隔离。namespace watch scope 不等同于租户 RBAC 或数据库资源隔离；不能仅修改 watch namespace 就认为部署已安全。

## 6. 适用性与后续验证

对于大量长期空闲且需要保留运行态的 Actor，预启动 Worker 与按需激活可能比每身份常驻 Pod 更适合。代价是快照管理、身份路由、容量不足处理和恢复一致性复杂度。对于以可信 Harness 为主的短暂 I/O 任务，逻辑 Runtime Pool 可能更轻量；也可组合使用。

验收：重复激活、跨 Router 竞争、容量用尽、Worker 重启时 epoch 校验、节点永久丢失、远端快照未就绪与兼容性检查。未部署、未复现官方性能结果，也未验证 Linux 5.15 下 gVisor 或 MicroVM 后端。

关联：[控制面选型](../architecture/control-plane-models.md)、[Runtime Pool](../handbook/03-agent-runtime/pool.md)、[状态与检查点](../architecture/state-and-checkpoints.md)。
