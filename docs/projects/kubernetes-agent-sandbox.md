# Kubernetes Agent Sandbox：Claim、预热池与控制器一致性

> 2026-12-13 · L3（Claim adoption 与 WarmPool refill 的限定路径）。固定 [fc1fc8199862](https://github.com/kubernetes-sigs/agent-sandbox/commit/fc1fc8199862513e767d72be0546c323184c8038)，未部署测试。

## 1. 资源模型：稳定身份与底层隔离分开

[README](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/README.md) 将 Sandbox 定位为有状态单例工作负载的声明式资源，稳定名称、网络身份和持久存储不随普通 Pod 替换而必然消失。它是 orchestrator，不是自带虚拟化边界的 VMM。隔离依赖 Pod 所选 RuntimeClass、节点配置和访问策略。Extensions 增加 SandboxTemplate、SandboxClaim、SandboxWarmPool。Claim 的业务身份与底层 Sandbox 的名称可以不同。

![Claim 认领与预热池](/diagrams/k8s-claim.svg)

## 2. Warm adoption 是多对象协调，不是一次队列 pop

[adoptSandboxFromCandidates L1423–1523](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxclaim_controller.go#L1423-L1523) 从候选队列取得 Sandbox，并区分完全没有候选和仍在等待网络就绪的候选。后者不直接等同于冷启动条件。

首先写 Claim 的 AssignedSandboxNameAnnotation，使用 Kubernetes Update 的乐观锁语义记录认领意图。缓存版本冲突时读取新版本重试。随后 completeAdoption 修改 Sandbox。若后一步出现 404 或 409，前一步已经持久化，此时不能简单换一个候选；代码调用 resolveAdoptionCompletion 针对原分配核对真实状态。

[completeAdoption L1524–1608](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxclaim_controller.go#L1524-L1608) 删除预热池标签、转移 ownerReference、传播 Claim UID 和 Pod 标签、应用模板 PVC retention policy，并去除预热资源默认的 safe-to-evict=true。预热资源进入用户拥有的状态后，其清理和网络策略发生变化。

[ getOrCreateSandbox L2311–2378](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxclaim_controller.go#L2311-L2378) 优先处理既有 status / annotation 绑定；缓存读到 404 时向 API server 直接确认，避免 informer 尚未观察到刚创建的 Sandbox 就误判为缺失。

这些路径说明持久认领意图、所有权转换、数据面身份和就绪条件需要分别处理。本文未审计 completeAdoption 的所有 patch 前置条件和 admission webhook，不能由此断言全系统恰好一次分配。

## 3. Refill：为认领留出控制面预算

[WarmPool controller L650–765](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxwarmpool_controller.go#L650-L765) 区分 active population 与包括正在 terminating 的 total population。当后者已满足目标时，不应继续创建。近期认领导致数量下降时，可以延迟补池，为突发 Claim 留出 API server 请求预算。

[takeRefillTokens L323–375](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxwarmpool_controller.go#L323-L375) 实现每池 token bucket；按时间补充 token、按批次消耗；无 token 时计算下次 requeue 时间。此状态在进程内，并非跨 controller 副本共享的硬限额。

更关键的是 expectations gate：此前发出的 create/delete 还未被 informer 观察到时，当前 cache list 不能当作准确库存。创建前检查并登记期望数量；若门禁拒绝且未发出 POST，归还 token；真正发出请求但失败与未发出请求不是一回事。创建使用从 1 开始逐步扩大的 slow-start batch，未创建成功的数量降低 expectations。

## 4. 工程意义

高峰期让认领与补池竞争同一组 controller / apiserver 资源，会造成“库存仍有但分配慢”。需要分别测量 Claim acceptance、ownership transfer、network readiness、首条命令与 refill lag。建议用独立优先级/限流保护用户认领路径，库存不足时使用显式冷启动策略或有限等待，而非无限排队。

## 5. 证据边界与待验证

已读 Claim adoption、ownership transfer、缓存 404 核对、refill token bucket 与 expectations 调用。未审计核心 Sandbox controller、Router、PVC 删除流程、候选队列完整并发实现；未运行上游 benchmark。目标 Linux 5.15 的支持取决于具体 RuntimeClass 和集群配置，本文不提供兼容性结论。

关联：[控制面选型](../architecture/control-plane-models.md)、[OpenKruise Agents](./openkruise-agents.md)、[Agent Substrate](./substrate.md)。
