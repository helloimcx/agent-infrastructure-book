# Agent 基础设施控制面：三类资源编排模型

> L1 选型综合，依据固定版本的局部源码研究。不是成熟度或性能排名。

## 1. 三类抽象不在完全相同层次

| 维度 | [SIG Agent Sandbox](../projects/kubernetes-agent-sandbox.md) | [OpenKruise Agents](../projects/openkruise-agents.md) | [Agent Substrate](../projects/substrate.md) |
|---|---|---|---|
| 核心身份 | Sandbox / Claim | Sandbox、应用会话 | Actor |
| 容量资源 | SandboxWarmPool | Sandbox 资源池（文档） | WorkerPool / Deployment |
| 高频动作 | 认领预热 Sandbox | 生命周期与会话操作 | 激活 Actor 并分配 Worker |
| 状态权威 | Kubernetes 对象 | Kubernetes CRD 与执行层 | 专用 Actor/Worker registry + Kubernetes 基础设施 |
| 关键已读实现 | adoption、expectations、token bucket | pause preparation、checkpoint gate、hook | lease、resume workflow、epoch、singleflight |
| 隔离来源 | 具体 RuntimeClass | 具体运行时与配置 | gVisor 或 MicroVM 等后端（文档） |

Kubernetes Sandbox 模式按环境定义资源并由控制器收敛；OpenKruise 在此类 workload 控制上增加面向 Agent 应用的接口和生命周期语义；Substrate 将身份与预启动计算资源进一步拆分，频繁激活不必每次经过 K8s Pod 调度。实际选型仍应逐项核查后端功能，而不是按项目标签决定。

## 2. 统一控制面设计

建议分离三类生命周期：

- Capacity：低频供应节点、WorkerPod、镜像和设备；管理 refill、扩缩容、失败节点。
- Environment：分配 Sandbox，建立 owner、generation、租约及路由，处理 pause/resume。
- Agent Run：消费任务，调用模型与远端工具，保存历史和 operation ledger。

一个平台可同时存在逻辑 Runtime Pool 和 Sandbox Worker Pool。前者的 Worker 驱动 Harness，后者的 Worker 承载隔离执行；两者的并发上限、计费对象、租约和回收策略不同。

## 3. 三个关键故障窗口

| 窗口 | 处理原则 |
|---|---|
| 已记录认领但未完成所有权转移 | 核对已选资源，不盲目分配第二个 |
| 已发出扩容但 informer 尚未观察 | 记录在途操作，不能按旧库存再次补池 |
| 已恢复 Actor 但 Worker 被替换 | 核对 generation/epoch，再发布可路由状态 |
| 生命周期 Hook 已执行但状态未提交 | 用业务幂等键或核对处理重复执行 |

这些原则可用于自研 Kubernetes Agent Server，无需复制所有项目组件。声明式 controller 的 reconcile 通常是可重入的，不自动赋予外部操作 exactly-once 语义。

## 4. 选型建议与验证矩阵

若环境是短期工具容器，优先验证标准 Sandbox + Claim；若需要面向用户的长期工作区、E2B API 与 checkpoint 生命周期，研究 OpenKruise；若大量身份长时间空闲且需要按流量恢复完整运行态，研究 Substrate 的 Actor 与 Worker 分离。

对所有候选以相同资源限制、镜像、节点网络和存储运行测试。分别报告空闲成本、认领延迟、冷启动延迟、首次 exec、恢复成功率、RPO/RTO、API server QPS、队列等待、租户越权测试；不要用项目宣称的激活指标作横向性能排名。

Linux 5.15 是需要单独验证的目标条件：核对 Kubernetes 版本要求与 runtime 的内核配置、KVM、cgroup、eBPF、存储后端及快照能力。没有实际测试之前不填写支持/不支持的绝对结论。

进一步阅读：[Runtime Pool](../handbook/03-agent-runtime/pool.md)、[Sandbox 生命周期](../handbook/04-agent-sandbox/lifecycle.md)、[恢复语义](./recovery-semantics.md)。
